"""Downloads the 20 benchmark pages and their annotation from the OpenMantra dataset (CC BY-NC 4.0).

    python bench/fetch_pages.py

Writes ``bench/data/pages/*.jpg`` and ``bench/data/reference.json`` (Japanese text, human English translation and
the box of every text block). The download is pinned to one commit of the dataset.
"""
from __future__ import annotations

import json
import urllib.request

from common import SELECTION, data_dir

REPO = "https://raw.githubusercontent.com/mantra-inc/open-mantra-dataset"
COMMIT = "59341ad922284a8be219b7784feb5a79779a1447"


def fetch(url: str) -> bytes:
    if not url.startswith("https://"):
        raise ValueError(url)
    with urllib.request.urlopen(url, timeout=60) as r:  # noqa: S310 - fixed https host
        return r.read()


def main() -> None:
    root = data_dir()
    (root / "pages").mkdir(parents=True, exist_ok=True)
    ann_path = root / "annotation.json"
    if not ann_path.is_file():
        ann_path.write_bytes(fetch(f"{REPO}/{COMMIT}/annotation.json"))
    books = json.loads(ann_path.read_text(encoding="utf-8"))
    pages = []
    for book, index in SELECTION:
        page = next(p for b in books if b["book_title"] == book for p in b["pages"] if p["page_index"] == index)
        page_id = f"{book}_{index:02d}"
        image = root / "pages" / f"{page_id}.jpg"
        if not image.is_file():
            image.write_bytes(fetch(f"{REPO}/{COMMIT}/{page['image_paths']['ja']}"))
        pages.append({"id": page_id, "image": f"pages/{page_id}.jpg",
                      "blocks": [{"box": [t["x"], t["y"], t["w"], t["h"]], "ja": t["text_ja"],
                                  "en": t.get("text_en", "")} for t in page.get("text", [])]})
        print(page_id, len(pages[-1]["blocks"]), "blocks")
    (root / "reference.json").write_text(json.dumps({"pages": pages}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(pages)} pages, {sum(len(p['blocks']) for p in pages)} blocks in {root}")


if __name__ == "__main__":
    main()
