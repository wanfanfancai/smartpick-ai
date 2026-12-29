"""V0.13 tests for scope, incremental indexing, conflicts and context."""

import io
import json
from uuid import uuid4

from docx import Document
from fastapi.testclient import TestClient

from backend.knowledge import documents as docs
from backend.knowledge import knowledge as kb
from backend.knowledge.chunking import fragments
from backend.knowledge.knowledge_search import NO_ANSWER
from backend.main import app


def staff_client(store=0):
    client = TestClient(app)
    client.post(f"/api/staff/{store}/login", json={"code": "1234"}).raise_for_status()
    return client


def upload(client, title, text, store=0, **scope):
    path = f"/api/staff/{store}/knowledge"
    doc = client.post(
        path, data={"title": title, **scope}, files={"document": ("manual.md", text.encode())}
    )
    return path + "/" + doc.raise_for_status().json()


def publish(client, path, value=True):
    client.patch(path, json={"published": value}).raise_for_status()


def test_scope_hash_and_table_parent():
    staff = staff_client()
    title = "清浦存包 " + uuid4().hex[:8]
    text = "# 服务\n\n## 清浦存包\n\n| 日期 | 开放时间 |\n| --- | --- |\n| 周末 | 10:30 |\n| 工作日 | 09:30 |"
    first = upload(staff, title, text, local_only=True)
    assert upload(staff, title, text.replace("\n", "\r\n"), local_only=True) == first
    all_stores = upload(staff, title, text)
    assert first != all_stores
    preview = staff.get(first + "/parts").raise_for_status().json()
    assert [row["parent_seq"] for row in preview] == [1, 1]
    assert preview[0]["section"] == "服务 / 清浦存包"
    assert "日期 | 开放时间" in preview[0]["body"] and "周末 | 10:30" in preview[0]["body"]
    assert staff_client(1).get(first.replace("/0/", "/1/") + "/parts").status_code == 404
    assert staff_client(2).get(first.replace("/0/", "/2/") + "/parts").status_code == 404
    publish(staff, first)
    try:
        hit = kb.answer(0, "清浦存包周末开放时间")["citation"]
        assert hit["source_file"] == "manual.md" and hit["store_scope"] == 0
        assert "10:30" in hit["body"] and "09:30" not in hit["body"]
        assert kb.answer(1, "清浦存包周末开放时间")["answer"] == NO_ANSWER
        assert kb.answer(2, "清浦存包周末开放时间")["answer"] == NO_ANSWER
        publish(staff, all_stores)
        assert staff.get(first + "/parts").is_success
        assert kb.answer(1, "清浦存包周末开放时间")["citation"]
    finally:
        publish(staff, first, False)
        publish(staff, all_stores, False)


def test_authorized_incremental_index_and_archive_race(monkeypatch):
    staff = staff_client()
    title = "青鹭导览 " + uuid4().hex[:8]
    first = upload(staff, title, "青鹭导览在东门集合。\n\n接待时间为八点。")
    batches = []
    pause = [None]

    def embed(texts):
        batches.append(texts)
        if pause[0]:
            publish(staff, pause[0], False)
        return [[1.0] * docs.DIMENSIONS for _ in texts]

    monkeypatch.setattr(kb, "embed", embed)
    assert staff.post(first + "/embed", json={"consent": False}).status_code == 422
    staff.post(first + "/embed", json={"consent": True}).raise_for_status()
    assert len(batches[0]) == 2
    second = upload(staff, title, "青鹭导览在东门集合。\n\n接待时间为九点。")
    staff.post(second + "/embed", json={"consent": True}).raise_for_status()
    assert batches[1] == ["接待时间为九点。"]
    second_id = second.rsplit("/", 1)[-1]
    part = docs.parts_for(0, second_id)[0]
    assert docs.stored_vector(part) and docs.stored_vector({**part, "body": "changed"}) is None
    assert docs.stored_vector({**part, "embedding_model": "legacy"}) is None
    third = upload(staff, title, "青鹭导览在东门集合。\n\n接待时间为十点。")
    pause[0] = third
    assert staff.post(third + "/embed", json={"consent": True}).status_code == 409
    assert docs.parts_for(0, third.rsplit("/", 1)[-1])[0]["remote"] == 0


def test_channel_conflict_and_stale_citation():
    staff = staff_client()
    dealer = upload(staff, "杏禾门店寄存", "杏禾寄存期限为3天。")
    official = upload(staff, "杏禾直营寄存", "杏禾寄存期限为5天。", channel="official")
    conflicting = upload(staff, "杏禾寄存补充附件", "杏禾寄存期限为7天。")
    try:
        publish(staff, dealer)
        publish(staff, official)
        assert "3天" in kb.answer(0, "杏禾寄存期限")["answer"]
        assert "5天" in kb.answer(0, "Apple Store 杏禾寄存期限")["answer"]
        publish(staff, conflicting)
        response = kb.answer(0, "杏禾寄存期限")
        assert response["answer"] == NO_ANSWER and "冲突" in response["mode"]
        publish(staff, conflicting, False)
        evidence = kb.search(0, "杏禾寄存期限")
        publish(staff, dealer, False)
        assert kb.extract_answer(0, "杏禾寄存期限", False, evidence)["citation"] is None
    finally:
        for path in (dealer, official, conflicting):
            publish(staff, path, False)


def test_context_rewrite_is_scoped_to_the_conversation():
    client = TestClient(app)
    client.get("/api/shop/0").raise_for_status()
    base = "/api/shop/0/chats"

    def ask(chat, revision, text):
        response = client.post(f"{base}/{chat}/stream", json={"text": text, "revision": revision})
        frame = json.loads(response.raise_for_status().text.strip().splitlines()[-1][6:])
        assert frame["kind"] == "done"
        return frame["data"]

    thread = client.post(base).raise_for_status().json()["id"]
    ask(thread, 0, "推荐 iPhone Air")
    reply = ask(thread, 1, "那这款厚度是多少？")
    policy = next(r for r in reply["results"] if r["tool"] == "policy")
    assert "5.64 毫米" in policy["text"]
    assert reply["question"] == "那这款厚度是多少？"
    other = client.post(base).raise_for_status().json()["id"]
    missing = ask(other, 0, "这款刷新率是多少？")
    assert next(r for r in missing["results"] if r["tool"] == "policy")["text"] == NO_ANSWER


def test_structured_extraction_preserves_headings_and_pdf_page():
    word = Document()
    word.add_heading("门店手册", 1)
    word.add_heading("样机点检", 2)
    word.add_paragraph("开店前核对登记。")
    raw = io.BytesIO()
    word.save(raw)
    (part,) = fragments(docs.pages("manual.docx", raw.getvalue(), layout=True))
    assert part.section == "门店手册 / 样机点检"
    pdf = fragments(
        ["第一章 寄存须知\n请填写姓名。", "第二章 寄存时间\n日期   开放时段\n周末   10:30"],
        pdf=True,
    )
    assert pdf[-1].page == 2 and pdf[-1].section == "第二章 寄存时间"
    assert "开放时段" in pdf[-1].body and "10:30" in pdf[-1].body
