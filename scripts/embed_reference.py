"""Prepare the seven public, reviewed excerpts for offline installation."""

import hashlib
import json
from pathlib import Path

from backend.knowledge.documents import chunks, pages
from backend.knowledge.knowledge_search import EMBED_MODEL, embed

path = Path("reference/Apple-China.pdf")
parts = chunks(pages(path.name, path.read_bytes()))
vectors = embed([text for _, text in parts])
path.with_suffix(".json").write_text(
    json.dumps(
        dict(
            model=EMBED_MODEL, sha256=hashlib.sha256(path.read_bytes()).hexdigest(), vectors=vectors
        )
    ),
    encoding="utf8",
)
print(len(vectors), len(vectors[0]))
