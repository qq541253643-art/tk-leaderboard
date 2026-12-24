#!/usr/bin/env python3
"""Send Feishu + Telegram alerts for new-pass accounts below follower threshold."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "app" / "config.json"
DB_PATH = ROOT / "data" / "leaderboard.db"
STATE_KEY = "low_follower_notify_state"
DEFAULT_THRESHOLD = 10000


def load_config() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def local_date(config: dict) -> str:
    offset = float(config.get("timezone_offset_hours", 8))
    return datetime.now(timezone(timedelta(hours=offset))).strftime("%Y-%m-%d")


def get_state(conn, key: str):
    row = conn.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    if not row:
        return None
    try:
        return json.loads(row[0])
    except (TypeError, json.JSONDecodeError):
        return None


def set_state(conn, key: str, value) -> None:
    conn.execute(
        "INSERT INTO state(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value, ensure_ascii=False)),
    )


def get_low_accounts(conn, threshold: int) -> list[dict]:
    rows = conn.execute(
        """
        SELECT a.username, a.phone_id, a.owner, s.followers
        FROM accounts a
        JOIN account_snapshots s ON s.id = (
            SELECT id FROM account_snapshots
            WHERE username = a.username
            ORDER BY captured_at DESC, id DESC LIMIT 1
        )
        WHERE a.status = '【新】过中号'
          AND s.followers IS NOT NULL
          AND s.followers < ?
        """,
        (threshold,),
    ).fetchall()
    items = [
        {
            "username": str(row["username"] or ""),
            "phone_id": str(row["phone_id"] or ""),
            "owner": str(row["owner"] or ""),
            "followers": int(row["followers"] or 0),
        }
        for row in rows
    ]
    items.sort(key=lambda item: (item["followers"], item["owner"], item["username"]))
    return items


def build_message(items: list[dict], threshold: int) -> str:
    lines = [
        f"【补粉提醒】{len(items)} 个【新】过中号粉丝量低于 {threshold:,}，请及时补粉："
    ]
    for item in items[:50]:
        lines.append(
            f"{item['phone_id'] or '--'}  {item['username']}  {item['followers']:,} 粉  "
            f"负责人：{item['owner'] or '未分配'}"
        )
    if len(items) > 50:
        lines.append(f"…另有 {len(items) - 50} 个账号，请到面板补粉提醒页查看")
    lines.append("（数据来自最新账号快照）")
    return "\n".join(lines)


def send_notification(text: str, config: dict) -> str:
    host = str(config.get("notify_panel_host") or "").strip()
    if not host:
        raise RuntimeError("notify_panel_host 未配置")
    user = str(config.get("notify_panel_user") or "root").strip()
    port = int(config.get("notify_panel_port") or 22)
    key = str(config.get("notify_ssh_key") or "").strip()
    known_hosts = str(config.get("notify_known_hosts") or "").strip()
    remote_command = str(
        config.get("notify_panel_command") or "python3 /root/bin/telegram-send.py"
    ).strip()
    command = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=15",
        "-o",
        "StrictHostKeyChecking=accept-new",
    ]
    if known_hosts:
        command += ["-o", f"UserKnownHostsFile={os.path.expanduser(known_hosts)}"]
    if key:
        command += ["-i", os.path.expanduser(key), "-o", "IdentitiesOnly=yes"]
    if port != 22:
        command += ["-p", str(port)]
    command += [f"{user}@{host}", remote_command]
    proc = subprocess.run(
        command,
        input=text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=float(config.get("notify_timeout_seconds") or 45),
    )
    output = ((proc.stdout or "") + (proc.stderr or "")).strip()
    if proc.returncode != 0:
        raise RuntimeError(f"通知发送失败 rc={proc.returncode}")
    return output[:300] or "sent"


def notify_low_followers(
    conn,
    config: dict | None = None,
    force: bool = False,
    dry_run: bool = False,
) -> str:
    config = config or load_config()
    if not force and not bool(config.get("low_follower_notify_enabled", False)):
        return "disabled"
    threshold = int(config.get("low_follower_threshold", DEFAULT_THRESHOLD))
    items = get_low_accounts(conn, threshold)
    today = local_date(config)
    state = get_state(conn, STATE_KEY)
    if not isinstance(state, dict):
        state = {}
    if not items:
        if state.get("usernames"):
            set_state(conn, STATE_KEY, {"date": today, "usernames": []})
            conn.commit()
        return "none"
    usernames = sorted(item["username"] for item in items)
    last_usernames = sorted(str(name) for name in (state.get("usernames") or []))
    last_date = str(state.get("date") or "")
    should_send = force or last_date != today or last_usernames != usernames
    if not should_send:
        return "dedupe"
    message = build_message(items, threshold)
    if dry_run:
        return "DRY " + message
    result = send_notification(message, config)
    set_state(
        conn,
        STATE_KEY,
        {
            "date": today,
            "usernames": usernames,
            "notified_at": int(time.time()),
            "followers": {item["username"]: item["followers"] for item in items},
        },
    )
    conn.commit()
    return "sent" if not result else f"sent: {result}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--test", action="store_true", help="发送一条通道测试消息")
    args = parser.parse_args()
    config = load_config()
    if args.test:
        message = "【测试】TK 账号数据榜单补粉提醒通知通道已接入（Telegram + 飞书）"
        if args.dry_run:
            print("DRY " + message)
            return 0
        print(send_notification(message, config))
        return 0
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        print(notify_low_followers(conn, config, force=args.force, dry_run=args.dry_run))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
