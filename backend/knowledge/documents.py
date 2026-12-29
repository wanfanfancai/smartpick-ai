"""Text extraction and immutable, merchant-scoped policy revisions."""

import hashlib
import io
import json
import math
import re
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from docx import Document
from docx.table import Table
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from backend.core.repository import db, query, rows, store
from backend.core.security import redact, security_event, suspicious
from backend.knowledge.chunking import Fragment, fragments
from backend.knowledge.policies import POLICIES
from backend.knowledge.uploads import MAX_BYTES as MAX_BYTES
from backend.knowledge.uploads import MAX_CHARACTERS, PARSE_SLOTS, check_word, read_pdf

REFERENCE = "Apple 中国大陆 · 产品与服务参考"
GUIDE = "体验店服务指南"
PDF_PATH = Path(__file__).resolve().parents[2] / "reference" / "Apple-China.pdf"
EMBED_MODEL = "qwen3.7-text-embedding-flash"
DIMENSIONS = 256


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf8")).hexdigest()


def merchant(store_id: int) -> int:
    return store(store_id) // 2


def today() -> str:
    return datetime.now(timezone(timedelta(hours=8))).date().isoformat()


def pages(filename: str, raw: bytes, *, layout: bool = False) -> list[str]:
    suffix = Path(filename).suffix.lower()
    if not raw or len(raw) > MAX_BYTES:
        raise HTTPException(422, "文件为空或超过 5 MB")
    if not PARSE_SLOTS.acquire(False):
        raise HTTPException(429, "资料解析繁忙，请稍后重试", headers={"Retry-After": "1"})
    try:
        if suffix == ".pdf":
            return read_pdf(raw, layout)
        if suffix == ".docx":
            check_word(raw)
            lines = []
            for part in Document(io.BytesIO(raw)).iter_inner_content():
                if isinstance(part, Table):
                    lines.extend(
                        "| " + " | ".join(c.text for c in r.cells) + " |" for r in part.rows
                    )
                else:
                    style = part.style.name or ""
                    level = re.fullmatch(r"Heading ([1-6])", style)
                    lines.append("#" * int(level[1]) + " " + part.text if level else part.text)
            return ["\n".join(lines)]
        if suffix in {".md", ".txt"}:
            content = raw.decode("utf-8-sig")
            if any(ord(c) < 32 and c not in "\t\n\r" for c in content):
                raise ValueError("Unexpected text control character")
            return [content]
    except HTTPException:
        security_event("document_validation_rejected")
        raise
    except Exception as exc:
        security_event("document_validation_rejected")
        raise HTTPException(422, "无法解析，请检查文件格式和编码") from exc
    finally:
        PARSE_SLOTS.release()
    raise HTTPException(422, "支持 PDF、DOCX、Markdown 和 UTF-8 文本")


def chunks(contents: list[str]) -> list[tuple[int, str]]:
    if sum(map(len, contents)) > MAX_CHARACTERS:
        raise HTTPException(422, "正文最多五万字，请拆分文档")
    output = []
    for page, body in enumerate(contents, 1):
        for paragraph in re.split(r"\n\s*\n|(?=^#{1,4} )", body.replace("\r", ""), flags=re.M):
            text = paragraph.replace("\x00", "").strip()
            while text:
                end = min(len(text), 440)
                if end < len(text):
                    end = max(text.rfind("。", 180, end), text.rfind("\n", 180, end)) + 1 or end
                output.append((page, text[:end]))
                text = text[end:].strip()
    if not output:
        raise HTTPException(422, "未提取到文字，扫描件请先进行 OCR")
    if len(output) > 200:
        raise HTTPException(422, "段落超过 200 个，请拆分文档")
    return output


def insert(
    conn,
    tenant: int,
    title: str,
    parts: list[tuple[int, str]] | list[Fragment],
    expiry: str = "",
    seed=False,
    *,
    source="",
    content_hash=None,
    store_scope=-1,
    channel="dealer",
    quarantine=False,
):
    version = query(
        conn,
        "select coalesce(max(version),0)+1 from kb_docs where tenant=:t and title=:name",
        t=tenant,
        name=title,
    ).scalar_one()
    key = uuid.uuid4().hex
    query(
        conn,
        """insert into kb_docs(id,tenant,title,version,status,expires,created,remote,
        source,content_hash,store_scope,channel,reviewed)
        values(:id,:t,:name,:version,:status,:expiry,:created,0,:source,:hash,:scope,:channel,1)""",
        source=source,
        hash=content_hash,
        scope=store_scope,
        channel=channel,
        id=key,
        t=tenant,
        name=title,
        version=version,
        status="quarantined" if quarantine else ("published" if seed else "draft"),
        expiry=expiry,
        created=time.time_ns(),
    )
    for number, entry in enumerate(parts, 1):
        part = entry if isinstance(entry, Fragment) else Fragment(*entry)
        query(
            conn,
            """insert into kb_parts(doc,seq,page,body,section,parent_seq)
            values(:doc,:seq,:page,:body,:section,:parent)""",
            doc=key,
            seq=number,
            page=part.page,
            body=part.body,
            section=part.section,
            parent=part.parent,
        )
    return key


def initialize():
    with db.begin() as conn:
        for doc in rows(conn, "select id,title,source from kb_docs where reviewed=0"):
            parts = rows(conn, "select body from kb_parts where doc=:id order by seq", id=doc["id"])
            text = "\n".join([doc["title"], doc["source"], *(p["body"] for p in parts)])
            if suspicious(text) or redact(text) != text:
                query(
                    conn,
                    "update kb_docs set status='quarantined',remote=0 where id=:id",
                    id=doc["id"],
                )
                security_event("legacy_document_quarantined")
            query(conn, "update kb_docs set reviewed=1 where id=:id", id=doc["id"])
        for tenant in (0, 1):
            if not query(
                conn, "select count(*) from kb_docs where tenant=:t", t=tenant
            ).scalar_one():
                sections = [(1, title + "\n" + body) for title, _, body in POLICIES]
                insert(conn, tenant, GUIDE, sections, seed=True)
            install_reference(conn, tenant)


def install_reference(conn, tenant: int):
    ref = (
        query(
            conn,
            "select id,remote from kb_docs where tenant=:t and title=:name and version=1",
            t=tenant,
            name=REFERENCE,
        )
        .mappings()
        .first()
    )
    if ref and ref["remote"]:
        return
    raw = PDF_PATH.read_bytes()
    parts = chunks(pages(PDF_PATH.name, raw))
    key = (
        ref["id"]
        if ref
        else insert(conn, tenant, REFERENCE, parts, seed=True, source=PDF_PATH.name, channel="all")
    )
    current = rows(conn, "select seq,page,body from kb_parts where doc=:id order by seq", id=key)
    index = json.loads(PDF_PATH.with_suffix(".json").read_text(encoding="utf8"))
    if (
        [(p["page"], p["body"]) for p in current] != parts
        or index["model"] != EMBED_MODEL
        or index["sha256"] != hashlib.sha256(raw).hexdigest()
        or len(parts) != len(index["vectors"])
    ):
        return
    for part, vector in zip(current, index["vectors"], strict=True):
        save_vector(conn, key, part, vector)
    query(
        conn,
        "update kb_docs set remote=1,channel='all',source=:source where id=:id",
        source=PDF_PATH.name,
        id=key,
    )


def save_vector(conn, key: str, part: dict, vector: list[float]):
    query(
        conn,
        """update kb_parts set embedding=:vector,embedding_model=:model,embedding_hash=:hash
        where doc=:key and seq=:seq""",
        key=key,
        seq=part["seq"],
        vector=json.dumps(vector),
        model=EMBED_MODEL,
        hash=digest(part["body"]),
    )


def valid_vector(vector) -> bool:
    return (
        isinstance(vector, list)
        and len(vector) == DIMENSIONS
        and all(type(value) in (int, float) and math.isfinite(value) for value in vector)
        and any(vector)
    )


def stored_vector(part: dict) -> list[float] | None:
    if (
        not part["remote"]
        or not part["embedding"]
        or part["embedding_model"] != EMBED_MODEL
        or part["embedding_hash"] != digest(part["body"])
    ):
        return None
    try:
        vector = json.loads(part["embedding"])
        return vector if valid_vector(vector) else None
    except (ValueError, OverflowError):
        return None


def prepare_index(store_id, parts, embed, remote_errors):
    doc = parts[0]
    if doc["status"] not in ("draft", "published") or doc["expires"] and doc["expires"] < today():
        raise HTTPException(409, "资料已下架或过期，无法索引")
    with db.connect() as conn:
        candidates = rows(
            conn,
            """select p.*, d.remote from kb_parts p join kb_docs d on d.id=p.doc
            where d.tenant=:t and d.title=:title and d.store_scope=:scope and d.channel=:channel
            and d.remote=1 and p.embedding_model=:model""",
            t=merchant(store_id),
            title=doc["title"],
            scope=doc["store_scope"],
            channel=doc["channel"],
            model=EMBED_MODEL,
        )
    vectors = {}
    for part in candidates:
        if vector := stored_vector(part):
            vectors.setdefault(part["body"], vector)
    missing = list(dict.fromkeys(p["body"] for p in parts if p["body"] not in vectors))
    if missing:
        try:
            generated = embed(missing)
            if len(generated) != len(missing) or not all(map(valid_vector, generated)):
                raise ValueError("invalid embeddings")
            vectors.update(zip(missing, generated, strict=True))
        except remote_errors as exc:
            raise HTTPException(503, "向量服务不可用，原索引仍可使用") from exc
    return vectors


def save_index(conn, store_id, key, parts, vectors):
    if not query(
        conn,
        """update kb_docs set remote=1 where id=:id and tenant=:tenant
        and store_scope in (-1,:s) and status in ('draft','published')
        and (expires='' or expires>=:today)""",
        id=key,
        tenant=merchant(store_id),
        s=store_id,
        today=today(),
    ).rowcount:
        raise HTTPException(409, "资料已下架或过期，索引未更新")
    for part in parts:
        save_vector(conn, key, part, vectors[part["body"]])


def import_document(
    conn,
    store_id: int,
    title: str,
    contents: list[str],
    expiry: date | None,
    *,
    source: str = "",
    local_only: bool = False,
    channel: str = "dealer",
):
    suspect_metadata = (
        suspicious(title + " " + source) or redact(title + " " + source) != title + " " + source
    )
    title = redact(title.strip())
    source = redact(source)
    if not title or len(title) > 80:
        raise HTTPException(422, "文档名称需要 1 至 80 字")
    if title in {REFERENCE, GUIDE}:
        raise HTTPException(422, "系统资料名称不可用于导入")
    tenant = merchant(store_id)
    scope = store_id if local_only else -1
    expiry_text = expiry.isoformat() if expiry else ""
    content_hash = digest(
        json.dumps(
            [p.replace("\r\n", "\n").replace("\r", "\n").strip() for p in contents],
            ensure_ascii=False,
        )
    )
    known = query(
        conn,
        """select id from kb_docs where tenant=:tenant and title=:title and
        store_scope=:scope and channel=:channel and expires=:expiry and content_hash=:hash""",
        tenant=tenant,
        title=title,
        scope=scope,
        channel=channel,
        expiry=expiry_text,
        hash=content_hash,
    ).scalar()
    if known:
        return known
    parsed = fragments(contents, pdf=source.lower().endswith(".pdf"))
    text = "\n".join(contents)
    quarantine = suspect_metadata or suspicious(text) or redact(text) != text
    if quarantine:
        security_event("document_quarantined")
    try:
        return insert(
            conn,
            tenant,
            title,
            [] if quarantine else parsed,
            quarantine=quarantine,
            expiry=expiry_text,
            source=source,
            content_hash=content_hash,
            store_scope=scope,
            channel=channel,
        )
    except IntegrityError as exc:
        raise HTTPException(409, "版本冲突，请刷新重试") from exc


def documents(store_id: int) -> list[dict]:
    with db.connect() as conn:
        docs = rows(
            conn,
            """select d.*,(select count(*) from kb_parts p where p.doc=d.id) as parts
        from kb_docs d where tenant=:t and store_scope in (-1,:s) order by created desc""",
            t=merchant(store_id),
            s=store_id,
        )
        for doc in docs:
            doc["title"] = redact(doc["title"])
            doc["source"] = redact(doc["source"])
            if doc["status"] != "quarantined" and doc["expires"] and doc["expires"] < today():
                doc["status"] = "expired"
        return docs


def change_status(conn, store_id: int, key: str, publish: bool):
    match = rows(
        conn,
        "select * from kb_docs where tenant=:t and id=:id and store_scope in (-1,:s)",
        t=merchant(store_id),
        id=key,
        s=store_id,
    )
    if not match:
        raise HTTPException(404, "文档不存在")
    doc = match[0]
    if doc["status"] == "quarantined":
        raise HTTPException(409, "文档已隔离，请核对并重新导入")
    if publish:
        if doc["expires"] and doc["expires"] < today():
            raise HTTPException(409, "该版本已过期")
        query(
            conn,
            """update kb_docs set status='archived' where tenant=:t and title=:name
            and status='published' and store_scope=:scope and channel=:channel""",
            scope=doc["store_scope"],
            channel=doc["channel"],
            t=merchant(store_id),
            name=doc["title"],
        )
    query(
        conn,
        "update kb_docs set status=:status where id=:id",
        id=key,
        status="published" if publish else "archived",
    )


def parts_for(store_id: int, key: str | None = None, *, channel: str | None = None) -> list[dict]:
    with db.connect() as conn:
        sql = """select d.title,d.version,d.expires,d.remote,d.store_scope,d.channel,d.source,d.status,p.*
             from kb_docs d join kb_parts p on d.id=p.doc where d.tenant=:t and d.reviewed=1 and d.store_scope in (-1,:s) """
        if key:
            parts = rows(
                conn,
                sql + "and d.id=:id and d.status<>'quarantined' order by p.seq",
                t=merchant(store_id),
                id=key,
                s=store_id,
            )
            if not parts:
                raise HTTPException(404, "未找到该版本")
            return parts
        return rows(
            conn,
            sql
            + """and d.status='published' and (d.expires='' or d.expires>=:now)
            and (:channel='*' or d.channel in ('all',:channel)) order by d.created desc,p.seq""",
            t=merchant(store_id),
            s=store_id,
            channel=channel or "*",
            now=today(),
        )
