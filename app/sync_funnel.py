#!/usr/bin/env python3
"""Build the monthly Google -> Hangzhou TK funnel snapshot from WPS."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FUNNEL_PATH = ROOT / "data" / "funnel.json"
DOC_URL = "https://www.kdocs.cn/l/clamq7avCGB4"
TK_SHEET_ID = 2
GOOGLE_SHEET_ID = 40
OLD_ACCOUNTS_SHEET_ID = 25
NEW_PASS_STATUS = "【新】过中号"
OTHER_STATUS_ORDER = [
    "正在投流",
    "复开中",
    "投流暂停",
    "掉中-永封",
    "封禁无法登录",
]
IGNORED_STATUSES = {"已经过中（小火箭号）"}
MONTH_RE = re.compile(r"^(\d{4})[/-](\d{1,2})")


def resolve_cli() -> str:
    bundled = ROOT / "bin" / "kdocs-cli"
    return os.environ.get("KDOCS_CLI") or (
        str(bundled) if bundled.exists() else "kdocs-cli"
    )


def normalize_username(value) -> str:
    text = str(value or "").strip()
    if "tiktok.com/@" in text:
        text = text.split("tiktok.com/@", 1)[1]
    text = text.split("?", 1)[0].split("/", 1)[0].strip().lstrip("@")
    return text.lower()


def month_key(value) -> str:
    match = MONTH_RE.match(str(value or "").strip())
    if not match:
        return ""
    return f"{int(match.group(1)):04d}-{int(match.group(2)):02d}"


def fetch_all_records(cli: str, sheet_id: int, fields: list[str]) -> list[dict]:
    records: list[dict] = []
    offset = ""
    while True:
        payload = {
            "url": DOC_URL,
            "sheet_id": sheet_id,
            "fields": fields,
            "page_size": 1000,
            "text_value": "text",
            "show_record_extra_info": True,
        }
        if offset:
            payload["offset"] = offset
        proc = subprocess.run(
            [cli, "dbsheet", "list-records", "--args", json.dumps(payload, ensure_ascii=False)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or proc.stdout).strip()[-500:])
        result = json.loads(proc.stdout)
        detail = result.get("detail") or {}
        batch = detail.get("records") or []
        records.extend(batch)
        offset = str(detail.get("offset") or "")
        if not offset or not batch:
            break
    return records


def month_range(start: str, end: str) -> list[str]:
    year, month = (int(part) for part in start.split("-", 1))
    end_year, end_month = (int(part) for part in end.split("-", 1))
    months = []
    while (year, month) <= (end_year, end_month):
        months.append(f"{year:04d}-{month:02d}")
        month += 1
        if month > 12:
            year += 1
            month = 1
    return months


def current_month() -> str:
    zone = timezone(timedelta(hours=8))
    return datetime.now(zone).strftime("%Y-%m")


def build_report(
    google_records: list[dict],
    tk_records: list[dict],
    old_records: list[dict],
    now_month: str | None = None,
) -> dict:
    old_names = set()
    for record in old_records:
        fields = record.get("fields") or {}
        for key in ("主页链接", "账号"):
            name = normalize_username(fields.get(key))
            if name:
                old_names.add(name)

    google_by_month: Counter[str] = Counter()
    for record in google_records:
        fields = record.get("fields") or {}
        month = month_key(fields.get("注册时间"))
        if month:
            google_by_month[month] += 1

    tk_by_month: dict[str, Counter[str]] = defaultdict(Counter)
    normal_traffic_total = 0
    for record in tk_records:
        fields = record.get("fields") or {}
        status = str(fields.get("万粉状态") or "").strip()
        owner = str(fields.get("使用人") or "").strip()
        username = normalize_username(fields.get("主页链接") or fields.get("id"))
        if not status or not (owner or username):
            continue
        if status in IGNORED_STATUSES:
            continue
        if status == "正在投流":
            normal_traffic_total += 1
        if username and username in old_names:
            continue
        month = month_key(record.get("createdTime"))
        if not month:
            continue
        tk_by_month[month][status] += 1

    google_months = {month for month, count in google_by_month.items() if count}
    tk_months = {month for month, counts in tk_by_month.items() if sum(counts.values())}
    start_month = min(google_months) if google_months else (min(tk_months) if tk_months else None)
    if not start_month:
        raise ValueError("WPS 返回的谷歌自注册和杭州 tk 均没有有效数据")
    end_month = max(google_months | tk_months)
    today_month = now_month or current_month()
    if today_month >= start_month:
        end_month = max(end_month, today_month)

    status_order = list(OTHER_STATUS_ORDER)
    for counts in tk_by_month.values():
        for status in counts:
            if (
                status != NEW_PASS_STATUS
                and status not in IGNORED_STATUSES
                and status not in status_order
            ):
                status_order.append(status)

    months = []
    totals = {
        "google": 0,
        "entered": 0,
        "new_pass": 0,
        "other": 0,
        "statuses": {status: 0 for status in status_order},
    }
    for month in month_range(start_month, end_month):
        counts = tk_by_month.get(month, Counter())
        new_pass = int(counts.get(NEW_PASS_STATUS, 0))
        statuses = {status: int(counts.get(status, 0)) for status in status_order}
        other = sum(statuses.values())
        entered = new_pass + other
        google = int(google_by_month.get(month, 0))
        months.append(
            {
                "month": month,
                "google": google,
                "entered": entered,
                "new_pass": new_pass,
                "other": other,
                "statuses": statuses,
            }
        )
        totals["google"] += google
        totals["entered"] += entered
        totals["new_pass"] += new_pass
        totals["other"] += other
        for status in status_order:
            totals["statuses"][status] += statuses[status]

    return {
        "generated_at": int(time.time()),
        "normal_traffic_total": normal_traffic_total,
        "new_pass_status": NEW_PASS_STATUS,
        "status_order": status_order,
        "months": months,
        "totals": totals,
    }


def main() -> int:
    cli = resolve_cli()
    try:
        google_records = fetch_all_records(
            cli, GOOGLE_SHEET_ID, ["编号", "注册时间"]
        )
        tk_records = fetch_all_records(
            cli,
            TK_SHEET_ID,
            ["主页链接", "使用人", "万粉状态", "手机编号", "id"],
        )
        old_records = fetch_all_records(
            cli, OLD_ACCOUNTS_SHEET_ID, ["主页链接", "账号"]
        )
        if not google_records:
            raise ValueError("谷歌自注册返回 0 条，保留原漏斗数据")
        if not tk_records:
            raise ValueError("杭州 tk 返回 0 条，保留原漏斗数据")
        report = build_report(google_records, tk_records, old_records)
    except Exception as exc:
        print(f"同步漏斗失败: {exc}", file=sys.stderr)
        return 1

    FUNNEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = FUNNEL_PATH.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    tmp.replace(FUNNEL_PATH)
    totals = report["totals"]
    print(
        f"漏斗已更新：{len(report['months'])} 个月；"
        f"谷歌 {totals['google']}，进入杭州tk {totals['entered']}，"
        f"新过中号 {totals['new_pass']}，其他 {totals['other']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
