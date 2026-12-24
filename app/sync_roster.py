#!/usr/bin/env python3
"""Refresh data/accounts.json from the WPS multi-dimensional table."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ACCOUNTS_PATH = ROOT / "data" / "accounts.json"
REMOVED_PATH = ROOT / "data" / "removed_accounts.json"
DOC_URL = "https://www.kdocs.cn/l/clamq7avCGB4"
SHEET_ID = 2
STATUS = "【新】过中号"
ROCKET_STATUS = "已经过中（小火箭号）"
SELECTED_STATUSES = [STATUS, ROCKET_STATUS]


def parse_record(record: dict) -> dict | None:
    fields = record.get("fields") or {}
    status = str(fields.get("万粉状态") or "").strip()
    if status not in SELECTED_STATUSES:
        return None
    username = normalize_username(fields.get("主页链接"))
    if not username:
        return None
    owner_raw = str(fields.get("使用人") or "").strip()
    if status == ROCKET_STATUS and not owner_raw:
        return None
    return {
        "username": username,
        "owner": owner_raw or "未分配",
        "status": status,
        "phone_id": str(fields.get("手机编号") or "").strip(),
        "record_id": str(record.get("id") or "").strip(),
    }


def main() -> int:
    bundled = ROOT / "bin" / "kdocs-cli"
    cli = os.environ.get("KDOCS_CLI") or (str(bundled) if bundled.exists() else "kdocs-cli")
    payload = {
        "url": DOC_URL,
        "sheet_id": SHEET_ID,
        "filter": {
            "mode": "AND",
            "criteria": [
                {"field": "万粉状态", "op": "Intersected", "values": SELECTED_STATUSES}
            ],
        },
        "fields": ["主页链接", "使用人", "万粉状态", "手机编号"],
        "page_size": 1000,
        "text_value": "text",
    }
    records = []
    offset = ""
    for _ in range(20):
        request_payload = dict(payload)
        if offset:
            request_payload["offset"] = offset
        command = [
            cli,
            "dbsheet",
            "list-records",
            "--args",
            json.dumps(request_payload, ensure_ascii=False),
        ]
        proc = subprocess.run(command, capture_output=True, text=True, timeout=120)
        if proc.returncode != 0:
            print((proc.stderr or proc.stdout).strip()[-800:], file=sys.stderr)
            return proc.returncode
        try:
            result = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            print(f"无法解析 kdocs-cli 输出: {exc}", file=sys.stderr)
            return 1
        detail = result.get("detail") or {}
        batch = detail.get("records") or []
        records.extend(batch)
        offset = str(detail.get("offset") or "")
        if not offset or not batch:
            break
    rows = []
    for record in records:
        row = parse_record(record)
        if row:
            rows.append(row)
    if not rows:
        print("WPS 返回 0 个账号，保留原名单", file=sys.stderr)
        return 1
    old = []
    if ACCOUNTS_PATH.exists():
        with ACCOUNTS_PATH.open(encoding="utf-8") as handle:
            old = json.load(handle)
    old_names = {row["username"] for row in old}
    new_names = {row["username"] for row in rows}
    if old and len(rows) < len(old) * 0.5:
        print(
            f"WPS 返回 {len(rows)} 个账号，明显少于原名单 {len(old)} 个，拒绝覆盖",
            file=sys.stderr,
        )
        return 1
    added = sorted(new_names - old_names)
    removed = sorted(old_names - new_names)
    ACCOUNTS_PATH.write_text(
        json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if removed:
        old_by_name = {
            normalize_username(row.get("username")): row
            for row in old
            if normalize_username(row.get("username"))
        }
        removed_rows = [old_by_name[name] for name in removed if name in old_by_name]
        if removed_rows:
            try:
                save_removed_info(fetch_removed_wps_info(cli, removed_rows))
            except Exception as exc:
                print(f"查询移出账号的 WPS 当前状态失败: {exc}", file=sys.stderr)
    print(f"账号 {len(rows)} 个；新增 {len(added)}，移除 {len(removed)}")
    if added:
        print("新增:", ", ".join(added[:20]))
    if removed:
        print("移除:", ", ".join(removed[:20]))
    return 0


def normalize_username(value) -> str:
    text = str(value or "").strip()
    if "tiktok.com/@" in text:
        text = text.split("tiktok.com/@", 1)[1]
    text = text.split("?", 1)[0].split("/", 1)[0].strip().lstrip("@")
    return text


def list_records(cli: str, filter_obj: dict | None, page_size: int = 200) -> list[dict]:
    payload = {
        "url": DOC_URL,
        "sheet_id": SHEET_ID,
        "fields": ["主页链接", "使用人", "万粉状态", "手机编号"],
        "page_size": page_size,
        "text_value": "text",
    }
    if filter_obj:
        payload["filter"] = filter_obj
    proc = subprocess.run(
        [cli, "dbsheet", "list-records", "--args", json.dumps(payload, ensure_ascii=False)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip()[-500:])
    result = json.loads(proc.stdout)
    return ((result.get("detail") or {}).get("records")) or []


def fetch_removed_wps_info(cli: str, removed_rows: list[dict]) -> dict[str, dict]:
    by_username: dict[str, dict] = {}
    by_phone: dict[str, dict] = {}

    def remember(record: dict) -> None:
        fields = record.get("fields") or {}
        username = normalize_username(fields.get("主页链接"))
        phone = str(fields.get("手机编号") or "").strip()
        info = {
            "username": username,
            "owner": str(fields.get("使用人") or "").strip(),
            "status": str(fields.get("万粉状态") or "").strip(),
            "phone_id": phone,
        }
        if username:
            by_username[username] = info
        if phone:
            by_phone[phone.upper()] = info

    phone_ids = sorted({
        str(row.get("phone_id") or "").strip().upper()
        for row in removed_rows
        if str(row.get("phone_id") or "").strip()
    })
    if phone_ids:
        try:
            records = list_records(
                cli,
                {
                    "mode": "AND",
                    "criteria": [
                        {"field": "手机编号", "op": "Intersected", "values": phone_ids}
                    ],
                },
                page_size=min(1000, max(50, len(phone_ids) * 5)),
            )
            for record in records:
                remember(record)
        except Exception:
            pass

    missing = []
    for row in removed_rows:
        username = normalize_username(row.get("username"))
        phone = str(row.get("phone_id") or "").strip().upper()
        if username in by_username or (phone and phone in by_phone):
            continue
        missing.append(username)
    for username in missing[:20]:
        if not username:
            continue
        try:
            records = list_records(
                cli,
                {
                    "mode": "AND",
                    "criteria": [
                        {"field": "主页链接", "op": "Contains", "values": [username]}
                    ],
                },
                page_size=50,
            )
            for record in records:
                remember(record)
        except Exception:
            pass

    result: dict[str, dict] = {}
    for row in removed_rows:
        username = normalize_username(row.get("username"))
        phone = str(row.get("phone_id") or "").strip()
        info = by_username.get(username) or (
            by_phone.get(phone.upper()) if phone else None
        )
        result[username] = {
            "username": username,
            "phone_id": phone,
            "owner_old": str(row.get("owner") or "").strip(),
            "status_old": str(row.get("status") or "").strip(),
            "wps_owner": info["owner"] if info else "",
            "wps_status": info["status"] if info else "",
            "wps_phone_id": info["phone_id"] if info else "",
            "found": info is not None,
            "removed_at": int(time.time()),
        }
    return result


def save_removed_info(removed_info: dict[str, dict]) -> None:
    existing = {}
    if REMOVED_PATH.exists():
        try:
            existing = json.loads(REMOVED_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            existing = {}
    if not isinstance(existing, dict):
        existing = {}
    existing.update(removed_info)
    ordered = sorted(
        existing.items(),
        key=lambda item: int((item[1] or {}).get("removed_at") or 0),
        reverse=True,
    )[:500]
    REMOVED_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = REMOVED_PATH.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(dict(ordered), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp.replace(REMOVED_PATH)


if __name__ == "__main__":
    sys.exit(main())
