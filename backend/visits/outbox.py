"""Ordered visit delivery. Only the caller's local transaction enqueues events."""

import logging
import time
import uuid

from sqlalchemy.engine import Connection

from backend.core.partner import DeliveryError, Partner, PartnerPort, VisitEvent, configured
from backend.core.repository import db, query, rows
from backend.core.runtime import request_id

STATUS = {
    "待确认": "pending",
    "已确认": "confirmed",
    "已取消": "cancelled",
    "已到店": "arrived",
    "未到店": "missed",
    "已完成": "completed",
}
MAX_ATTEMPTS = 5


def enqueue(conn: Connection, visit_id: str, sid: int) -> None:
    cfg = configured(sid)
    previous = (
        query(
            conn,
            "select seq,payload,binding from visit_outbox where visit=:id order by seq desc limit 1",
            id=visit_id,
        )
        .mappings()
        .first()
    )
    if not previous and not cfg:
        return
    visit = (
        query(conn, "select * from visits where id=:id and s=:s", id=visit_id, s=sid)
        .mappings()
        .one()
    )
    if previous:
        prior = VisitEvent.model_validate_json(previous["payload"])
        binding = previous["binding"]
        event = prior.model_copy(
            update=dict(
                event_id=uuid.uuid4().hex, seq=prior.seq + 1, status=STATUS[visit["status"]]
            )
        )
    elif visit["status"] == "待确认":
        binding = cfg.binding
        event = VisitEvent(
            event_id=uuid.uuid4().hex,
            tenant=cfg.tenant,
            branch=cfg.branch,
            visit=visit_id,
            seq=1,
            sku=cfg.skus[visit["i"]],
            price_fen=visit["price"] * 100,
            slot=visit["slot"].replace(" ", "T") + ":00+08:00",
            status=STATUS[visit["status"]],
        )
    else:
        return
    query(
        conn,
        """insert into visit_outbox(id,s,binding,visit,seq,payload,request_id,state,attempts,due,lease,error)
        values(:id,:s,:binding,:visit,:seq,:payload,:rid,'pending',0,0,'','')""",
        id=event.event_id,
        s=sid,
        binding=binding,
        visit=visit_id,
        seq=event.seq,
        payload=event.model_dump_json(),
        rid=request_id.get(),
    )


def claim(sid: int, cfg: Partner, manual: str | None) -> dict | None:
    now = int(time.time())
    lease = uuid.uuid4().hex
    with db.begin() as conn:
        condition = (
            "o.id=:id and o.state='manual'"
            if manual
            else "o.state in ('pending','checking') and o.due<=:now"
        )
        # Lease acquisition and predecessor check are one atomic statement.
        result = (
            query(
                conn,
                f"""update visit_outbox set state='checking',lease=:lease,due=:until,
            attempts=attempts+1 where id=(
            select o.id from visit_outbox o where o.s=:s and o.binding=:binding and {condition}
            and not exists(select 1 from visit_outbox prev where prev.visit=o.visit
                and prev.seq<o.seq and prev.state<>'done')
            order by o.due,o.id limit 1)
            and ((state in ('pending','checking') and due<=:now) or (state='manual' and :override=1))
            returning *""",
                s=sid,
                binding=cfg.binding,
                lease=lease,
                until=now + 60,
                now=now,
                override=int(bool(manual)),
                id=manual,
            )
            .mappings()
            .first()
        )
        return dict(result) if result else None


def dispatch(sid: int, cfg: Partner, port: PartnerPort, manual: str | None = None) -> str:
    row = claim(sid, cfg, manual)
    if not row:
        return "idle"
    event = VisitEvent.model_validate_json(row["payload"])
    count = row["attempts"]
    state, error, delay = "done", "", 0
    try:
        if count == 1:
            receipt = port.send(event)
        else:
            receipt = port.lookup(event)
            if receipt.result == "absent" and (manual or count <= MAX_ATTEMPTS):
                receipt = port.send(event)
        if receipt.result != "applied":
            raise DeliveryError("unknown_result")
    except DeliveryError as exc:
        error = exc.reason
        state = "manual" if exc.permanent or count >= MAX_ATTEMPTS else "checking"
        delay = max(exc.delay, min(300, 2 ** min(count, 8)))
        logging.getLogger("smartpick.partner").warning(
            "visit_sync event=%s state=%s error=%s request=%s",
            row["id"],
            state,
            error,
            row["request_id"],
        )
    with db.begin() as conn:
        changed = query(
            conn,
            """update visit_outbox set state=:state,error=:error,due=:due,lease=''
            where id=:id and lease=:lease""",
            id=row["id"],
            lease=row["lease"],
            state=state,
            error=error,
            due=int(time.time()) + delay,
        )
        return state if changed.rowcount else "lost_lease"


def reconcile(sid: int, cfg: Partner, port: PartnerPort, limit: int, after: str = "") -> list[dict]:
    with db.connect() as conn:
        events = rows(
            conn,
            """select id,visit,seq,payload,binding,state,error,attempts,request_id,due
            from visit_outbox where s=:s and id>:after order by id limit :n""",
            s=sid,
            n=limit,
            after=after,
        )
    for row in events:
        event = VisitEvent.model_validate_json(row.pop("payload"))
        if row.pop("binding") != cfg.binding:
            row["remote"] = "binding_changed"
            continue
        try:
            row["remote"] = port.lookup(event).result
        except DeliveryError as exc:
            row["remote"] = exc.reason
    return events
