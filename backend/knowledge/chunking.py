"""Preserve headings and table rows in searchable, page-addressable fragments."""

import re
from dataclasses import dataclass

from fastapi import HTTPException


@dataclass(frozen=True)
class Fragment:
    page: int
    body: str
    section: str = ""
    parent: int | None = None


HEADING = re.compile(r"^(#{1,6})\s+(.+)$")
TABLE_SEPARATOR = re.compile(r"^\s*[|:\- ]{3,}\s*$")
PDF_COLUMNS = re.compile(r"\S\s{2,}\S")
NUMBERED_HEADING = re.compile(
    r"^(?:第[一二三四五六七八九十\d]+[章节]|\d+(?:\.\d+)*[、.])\s*[^。！？]{2,60}$"
)


def fragments(contents: list[str], *, pdf: bool = False) -> list[Fragment]:
    if sum(map(len, contents)) > 50_000:
        raise HTTPException(422, "正文最多五万字，请拆分文档")
    result = []
    headings: list[tuple[int, str]] = []

    def append(text: str, page: int, parent: int):
        if text:
            section = " / ".join(title for _, title in headings)[-240:]
            result.append(Fragment(page, text, section, parent))

    def flush(paragraph: list[str], page: int, parent: int):
        text = "\n".join(paragraph).strip()
        paragraph.clear()
        while text:
            cut = min(440, len(text))
            if cut < len(text):
                cut = max(text.rfind("。", 180, cut), text.rfind("\n", 180, cut)) + 1 or cut
            append(text[:cut], page, parent)
            text = text[cut:].strip()

    for page, body in enumerate(contents, 1):
        parent = len(result) + 1
        paragraph: list[str] = []
        table_header: str | None = None

        lines = body.replace("\x00", "").splitlines()
        for index, raw in enumerate(lines):
            line = raw.strip()
            heading = HEADING.match(line)
            if heading or (pdf and NUMBERED_HEADING.fullmatch(line)):
                flush(paragraph, page, parent)
                level, title = (len(heading[1]), heading[2]) if heading else (1, line)
                headings = [(depth, name) for depth, name in headings if depth < level]
                headings.append((level, title.strip()))
                parent = len(result) + 1
                table_header = None
            elif line.count("|") >= 2 or (pdf and PDF_COLUMNS.search(line)):
                flush(paragraph, page, parent)
                if TABLE_SEPARATOR.fullmatch(line):
                    continue
                following = lines[index + 1].strip() if index + 1 < len(lines) else ""
                if TABLE_SEPARATOR.fullmatch(following) or table_header is None:
                    table_header = line
                    parent = len(result) + 1
                else:
                    if len(table_header) + len(line) > 1200:
                        raise HTTPException(422, "表格行过长，请拆分表格")
                    append(table_header + "\n" + line, page, parent)
            elif not line:
                flush(paragraph, page, parent)
                table_header = None
            else:
                table_header = None
                paragraph.append(line)
        flush(paragraph, page, parent)
    if not result:
        raise HTTPException(422, "未提取到文字，扫描件请先进行 OCR")
    if len(result) > 200:
        raise HTTPException(422, "段落超过 200 个，请拆分文档")
    return result
