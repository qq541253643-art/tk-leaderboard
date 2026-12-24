#!/usr/bin/env python3
"""Apply data/accounts.json to SQLite without fetching TikTok data."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import collector


def collector_running() -> bool:
    if not collector.LOCK_PATH.exists():
        return False
    try:
        pid = int(collector.LOCK_PATH.read_text().strip())
        os.kill(pid, 0)
        return True
    except (ValueError, ProcessLookupError, PermissionError, OSError):
        return False


def build_logs(current: dict, roster: dict) -> list[tuple]:
    now = int(time.time())
    removed_map = {}
    removed_path = collector.DATA_DIR / "removed_accounts.json"
    if removed_path.exists():
        try:
            loaded = json.loads(removed_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                removed_map = loaded
        except (OSError, json.JSONDecodeError):
            removed_map = {}
    logs = []
    for username in sorted(set(roster) - set(current)):
        owner, status, phone_id, _ = roster[username]
        logs.append((
            now, "added", username, phone_id, "", owner, "", status,
            f"新增进入监控名单（{status or '未知状态'}）",
        ))
    for username in sorted(set(current) - set(roster)):
        owner_old, status_old, phone_old, _ = current[username]
        info = removed_map.get(username) or {}
        found = bool(info.get("found"))
        wps_owner = str(info.get("wps_owner") or "").strip()
        wps_status = str(info.get("wps_status") or "").strip()
        if found:
            parts = []
            if wps_status:
                parts.append("WPS 当前状态：" + wps_status)
            if wps_owner and wps_owner != owner_old:
                parts.append("WPS 当前负责人：" + wps_owner)
            detail = "从监控名单移出" + (
                "；" + "，".join(parts) if parts else ""
            )
        else:
            detail = "从监控名单移出；WPS 中未查到当前记录"
        logs.append((
            now, "removed", username, phone_old, owner_old, wps_owner,
            status_old, wps_status, detail,
        ))
    for username in sorted(set(current) & set(roster)):
        old_owner, old_status, old_phone, _ = current[username]
        new_owner, new_status, new_phone, _ = roster[username]
        phone_id = new_phone or old_phone
        if old_owner != new_owner:
            logs.append((
                now, "owner_changed", username, phone_id,
                old_owner, new_owner, old_status, new_status,
                f"负责人由 {old_owner or '未分配'} 调整为 {new_owner or '未分配'}",
            ))
        if old_phone != new_phone:
            logs.append((
                now, "phone_changed", username, new_phone or old_phone,
                old_owner, new_owner, old_status, new_status,
                f"手机编号由 {old_phone or '空'} 改为 {new_phone or '空'}",
            ))
        if old_status != new_status:
            logs.append((
                now, "status_changed", username, phone_id,
                old_owner, new_owner, old_status, new_status,
                f"状态由 {old_status or '空'} 改为 {new_status or '空'}",
            ))
    return logs


def main() -> int:
    if collector_running():
        print("collector running; skip roster apply")
        return 0
    config = collector.load_config()
    conn = collector.connect()
    collector.init_db(conn)
    try:
        rows = json.loads(collector.ACCOUNTS_PATH.read_text(encoding="utf-8"))
        roster = {}
        for row in rows:
            username = collector.normalize_username(row.get("username"))
            if not username:
                continue
            roster[username] = (
                str(row.get("owner") or "未分配").strip(),
                str(row.get("status") or "").strip(),
                str(row.get("phone_id") or "").strip(),
                str(row.get("record_id") or "").strip(),
            )
        current = {
            row["username"]: (
                row["owner"] or "",
                row["status"] or "",
                row["phone_id"] or "",
                row["record_id"] or "",
            )
            for row in conn.execute(
                "SELECT username, owner, status, phone_id, record_id FROM accounts"
            )
        }
        if current == roster:
            print("roster already applied")
            return 0
        for entry in build_logs(current, roster):
            conn.execute(
                "INSERT INTO roster_logs(changed_at, event, username, phone_id, "
                "owner_old, owner_new, status_old, status_new, detail) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
                entry,
            )
        accounts = collector.load_accounts(conn)
        collector.rebuild_daily(conn, config)
        print(f"applied {len(accounts)} accounts")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
