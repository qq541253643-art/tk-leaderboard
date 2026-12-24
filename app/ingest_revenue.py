#!/usr/bin/env python3
"""Import read-only revenue snapshots exported by Prism into the dashboard DB."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "leaderboard.db"
APP_DIR = ROOT / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))
import revenue


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", nargs="*", help="snapshot JSON files or directories")
    args = parser.parse_args()
    files: list[Path] = []
    for raw in args.paths:
        path = Path(raw)
        if path.is_dir():
            files.extend(sorted(path.glob("*.json")))
        else:
            files.append(path)
    if not files:
        raise SystemExit("请提供收益快照 JSON 文件或目录")
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        revenue.ensure_schema(conn)
        results = []
        for path in files:
            result = revenue.ingest_file(conn, path)
            results.append({"file": str(path), **result})
        print(json.dumps({"ok": True, "ingested": len(results), "results": results}, ensure_ascii=False))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
