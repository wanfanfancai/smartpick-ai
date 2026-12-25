"""Text extraction and immutable, merchant-scoped policy revisions."""

import hashlib
import io
import json
import re
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from docx.table import Table
from fastapi import HTTPException
from pypdf import PdfReader
from sqlalchemy.exc import IntegrityError

from backend.core.repository import db, query, rows, store
from backend.knowledge.policies import POLICIES

REFERENCE = "Apple 中国大陆 · 产品与服务参考"
GUIDE = "体验店服务指南"
PDF_PATH = Path(__file__).resolve().parents[2] / "reference" / "Apple-China.pdf"
MAX_BYTES = 5 * 1024 * 1024
MAX_CHARACTERS = 50000


def merchant(store_id: int) -> int:
    return store(store_id) // 2


def today() -> str:
    return datetime.now(timezone(timedelta(hours=8))).date().isoformat()


def pages(filename: str, raw: bytes) -> list[str]:
    suffix = Path(filename).suffix.lower()
    if not raw or len(raw) > MAX_BYTES:
        raise HTTPException(422, "文件为空或超过 5 MB")
    try:
        if suffix == ".pdf":
            pdf = PdfReader(io.BytesIO(raw))
            if pdf.is_encrypted or len(pdf.pages) > 60:
                raise HTTPException(422, "仅支持未加密且不超过 60 页的 PDF")
            return [p.extract_text() or "" for p in pdf.pages]
        if suffix == ".docx":
            with ZipFile(io.BytesIO(raw)) as archive:
                if sum(i.file_size for i in archive.infolist()) > 24 * 1024 * 1024:
                    raise HTTPException(422, "Word 文件解压后过大")
            lines = []
            for part in Document(io.BytesIO(raw)).iter_inner_content():
                if isinstance(part, Table):
                    lines.extend(" | ".join(c.text for c in r.cells) for r in part.rows)
                else:
                    lines.append(part.text)
            return ["\n".join(lines)]
        if suffix in {".md", ".txt"}:
            return [raw.decode("utf-8-sig")]
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, "无法解析，请检查文件格式和编码") from exc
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
    conn, tenant: int, title: str, parts: list[tuple[int, str]], expiry: str = "", seed=False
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
        """insert into kb_docs(id,tenant,title,version,status,expires,created,remote)
        values(:id,:t,:name,:version,:status,:expiry,:created,0)""",
        id=key,
        t=tenant,
        name=title,
        version=version,
        status="published" if seed else "draft",
        expiry=expiry,
        created=time.time_ns(),
    )
    for number, (page, text) in enumerate(parts, 1):
        query(
            conn,
            "insert into kb_parts(doc,seq,page,body) values(:doc,:seq,:page,:body)",
            doc=key,
            seq=number,
            page=page,
            body=text,
        )
    return key


def initialize():
    with db.begin() as conn:
        for ddl in [
            """create table if not exists kb_docs(id text primary key,tenant int not null,title text not null,version int not null,status text not null,expires text not null,created bigint,remote int,unique(tenant,title,version))""",
            """create table if not exists kb_parts(doc text references kb_docs(id),seq int,page int,body text,embedding text,primary key(doc,seq))""",
            "create unique index if not exists kb_active on kb_docs(tenant,title) where status='published'",
        ]:
            query(conn, ddl)
        for tenant in (0, 1):
            if not query(
                conn, "select count(*) from kb_docs where tenant=:t", t=tenant
            ).scalar_one():
                sections = [(1, title + "\n" + body) for title, _, body in POLICIES]
                insert(conn, tenant, GUIDE, sections, seed=True)
            if not query(
                conn,
                "select count(*) from kb_docs where tenant=:t and title=:title",
                t=tenant,
                title=REFERENCE,
            ).scalar_one():
                raw = PDF_PATH.read_bytes()
                parts = chunks(pages(PDF_PATH.name, raw))
                key = insert(conn, tenant, REFERENCE, parts, seed=True)
                index = json.loads(PDF_PATH.with_suffix(".json").read_text(encoding="utf8"))
                if index["sha256"] == hashlib.sha256(raw).hexdigest() and len(parts) == len(
                    index["vectors"]
                ):
                    for seq, vector in enumerate(index["vectors"], 1):
                        query(
                            conn,
                            "update kb_parts set embedding=:v where doc=:key and seq=:seq",
                            v=json.dumps(vector),
                            key=key,
                            seq=seq,
                        )
                    query(conn, "update kb_docs set remote=1 where id=:id", id=key)


def import_document(store_id: int, title: str, contents: list[str], expiry: date | None):
    if not title.strip() or len(title) > 80:
        raise HTTPException(422, "文档名称需要 1 至 80 字")
    if title.strip() in {REFERENCE, GUIDE}:
        raise HTTPException(422, "系统资料名称不可用于导入")
    parts = chunks(contents)
    try:
        with db.begin() as conn:
            return insert(
                conn, merchant(store_id), title.strip(), parts, expiry.isoformat() if expiry else ""
            )
    except IntegrityError as exc:
        raise HTTPException(409, "版本冲突，请刷新重试") from exc


def documents(store_id: int) -> list[dict]:
    with db.connect() as conn:
        docs = rows(
            conn,
            """select d.*,(select count(*) from kb_parts p where p.doc=d.id) as parts
        from kb_docs d where tenant=:t order by created desc""",
            t=merchant(store_id),
        )
        for doc in docs:
            if doc["expires"] and doc["expires"] < today():
                doc["status"] = "expired"
        return docs


def change_status(store_id: int, key: str, publish: bool):
    with db.begin() as conn:
        match = rows(
            conn, "select * from kb_docs where tenant=:t and id=:id", t=merchant(store_id), id=key
        )
        if not match:
            raise HTTPException(404, "文档不存在")
        doc = match[0]
        if publish:
            if doc["expires"] and doc["expires"] < today():
                raise HTTPException(409, "该版本已过期")
            query(
                conn,
                "update kb_docs set status='archived' where tenant=:t and title=:name and status='published'",
                t=merchant(store_id),
                name=doc["title"],
            )
        query(
            conn,
            "update kb_docs set status=:status where id=:id",
            id=key,
            status="published" if publish else "archived",
        )


def parts_for(store_id: int, key: str | None = None) -> list[dict]:
    with db.connect() as conn:
        sql = """select d.title,d.version,d.expires,d.remote,p.*
             from kb_docs d join kb_parts p on d.id=p.doc where d.tenant=:t """
        if key:
            parts = rows(conn, sql + "and d.id=:id order by p.seq", t=merchant(store_id), id=key)
            if not parts:
                raise HTTPException(404, "未找到该版本")
            return parts
        return rows(
            conn,
            sql
            + "and d.status='published' and (d.expires='' or d.expires>=:now) order by d.created desc,p.seq",
            t=merchant(store_id),
            now=today(),
        )
