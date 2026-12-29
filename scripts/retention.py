"""Preview or apply a bounded SmartPick data retention pass."""

import argparse
import json
import time

from backend.advisor.chat_repository import purge_chat
from backend.core.repository import db, query, rows

DAY = 86_400


def sweep(conn, *, now: int, apply: bool = False, batch: int = 250) -> dict[str, int]:
    counts = {}
    # Lock chats before touching their related rows, matching the request handlers.
    cutoff = (now - 90 * DAY) * 1_000_000_000
    chats = rows(
        conn,
        "select id from chats where updated<=:cutoff order by updated,id limit :batch",
        cutoff=cutoff,
        batch=batch,
    )
    counts["chats"] = len(chats)
    if apply:
        counts["chats"] = 0
        for chat in chats:
            if query(
                conn,
                "delete from chats where id=:id and updated<=:cutoff",
                id=chat["id"],
                cutoff=cutoff,
            ).rowcount:
                purge_chat(conn, chat["id"])
                counts["chats"] += 1

    # SQL identifiers and policies are fixed here. Never accept a table or SQL fragment from CLI input.
    rules = (
        ("preferences", "version", "expires", now),
        ("staff_sessions", "token", "expires", now),
        ("booking_checkpoints", "task", "expires", now),
        ("staff_audit", "id", "created", (now - 180 * DAY) * 1000),
        ("consultations", "id", "created", now - 90 * DAY),
        ("knowledge_handoffs", "id", "created", now - 90 * DAY),
    )
    for table, key, timestamp, cutoff in rules:
        candidates = rows(
            conn,
            f"select {key} from {table} where {timestamp}<=:cutoff order by {timestamp},{key} limit :batch",
            cutoff=cutoff,
            batch=batch,
        )
        counts[table] = len(candidates)
        if apply:
            counts[table] = sum(
                query(
                    conn,
                    f"delete from {table} where {key}=:key and {timestamp}<=:cutoff",
                    key=row[key],
                    cutoff=cutoff,
                ).rowcount
                for row in candidates
            )

    cutoff = (now - 30 * DAY) * 1_000_000_000
    documents = rows(
        conn,
        """select id from kb_docs d where status='quarantined' and created<=:cutoff
        and exists(select 1 from kb_parts p where p.doc=d.id) order by created,id limit :batch""",
        cutoff=cutoff,
        batch=batch,
    )
    counts["quarantined_documents"] = len(documents)
    if apply:
        counts["quarantined_documents"] = sum(
            bool(query(conn, "delete from kb_parts where doc=:id", id=doc["id"]).rowcount)
            for doc in documents
        )
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply", action="store_true", help="Delete rows selected by the retention policies"
    )
    parser.add_argument("--batch", type=int, default=250)
    args = parser.parse_args()
    if not 1 <= args.batch <= 1000:
        parser.error("Batch must be between 1 and 1000")
    with db.begin() as conn:
        counts = sweep(conn, now=int(time.time()), apply=args.apply, batch=args.batch)
    print(json.dumps({"apply": args.apply, "counts": counts}))


if __name__ == "__main__":
    main()
