"""Bounds for document extraction before content enters the knowledge library."""

import io
from pathlib import PurePosixPath
from threading import BoundedSemaphore
from zipfile import ZipFile

from fastapi import HTTPException
from pypdf import PdfReader, apply_configuration

MAX_BYTES = 5 * 1024 * 1024
MAX_CHARACTERS = 50_000
PARSE_SLOTS = BoundedSemaphore(2)
PDF_LIMITS = dict(
    maximum_declared_stream_length=8 * 1024**2,
    array_based_stream_maximum_output_length=8 * 1024**2,
    zlib_maximum_output_length=8 * 1024**2,
    lzw_maximum_output_length=8 * 1024**2,
    run_length_maximum_output_length=8 * 1024**2,
    brotli_maximum_output_length=8 * 1024**2,
    ascii85_maximum_output_length=8 * 1024**2,
    stream_decoding_work_maximum_length=16 * 1024**2,
    stream_parsing_work_maximum_count=180_000,
    page_tree_maximum_entries=500,
    page_tree_maximum_depth=24,
    xform_maximum_invocations_per_extraction=200,
)


def read_pdf(raw: bytes, layout: bool) -> list[str]:
    if not raw.startswith(b"%PDF-"):
        raise ValueError("Invalid PDF signature")
    with apply_configuration(**PDF_LIMITS):
        pdf = PdfReader(io.BytesIO(raw))
        if pdf.is_encrypted or len(pdf.pages) > 60:
            raise HTTPException(422, "仅支持未加密且不超过 60 页的 PDF")
        root = pdf.root_object
        names = root.get("/Names")
        if root.get("/AA") or (
            names and any(key in names.get_object() for key in ("/JavaScript", "/EmbeddedFiles"))
        ):
            raise HTTPException(422, "不支持包含活动内容或附件的 PDF")
        contents = []
        count = 0
        for page in pdf.pages:
            text = page.extract_text(extraction_mode="layout" if layout else "plain") or ""
            count += len(text)
            if count > MAX_CHARACTERS:
                raise HTTPException(422, "正文最多五万字，请拆分文档")
            contents.append(text)
        return contents


def check_word(raw: bytes) -> None:
    with ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        names = set(archive.namelist())
        if (
            len(entries) > 256
            or sum(item.file_size for item in entries) > 24 * 1024 * 1024
            or len(names) != len(entries)
            or not {"word/document.xml", "[Content_Types].xml"} <= names
        ):
            raise HTTPException(422, "Word 文件结构无效或解压后过大")
        for item in entries:
            name = item.filename
            path = PurePosixPath(name)
            if (
                path.is_absolute()
                or ".." in path.parts
                or "\\" in name
                or ":" in name
                or item.flag_bits & 1
                or name.lower().endswith("vbaproject.bin")
            ):
                raise HTTPException(422, "不支持加密或含活动内容的 Word 文件")
            if name.endswith((".xml", ".rels")) and b"<!DOCTYPE" in archive.read(item).upper():
                raise HTTPException(422, "不支持带有外部实体声明的 Word 文件")
