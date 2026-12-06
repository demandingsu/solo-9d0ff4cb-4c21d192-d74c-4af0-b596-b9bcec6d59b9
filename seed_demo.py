"""Seed the demo handout for the sentence-scoped term-replacement walkthrough.

The data is shaped to exercise every rule of the “按句换译词” feature:

* 旧词「道路」currently appears in four translation sentences;
* 译文第 2 句 is a **shared** translation directly paired with both
  原文第 2 句 and 原文第 3 句 — ticking only source 2 makes it blocked
  (it also corresponds to the unticked source 3);
* 译文第 1 / 3 / 4 句 are paired with a single source each and contain the
  old term multiple times (literal replace-all preview);
* 译文第 5 句 has no occurrence of the old term and is filtered out;
* a fixed page break at 原文第 3 句后 / 译文第 2 句后 is stored and must
  survive a replacement (the feature only updates target text).

Usage:

    python seed_demo.py                # use $BILINGUAL_DB or ./instance/handout.db
    python seed_demo.py --db /tmp/demo.db
    python seed_demo.py --reset        # delete the database file and reseed

The seeding is idempotent: if the chosen document already contains source
sentences, the script reports “skipped” unless ``--reset`` is given.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import SCHEMA  # noqa: E402

DOCUMENT_TITLE = "《道德经》双语讲义 · 译词修订演示"
SOURCE_LANG = "英文原文"
TARGET_LANG = "中文译文"

# 1-based book order.
SOURCES = [
    "The way that can be spoken is not the eternal Way.",
    "The way that can be walked is not the constant way.",
    "When the great Way is abandoned, benevolence and righteousness arise.",
    "The Way gives birth to the One; the One gives birth to the Two; "
    "the Two gives birth to the Three; the Three gives birth to all things.",
    "Humanity follows earth; earth follows heaven; heaven follows the Way; "
    "the Way follows nature.",
    "The name that can be named is not the eternal name.",
]

TARGETS = [
    "可以言说的道路，不是永恒的道路。",
    "可以行走的道路，不是恒常的道路；伟大的道路被抛弃时，仁义便出现了。",
    "道路生出一，一生二，二生三，三生出万物。",
    "人取法于地，地取法于天，天取法于道路，道路取法于自然。",
    "可以命名的名，不是永恒的名。",
]

# (source position, target position) direct correspondences.
# Target position 2 is shared by source positions 2 and 3.
PAIRS = [(1, 1), (2, 2), (3, 2), (4, 3), (5, 4), (6, 5)]

# Fixed printed page boundary after source 3 / target 2; it does not cross
# any of the pairs above.
PAGE_BREAK = (3, 2)

OLD_WORD = "道路"
NEW_WORD = "道"


def default_db_path() -> str:
    return os.environ.get(
        "BILINGUAL_DB",
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "instance", "handout.db"),
    )


def connect(db_path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(SCHEMA)
    return db


def seed_demo(db_path: str, reset: bool = False) -> dict:
    if reset and os.path.exists(db_path):
        for suffix in ("", "-wal", "-shm"):
            path = db_path + suffix
            if os.path.exists(path):
                os.remove(path)

    db = connect(db_path)
    try:
        doc = db.execute("SELECT id FROM document ORDER BY id LIMIT 1").fetchone()
        if doc is None:
            cur = db.execute(
                "INSERT INTO document (title, source_lang, target_lang) "
                "VALUES (?, ?, ?)",
                (DOCUMENT_TITLE, SOURCE_LANG, TARGET_LANG),
            )
            document_id = cur.lastrowid
        else:
            document_id = doc["id"]

        existing = db.execute(
            "SELECT COUNT(*) AS c FROM source_sentence WHERE document_id = ?",
            (document_id,),
        ).fetchone()["c"]
        if existing:
            return {
                "skipped": True,
                "db_path": db_path,
                "document_id": document_id,
                "source_count": existing,
            }

        source_ids = []
        for position, text in enumerate(SOURCES, start=1):
            cur = db.execute(
                "INSERT INTO source_sentence (document_id, position, text) "
                "VALUES (?, ?, ?)",
                (document_id, position, text),
            )
            source_ids.append(cur.lastrowid)

        target_ids = []
        for position, text in enumerate(TARGETS, start=1):
            cur = db.execute(
                "INSERT INTO target_sentence (document_id, position, text) "
                "VALUES (?, ?, ?)",
                (document_id, position, text),
            )
            target_ids.append(cur.lastrowid)

        for source_position, target_position in PAIRS:
            db.execute(
                "INSERT INTO pair (source_id, target_id) VALUES (?, ?)",
                (source_ids[source_position - 1], target_ids[target_position - 1]),
            )

        k, t = PAGE_BREAK
        db.execute(
            "INSERT INTO page_break (document_id, k, t) VALUES (?, ?, ?)",
            (document_id, k, t),
        )
        db.commit()

        return {
            "skipped": False,
            "db_path": db_path,
            "document_id": document_id,
            "source_ids": source_ids,
            "target_ids": target_ids,
            "page_break": PAGE_BREAK,
            "old_word": OLD_WORD,
            "new_word": NEW_WORD,
        }
    finally:
        db.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed the term-replacement demo handout.")
    parser.add_argument("--db", default=default_db_path(), help="SQLite database path")
    parser.add_argument("--reset", action="store_true", help="Delete the database first")
    args = parser.parse_args(argv)

    result = seed_demo(args.db, reset=args.reset)
    if result["skipped"]:
        print(
            f"跳过：{args.db} 中文档 id={result['document_id']} 已有 "
            f"{result['source_count']} 句原文，演示数据未重复写入。"
            "如需重建请加 --reset。"
        )
        return 0

    print(f"演示数据已写入 {result['db_path']}（文档 id={result['document_id']}）")
    print(f"  原文 {len(result['source_ids'])} 句 / 译文 {len(result['target_ids'])} 句 / 对照 {len(PAIRS)} 条")
    print(f"  固定分页点：原文第 {PAGE_BREAK[0]} 句后 / 译文第 {PAGE_BREAK[1]} 句后")
    print(f"  换词演示：旧词「{OLD_WORD}」→ 新词「{NEW_WORD}」")
    print()
    print("建议的讲义页演示路径：")
    print("  1) 只勾选原文第 1、2 句，生成预览：")
    print("     - 译文第 1 句可勾选（替换 2 处）；")
    print("     - 译文第 2 句与原文第 2、3 句共用，因第 3 句未勾选而不可勾选，")
    print("       页面会列出未勾选的原文第 3 句。")
    print("  2) 改勾原文第 1、2、3 句再预览：译文第 2 句变为可勾选（替换 3 处）。")
    print("  3) 勾选要保存的译句并保存：仅所选译文文字更新，序、对照、分页不变；")
    print("     译文第 3、4 句（对应未勾选的原文第 4、5 句）保持「道路」不变。")
    print("  4) 预览后直接改动/删除某条选中译句（或其对照），再保存：")
    print("     该句被标“需重看”，整批退回且无任何写入。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
