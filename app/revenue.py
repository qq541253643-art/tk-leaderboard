#!/usr/bin/env python3
"""Read-only creator rewards snapshots collected from TikTok Studio."""

from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def ensure_schema(conn) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS revenue_account_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            alias TEXT NOT NULL DEFAULT '',
            phone_id TEXT NOT NULL DEFAULT '',
            owner TEXT NOT NULL DEFAULT '',
            captured_at INTEGER NOT NULL,
            timezone TEXT NOT NULL DEFAULT 'America/Los_Angeles',
            currency TEXT NOT NULL DEFAULT 'USD',
            seven_day REAL NOT NULL DEFAULT 0,
            thirty_day REAL NOT NULL DEFAULT 0,
            sixty_day REAL NOT NULL DEFAULT 0,
            daily_json TEXT NOT NULL DEFAULT '[]',
            programs_json TEXT NOT NULL DEFAULT '[]'
        );
        CREATE INDEX IF NOT EXISTS idx_revenue_account_latest
            ON revenue_account_snapshots(username, captured_at DESC);
        CREATE TABLE IF NOT EXISTS revenue_video_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            video_id TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            publish_time INTEGER,
            publish_date TEXT NOT NULL DEFAULT '',
            duration REAL,
            views INTEGER NOT NULL DEFAULT 0,
            likes INTEGER NOT NULL DEFAULT 0,
            comments INTEGER NOT NULL DEFAULT 0,
            shares INTEGER NOT NULL DEFAULT 0,
            saves INTEGER NOT NULL DEFAULT 0,
            estimated_rewards REAL NOT NULL DEFAULT 0,
            rpm REAL,
            qualified_views INTEGER,
            currency TEXT NOT NULL DEFAULT 'USD',
            programs_json TEXT NOT NULL DEFAULT '[]',
            captured_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_revenue_video_latest
            ON revenue_video_snapshots(username, video_id, captured_at DESC);
        """
    )
    video_columns = {row[1] for row in conn.execute("PRAGMA table_info(revenue_video_snapshots)")}
    if "rpm" not in video_columns:
        conn.execute("ALTER TABLE revenue_video_snapshots ADD COLUMN rpm REAL")
    if "qualified_views" not in video_columns:
        conn.execute("ALTER TABLE revenue_video_snapshots ADD COLUMN qualified_views INTEGER")
    conn.commit()


def _number(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _integer(value, default=0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def ingest_snapshot(conn, snapshot: dict) -> dict:
    ensure_schema(conn)
    username = str(snapshot.get("tiktokUsername") or snapshot.get("username") or snapshot.get("alias") or "").strip().lstrip("@")
    alias = str(snapshot.get("alias") or snapshot.get("phoneId") or "").strip()
    if not username:
        raise ValueError("收益快照缺少 TikTok 用户名")
    captured_raw = snapshot.get("capturedAt")
    if captured_raw:
        captured_at = int(datetime.fromisoformat(str(captured_raw).replace("Z", "+00:00")).timestamp())
    else:
        captured_at = int(time.time())
    owner = str(snapshot.get("owner") or "").strip()
    phone_id = str(snapshot.get("phoneId") or alias).strip()
    daily = snapshot.get("daily") or []
    programs = snapshot.get("programs") or []
    conn.execute(
        """
        INSERT INTO revenue_account_snapshots(
            username, alias, phone_id, owner, captured_at, timezone, currency,
            seven_day, thirty_day, sixty_day, daily_json, programs_json
        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            username, alias, phone_id, owner, captured_at,
            str(snapshot.get("timezone") or "America/Los_Angeles"),
            str(snapshot.get("currency") or "USD"),
            _number(snapshot.get("sevenDay")),
            _number(snapshot.get("thirtyDay")),
            _number(snapshot.get("sixtyDay")),
            json.dumps(daily, ensure_ascii=False),
            json.dumps(programs, ensure_ascii=False),
        ),
    )
    videos = snapshot.get("videos") or []
    for video in videos:
        video_id = str(video.get("videoId") or "").strip()
        if not video_id:
            continue
        rpm_raw = video.get("rpm")
        qualified_raw = video.get("qualifiedViews")
        conn.execute(
            """
            INSERT INTO revenue_video_snapshots(
                username, video_id, title, publish_time, publish_date, duration,
                views, likes, comments, shares, saves, estimated_rewards, rpm, qualified_views,
                currency, programs_json, captured_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                username, video_id, str(video.get("title") or ""),
                _integer(video.get("publishEpoch"), 0) or None,
                str(video.get("publishDate") or ""), _number(video.get("duration"), None),
                _integer(video.get("views")), _integer(video.get("likes")),
                _integer(video.get("comments")), _integer(video.get("shares")),
                _integer(video.get("saves")), _number(video.get("estimatedRewards")),
                None if rpm_raw is None else _number(rpm_raw),
                None if qualified_raw is None else _integer(qualified_raw),
                str(video.get("currency") or snapshot.get("currency") or "USD"),
                json.dumps(video.get("programs") or [], ensure_ascii=False), captured_at,
            ),
        )
    conn.commit()
    return {"username": username, "alias": alias, "videos": len(videos), "captured_at": captured_at}


def ingest_file(conn, path: str | Path) -> dict:
    with Path(path).open(encoding="utf-8") as handle:
        return ingest_snapshot(conn, json.load(handle))


def _zone(tz_name: str, config: dict):
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        return timezone(timedelta(hours=float(config.get("timezone_offset_hours", 8))))


def _parse_date(value: str | None, fallback: date) -> date:
    try:
        return date.fromisoformat(str(value or "").strip())
    except ValueError:
        return fallback


def _period_dates(today: date, range_key: str, start: str | None, end: str | None) -> tuple[date, date, str]:
    key = (range_key or "month").strip().lower()
    if key == "today":
        return today, today, "今日"
    if key == "yesterday":
        value = today - timedelta(days=1)
        return value, value, "昨日"
    if key == "week":
        return today - timedelta(days=today.weekday()), today, "本周"
    if key == "last_week":
        end_value = today - timedelta(days=today.weekday() + 1)
        return end_value - timedelta(days=6), end_value, "上周"
    if key == "last_month":
        end_value = today.replace(day=1) - timedelta(days=1)
        return end_value.replace(day=1), end_value, "上月"
    if key == "custom":
        start_value = _parse_date(start, today)
        end_value = _parse_date(end, today)
        if start_value > end_value:
            start_value, end_value = end_value, start_value
        return start_value, end_value, "自定义"
    if key == "all":
        return date(1970, 1, 1), today, "全部"
    return today.replace(day=1), today, "本月"


def _account_meta(conn, username: str) -> dict:
    try:
        row = conn.execute("SELECT owner, phone_id, status FROM accounts WHERE username=?", (username,)).fetchone()
        return dict(row) if row else {}
    except Exception:
        return {}


def report(conn, config: dict, allowed_owners=None, include_details: bool = True,
           owner: str | None = None, range_key: str = "month",
           start: str | None = None, end: str | None = None,
           account: str | None = None) -> dict:
    ensure_schema(conn)
    account_rows = conn.execute(
        """
        SELECT r.*
        FROM revenue_account_snapshots r
        WHERE r.id = (
            SELECT r2.id FROM revenue_account_snapshots r2
            WHERE r2.username = r.username
            ORDER BY r2.captured_at DESC, r2.id DESC LIMIT 1
        )
        ORDER BY r.owner, r.alias
        """
    ).fetchall()
    owners: dict[str, dict] = {}
    accounts: list[dict] = []
    summary_keys = (
        "seven_day", "thirty_day", "amount", "today", "yesterday",
        "this_week", "last_week", "month", "last_month", "creator_rewards",
    )
    total = {"accounts": 0, **{key: 0.0 for key in summary_keys}}
    owner_filter = str(owner or "").strip()
    account_filter = str(account or "").strip()
    owner_options: set[str] = set()
    period_by_user: dict[str, tuple[date, date, object]] = {}
    range_label = "本月"
    visible: set[str] = set()
    for row in account_rows:
        meta = _account_meta(conn, row["username"])
        account_owner = str(meta.get("owner") or row["owner"] or "").strip() or "未分配"
        if allowed_owners is not None and account_owner not in allowed_owners:
            continue
        owner_options.add(account_owner)
        if owner_filter and account_owner != owner_filter:
            continue
        if account_filter and row["username"] != account_filter:
            continue
        visible.add(row["username"])
        zone = _zone(str(row["timezone"] or "America/Los_Angeles"), config)
        today_date = datetime.now(zone).date()
        start_date, end_date, range_label = _period_dates(today_date, range_key, start, end)
        period_by_user[row["username"]] = (start_date, end_date, zone)
        daily = json.loads(row["daily_json"] or "[]")

        def sum_dates(low: date, high: date) -> float:
            total_value = 0.0
            for item in daily:
                try:
                    item_date = date.fromisoformat(str(item.get("date") or ""))
                except ValueError:
                    continue
                if low <= item_date <= high:
                    total_value += _number(item.get("amount"))
            return total_value

        def sum_period(key: str) -> float:
            low, high, _ = _period_dates(today_date, key, None, None)
            return sum_dates(low, high)

        period_value = sum_dates(start_date, end_date)
        today_value = sum_dates(today_date, today_date)
        yesterday_value = sum_period("yesterday")
        this_week_value = sum_period("week")
        last_week_value = sum_period("last_week")
        month_value = sum_dates(today_date.replace(day=1), today_date)
        last_month_value = sum_period("last_month")
        creator = _number(row["seven_day"])
        item = {
            "username": row["username"], "phone_id": meta.get("phone_id") or row["phone_id"] or row["alias"],
            "status": meta.get("status") or "",
            "owner": account_owner, "captured_at": int(row["captured_at"]), "currency": row["currency"],
            "seven_day": _number(row["seven_day"]), "thirty_day": _number(row["thirty_day"]),
            "amount": period_value, "today": today_value, "yesterday": yesterday_value,
            "this_week": this_week_value, "last_week": last_week_value, "month": month_value,
            "last_month": last_month_value, "creator_rewards": creator,
        }
        accounts.append(item)
        total["accounts"] += 1
        for key in summary_keys:
            total[key] += item[key]
        summary = owners.setdefault(
            account_owner,
            {"owner": account_owner, "accounts": 0, **{key: 0.0 for key in summary_keys}},
        )
        summary["accounts"] += 1
        for key in summary_keys:
            summary[key] += item[key]
    videos: list[dict] = []
    if include_details and visible:
        placeholders = ",".join("?" for _ in visible)
        rows = conn.execute(
            f"""
            SELECT v.* FROM revenue_video_snapshots v
            WHERE v.id = (
                SELECT v2.id FROM revenue_video_snapshots v2
                WHERE v2.username = v.username AND v2.video_id = v.video_id
                ORDER BY v2.captured_at DESC, v2.id DESC LIMIT 1
            ) AND v.username IN ({placeholders})
            ORDER BY v.estimated_rewards DESC, COALESCE(v.publish_time, 0) DESC
            LIMIT 500
            """,
            tuple(sorted(visible)),
        ).fetchall()
        alias_by_user = {account["username"]: account for account in accounts}
        for row in rows:
            account = alias_by_user.get(row["username"], {})
            row_keys = set(row.keys())
            official_rpm = row["rpm"] if "rpm" in row_keys else None
            qualified_views = row["qualified_views"] if "qualified_views" in row_keys else None
            estimated_rpm = (
                round(_number(row["estimated_rewards"]) * 1000.0 / int(row["views"] or 0), 4)
                if int(row["views"] or 0) > 0 else None
            )
            if range_key != "all" and row["publish_time"]:
                try:
                    low_date, high_date, zone = period_by_user[row["username"]]
                    low_epoch = int(datetime.combine(low_date, datetime.min.time(), tzinfo=zone).timestamp())
                    high_epoch = int(datetime.combine(high_date + timedelta(days=1), datetime.min.time(), tzinfo=zone).timestamp())
                    if not low_epoch <= int(row["publish_time"]) < high_epoch:
                        continue
                except (KeyError, TypeError, ValueError):
                    continue
            videos.append({
                "username": row["username"], "phone_id": account.get("phone_id", ""),
                "status": account.get("status", ""),
                "owner": account.get("owner", ""), "video_id": row["video_id"],
                "title": row["title"], "publish_time": row["publish_time"], "publish_date": row["publish_date"],
                "duration": row["duration"], "views": int(row["views"] or 0), "likes": int(row["likes"] or 0),
                "comments": int(row["comments"] or 0), "shares": int(row["shares"] or 0), "saves": int(row["saves"] or 0),
                "estimated_rewards": _number(row["estimated_rewards"]),
                "rpm": round(_number(official_rpm), 4) if official_rpm is not None else estimated_rpm,
                "qualified_views": int(qualified_views) if qualified_views is not None else None,
                "rpm_source": "official" if official_rpm is not None else "estimated",
                "currency": row["currency"],
                "captured_at": int(row["captured_at"]), "programs": json.loads(row["programs_json"] or "[]"),
            })
    return {"ok": True, "generated_at": int(time.time()), "range": range_key, "range_label": range_label,
            "owner_filter": owner_filter, "account_filter": account_filter,
            "owner_options": sorted(owner_options), "total": total,
            "owners": sorted(owners.values(), key=lambda item: (-item["amount"], item["owner"])),
            "accounts": sorted(accounts, key=lambda item: (-item["amount"], item["phone_id"])),
            "videos": videos}
