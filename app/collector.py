#!/usr/bin/env python3
"""Collect TikTok account, video and profile stats into SQLite."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from html import unescape
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "app" / "config.json"
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "leaderboard.db"
ACCOUNTS_PATH = DATA_DIR / "accounts.json"
COOKIE_JAR = DATA_DIR / "tiktok-cookies.txt"
LOCK_PATH = DATA_DIR / "collector.lock"
LOG_PATH = DATA_DIR / "collector.log"

PROFILE_RE = re.compile(
    r"<script[^>]+id=[\"']__UNIVERSAL_DATA_FOR_REHYDRATION__[\"'][^>]*>(.*?)</script>",
    re.S,
)


def profile_stats_suspicious(followers, hearts, video_count) -> bool:
    if followers is None or hearts is None or video_count is None:
        return True
    if followers < 0 or hearts < 0 or video_count < 0:
        return True
    if followers == 0 and (hearts > 0 or video_count > 0):
        return True
    return False


def load_config() -> dict:
    with CONFIG_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


def save_config(config: dict) -> None:
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(config, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    tmp.replace(CONFIG_PATH)


def local_tz(config: dict) -> timezone:
    return timezone(timedelta(hours=float(config.get("timezone_offset_hours", 8))))


def local_date(epoch: int, config: dict) -> str:
    return datetime.fromtimestamp(epoch, local_tz(config)).strftime("%Y-%m-%d")


def next_schedule_epoch(config: dict, now: int | None = None) -> int:
    zone = local_tz(config)
    current = datetime.fromtimestamp(now if now is not None else time.time(), zone)
    times = config.get("schedule_times") or []
    if not times:
        return int(time.time() + float(config.get("interval_hours", 12)) * 3600)
    candidates = []
    for offset in range(0, 3):
        day = (current + timedelta(days=offset)).date()
        for value in times:
            try:
                hour, minute = [int(part) for part in str(value).split(":")[:2]]
            except (TypeError, ValueError):
                continue
            candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone)
            if candidate > current:
                candidates.append(candidate)
    return int(min(candidates).timestamp()) if candidates else int(time.time() + 86400)


def latest_slot_epoch(config: dict, now: int | None = None) -> int:
    zone = local_tz(config)
    current = datetime.fromtimestamp(now if now is not None else time.time(), zone)
    times = config.get("schedule_times") or []
    if not times:
        return 0
    candidates = []
    for offset in (0, -1):
        day = (current + timedelta(days=offset)).date()
        for value in times:
            try:
                hour, minute = [int(part) for part in str(value).split(":")[:2]]
            except (TypeError, ValueError):
                continue
            candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone)
            if candidate <= current:
                candidates.append(candidate)
    return int(max(candidates).timestamp()) if candidates else 0


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS accounts (
            username TEXT PRIMARY KEY,
            owner TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT '',
            phone_id TEXT NOT NULL DEFAULT '',
            record_id TEXT NOT NULL DEFAULT '',
            updated_at INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS videos (
            video_id TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            create_time INTEGER NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            url TEXT NOT NULL DEFAULT '',
            duration INTEGER,
            first_seen INTEGER NOT NULL,
            last_seen INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_videos_username ON videos(username);
        CREATE INDEX IF NOT EXISTS idx_videos_create_time ON videos(create_time);
        CREATE TABLE IF NOT EXISTS video_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            video_id TEXT NOT NULL,
            captured_at INTEGER NOT NULL,
            play INTEGER,
            like_count INTEGER,
            comment_count INTEGER,
            share_count INTEGER,
            save_count INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_video_snapshots_video
            ON video_snapshots(video_id, captured_at);
        CREATE TABLE IF NOT EXISTS account_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            captured_at INTEGER NOT NULL,
            followers INTEGER,
            hearts INTEGER,
            video_count INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_account_snapshots_username
            ON account_snapshots(username, captured_at);
        CREATE TABLE IF NOT EXISTS daily_metrics (
            date TEXT NOT NULL,
            owner TEXT NOT NULL,
            accounts_posted INTEGER NOT NULL DEFAULT 0,
            videos_posted INTEGER NOT NULL DEFAULT 0,
            play INTEGER NOT NULL DEFAULT 0,
            like_count INTEGER NOT NULL DEFAULT 0,
            comment_count INTEGER NOT NULL DEFAULT 0,
            share_count INTEGER NOT NULL DEFAULT 0,
            save_count INTEGER NOT NULL DEFAULT 0,
            followers INTEGER NOT NULL DEFAULT 0,
            hearts INTEGER NOT NULL DEFAULT 0,
            captured_at INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (date, owner)
        );
        CREATE TABLE IF NOT EXISTS account_daily (
            date TEXT NOT NULL,
            username TEXT NOT NULL,
            new_videos INTEGER NOT NULL DEFAULT 0,
            play_growth INTEGER NOT NULL DEFAULT 0,
            like_growth INTEGER NOT NULL DEFAULT 0,
            comment_growth INTEGER NOT NULL DEFAULT 0,
            share_growth INTEGER NOT NULL DEFAULT 0,
            save_growth INTEGER NOT NULL DEFAULT 0,
            followers_growth INTEGER NOT NULL DEFAULT 0,
            hearts_growth INTEGER NOT NULL DEFAULT 0,
            captured_at INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (date, username)
        );
        CREATE TABLE IF NOT EXISTS state (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS roster_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            changed_at INTEGER NOT NULL,
            event TEXT NOT NULL DEFAULT '',
            username TEXT NOT NULL DEFAULT '',
            phone_id TEXT NOT NULL DEFAULT '',
            owner_old TEXT NOT NULL DEFAULT '',
            owner_new TEXT NOT NULL DEFAULT '',
            status_old TEXT NOT NULL DEFAULT '',
            status_new TEXT NOT NULL DEFAULT '',
            detail TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_roster_logs_changed_at
            ON roster_logs(changed_at);
        """
    )
    video_cols = {row[1] for row in conn.execute("PRAGMA table_info(videos)")}
    if "duration" not in video_cols:
        conn.execute("ALTER TABLE videos ADD COLUMN duration INTEGER")
    conn.commit()


def set_state(conn: sqlite3.Connection, key: str, value) -> None:
    conn.execute(
        "INSERT INTO state(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value),
    )


def get_state(conn: sqlite3.Connection, key: str, default=None):
    row = conn.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    if not row:
        return default
    raw = row["value"]
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return raw


def load_accounts(conn: sqlite3.Connection) -> list[dict]:
    if not ACCOUNTS_PATH.exists():
        raise SystemExit(f"账号名单不存在: {ACCOUNTS_PATH}")
    with ACCOUNTS_PATH.open(encoding="utf-8") as handle:
        rows = json.load(handle)
    now = int(time.time())
    valid_names = []
    for row in rows:
        username = normalize_username(row.get("username"))
        if not username:
            continue
        valid_names.append(username)
        conn.execute(
            "INSERT INTO accounts(username, owner, status, phone_id, record_id, updated_at) "
            "VALUES(?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(username) DO UPDATE SET owner=excluded.owner, "
            "status=excluded.status, phone_id=excluded.phone_id, "
            "record_id=excluded.record_id, updated_at=excluded.updated_at",
            (
                username,
                str(row.get("owner") or "未分配").strip(),
                str(row.get("status") or "").strip(),
                str(row.get("phone_id") or "").strip(),
                str(row.get("record_id") or "").strip(),
                now,
            ),
        )
    if valid_names:
        placeholders = ",".join("?" for _ in valid_names)
        conn.execute(
            f"DELETE FROM videos WHERE username NOT IN ({placeholders})", valid_names
        )
        conn.execute(
            "DELETE FROM video_snapshots WHERE video_id NOT IN (SELECT video_id FROM videos)"
        )
        conn.execute(
            f"DELETE FROM account_snapshots WHERE username NOT IN ({placeholders})",
            valid_names,
        )
        conn.execute(
            f"DELETE FROM accounts WHERE username NOT IN ({placeholders})", valid_names
        )
        conn.execute(
            "DELETE FROM daily_metrics WHERE owner NOT IN (SELECT DISTINCT owner FROM accounts)"
        )
    conn.commit()
    return [dict(row) for row in conn.execute("SELECT * FROM accounts ORDER BY owner, username")]


def normalize_username(value) -> str:
    text = str(value or "").strip()
    if "tiktok.com/@" in text:
        text = text.split("tiktok.com/@", 1)[1]
    text = text.split("?", 1)[0].split("/", 1)[0].strip().lstrip("@")
    return text


def proxy_url(config: dict) -> str:
    host = str(config.get("proxy_host") or "").strip()
    if not host:
        return ""
    return f"socks5h://{host}:{config.get('proxy_port', 10801)}"


def fetch_posts(config: dict, username: str, limit: int | None = None) -> list[dict]:
    ytdlp = config.get("ytdlp") or "yt-dlp"
    url = f"https://www.tiktok.com/@{quote(username)}"
    count = int(limit or config.get("playlist_end", 30))
    command = [
        ytdlp,
        "--no-warnings",
        "--flat-playlist",
        "--playlist-end",
        str(count),
        "-J",
        url,
    ]
    proxy = proxy_url(config)
    if proxy:
        command[2:2] = ["--proxy", proxy]
    retry_tokens = (
        "http error 500",
        "http error 502",
        "http error 503",
        "http error 504",
        "timed out",
        "connection reset",
        "temporary failure",
        "unable to download json metadata",
    )
    errors = []
    for attempt in range(3):
        proc = subprocess.run(command, capture_output=True, text=True, timeout=120)
        if proc.returncode == 0:
            payload = json.loads(proc.stdout)
            return list(payload.get("entries") or [])
        message = (proc.stderr or proc.stdout or "").strip().splitlines()
        detail = message[-1] if message else f"yt-dlp exit {proc.returncode}"
        errors.append(detail)
        if attempt < 2 and any(token in detail.lower() for token in retry_tokens):
            logging.warning("%s transient failure, retry %s: %s", username, attempt + 1, detail)
            time.sleep(2 + attempt * 3)
            continue
        break
    raise RuntimeError(errors[-1] if errors else "yt-dlp failed")


def fetch_profile(config: dict, username: str) -> dict:
    url = f"https://www.tiktok.com/@{quote(username)}"
    base = ["curl", "-sL"]
    proxy_host = str(config.get("proxy_host") or "").strip()
    if proxy_host:
        base += ["--socks5-hostname", f"{proxy_host}:{config.get('proxy_port', 10801)}"]
    base += [
        "-A",
        str(config.get("user_agent") or "Mozilla/5.0"),
        "-b",
        str(COOKIE_JAR),
        "-c",
        str(COOKIE_JAR),
        "--max-time",
        "25",
        "-w",
        "\n__HTTP__%{http_code}",
        url,
    ]
    last_error = "no profile payload"
    for attempt in range(2):
        proc = subprocess.run(base, capture_output=True, text=True, timeout=40)
        body, _, status = proc.stdout.rpartition("\n__HTTP__")
        if proc.returncode != 0:
            last_error = (proc.stderr or "").strip() or f"curl exit {proc.returncode}"
            continue
        match = PROFILE_RE.search(body)
        if not match:
            last_error = f"profile blocked (http {status.strip()}, {len(body)} bytes)"
            time.sleep(1.2)
            continue
        payload = json.loads(unescape(match.group(1)))
        detail = (payload.get("__DEFAULT_SCOPE__") or {}).get("webapp.user-detail") or {}
        info = detail.get("userInfo") or {}
        stats = info.get("stats") or {}
        stats2 = info.get("statsV2") or {}

        def read_count(name: str):
            value = stats2.get(name, stats.get(name))
            try:
                return int(value) if value is not None else None
            except (TypeError, ValueError):
                return None

        followers = read_count("followerCount")
        hearts = read_count("heartCount")
        video_count = read_count("videoCount")
        if profile_stats_suspicious(followers, hearts, video_count):
            last_error = (
                f"profile stats invalid (followers={followers}, hearts={hearts}, videos={video_count})"
            )
            time.sleep(1.2)
            continue
        return {"followers": followers, "hearts": hearts, "video_count": video_count}
    raise RuntimeError(last_error)


def store_account_data(
    conn: sqlite3.Connection,
    account: dict,
    posts: list[dict],
    profile: dict | None,
    captured_at: int,
    config: dict,
) -> int:
    username = account["username"]
    fetch_cutoff = captured_at - int(config.get("fetch_days", 15)) * 86400
    min_video_duration = int(config.get("min_video_duration", 60))
    active_cutoff = captured_at - int(config.get("active_days", 7)) * 86400
    slow_refresh = int(config.get("slow_refresh_hours", 20)) * 3600
    very_slow_refresh = int(config.get("very_slow_refresh_hours", 48)) * 3600
    capture_date = local_date(captured_at, config)
    growth_start = get_state(conn, "growth_start_date") or capture_date
    if not get_state(conn, "growth_start_date"):
        set_state(conn, "growth_start_date", capture_date)
    count = 0
    for item in posts:
        video_id = str(item.get("id") or "").strip()
        if not video_id:
            continue
        raw_duration = item.get("duration")
        try:
            duration = int(float(raw_duration)) if raw_duration is not None else None
        except (TypeError, ValueError):
            duration = None
        if duration is None:
            continue
        if duration < min_video_duration:
            conn.execute("DELETE FROM video_snapshots WHERE video_id=?", (video_id,))
            conn.execute("DELETE FROM videos WHERE video_id=?", (video_id,))
            continue
        timestamp = item.get("timestamp")
        try:
            create_time = int(timestamp)
        except (TypeError, ValueError):
            continue
        if create_time < fetch_cutoff:
            continue
        existing = conn.execute(
            "SELECT 1 FROM videos WHERE video_id=?", (video_id,)
        ).fetchone()
        title = str(item.get("title") or item.get("description") or "").strip()
        url = str(item.get("url") or item.get("webpage_url") or "").strip()
        if not url.startswith("http"):
            url = f"https://www.tiktok.com/@{quote(username)}/video/{video_id}"
        conn.execute(
            "INSERT INTO videos(video_id, username, create_time, title, url, duration, first_seen, last_seen) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(video_id) DO UPDATE SET title=excluded.title, url=excluded.url, "
            "duration=COALESCE(excluded.duration, videos.duration), "
            "last_seen=excluded.last_seen",
            (video_id, username, create_time, title, url, duration, captured_at, captured_at),
        )

        def as_int(key: str):
            value = item.get(key)
            try:
                return int(value) if value is not None else None
            except (TypeError, ValueError):
                return None

        new_stats = (
            as_int("view_count"),
            as_int("like_count"),
            as_int("comment_count"),
            as_int("repost_count"),
            as_int("save_count"),
        )
        previous = conn.execute(
            "SELECT captured_at, play, like_count, comment_count, share_count, save_count "
            "FROM video_snapshots WHERE video_id=? "
            "ORDER BY captured_at DESC, id DESC LIMIT 1",
            (video_id,),
        ).fetchone()
        should_write = previous is None or tuple(previous)[1:] != new_stats
        if (
            should_write
            and previous is not None
            and create_time < active_cutoff
        ):
            age_days = (captured_at - create_time) / 86400
            interval = very_slow_refresh if age_days > 15 else slow_refresh
            if captured_at - int(previous["captured_at"]) < interval:
                should_write = False
        if should_write:
            prev_stats = tuple(previous)[1:] if previous is not None else None
            if prev_stats is None:
                created = local_date(create_time, config)
                deltas = (
                    tuple(int(value or 0) for value in new_stats)
                    if created >= growth_start
                    else (0, 0, 0, 0, 0)
                )
            else:
                deltas = tuple(
                    max(0, int(value or 0) - int(old or 0))
                    for value, old in zip(new_stats, prev_stats)
                )
            if any(deltas):
                add_growth(
                    conn, username, capture_date,
                    play=deltas[0], like=deltas[1], comment=deltas[2],
                    share=deltas[3], save=deltas[4], captured_at=captured_at,
                )
            conn.execute(
                "INSERT INTO video_snapshots(video_id, captured_at, play, like_count, "
                "comment_count, share_count, save_count) VALUES(?, ?, ?, ?, ?, ?, ?)",
                (video_id, captured_at, *new_stats),
            )
        if existing is None:
            add_growth(
                conn, username, local_date(create_time, config),
                new_videos=1, captured_at=captured_at,
            )
        count += 1
    if profile and not profile_stats_suspicious(
        profile.get("followers"), profile.get("hearts"), profile.get("video_count")
    ):
        new_profile = (
            profile.get("followers"),
            profile.get("hearts"),
            profile.get("video_count"),
        )
        previous_profile = conn.execute(
            "SELECT followers, hearts, video_count FROM account_snapshots "
            "WHERE username=? ORDER BY captured_at DESC, id DESC LIMIT 1",
            (username,),
        ).fetchone()
        if previous_profile is None or tuple(previous_profile) != new_profile:
            if previous_profile is not None:
                follower_delta = int(new_profile[0] or 0) - int(previous_profile[0] or 0)
                heart_delta = int(new_profile[1] or 0) - int(previous_profile[1] or 0)
                if follower_delta or heart_delta:
                    add_growth(
                        conn, username, capture_date,
                        followers=follower_delta, hearts=heart_delta,
                        captured_at=captured_at,
                    )
            conn.execute(
                "INSERT INTO account_snapshots(username, captured_at, followers, hearts, video_count) "
                "VALUES(?, ?, ?, ?, ?)",
                (username, captured_at, *new_profile),
            )
    return count


def add_growth(
    conn: sqlite3.Connection,
    username: str,
    date: str,
    *,
    new_videos: int = 0,
    play: int = 0,
    like: int = 0,
    comment: int = 0,
    share: int = 0,
    save: int = 0,
    followers: int = 0,
    hearts: int = 0,
    captured_at: int = 0,
) -> None:
    conn.execute(
        """
        INSERT INTO account_daily(
            date, username, new_videos, play_growth, like_growth,
            comment_growth, share_growth, save_growth,
            followers_growth, hearts_growth, captured_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(date, username) DO UPDATE SET
            new_videos = account_daily.new_videos + excluded.new_videos,
            play_growth = account_daily.play_growth + excluded.play_growth,
            like_growth = account_daily.like_growth + excluded.like_growth,
            comment_growth = account_daily.comment_growth + excluded.comment_growth,
            share_growth = account_daily.share_growth + excluded.share_growth,
            save_growth = account_daily.save_growth + excluded.save_growth,
            followers_growth = account_daily.followers_growth + excluded.followers_growth,
            hearts_growth = account_daily.hearts_growth + excluded.hearts_growth,
            captured_at = excluded.captured_at
        """,
        (
            date, username, int(new_videos), int(play), int(like), int(comment),
            int(share), int(save), int(followers), int(hearts), int(captured_at),
        ),
    )


def rebuild_growth(conn: sqlite3.Connection, config: dict, force: bool = False) -> None:
    if not force and conn.execute("SELECT COUNT(*) FROM account_daily").fetchone()[0]:
        return
    conn.execute("DELETE FROM account_daily")
    min_row = conn.execute("SELECT MIN(captured_at) AS d FROM video_snapshots").fetchone()
    growth_start = local_date(int(min_row["d"]), config) if min_row and min_row["d"] else local_date(int(time.time()), config)
    set_state(conn, "growth_start_date", growth_start)
    videos = {
        row["video_id"]: row["username"]
        for row in conn.execute("SELECT video_id, username FROM videos")
    }
    video_dates = {
        row["video_id"]: local_date(int(row["create_time"]), config)
        for row in conn.execute("SELECT video_id, create_time FROM videos")
    }
    for row in conn.execute(
        "SELECT username, create_time, first_seen FROM videos"
    ):
        add_growth(
            conn,
            row["username"],
            local_date(int(row["create_time"]), config),
            new_videos=1,
            captured_at=int(row["first_seen"] or 0),
        )
    last_stats: dict[str, tuple] = {}
    for row in conn.execute(
        "SELECT video_id, captured_at, play, like_count, comment_count, "
        "share_count, save_count FROM video_snapshots ORDER BY video_id, captured_at, id"
    ):
        username = videos.get(row["video_id"])
        if not username:
            continue
        current = (
            row["play"], row["like_count"], row["comment_count"],
            row["share_count"], row["save_count"],
        )
        previous = last_stats.get(row["video_id"])
        if previous is None:
            deltas = (
                tuple(int(value or 0) for value in current)
                if video_dates.get(row["video_id"], "") >= growth_start
                else (0, 0, 0, 0, 0)
            )
        else:
            deltas = tuple(
                max(0, int(value or 0) - int(old or 0))
                for value, old in zip(current, previous)
            )
        if any(deltas):
            add_growth(
                conn, username, local_date(int(row["captured_at"]), config),
                play=deltas[0], like=deltas[1], comment=deltas[2],
                share=deltas[3], save=deltas[4],
                captured_at=int(row["captured_at"]),
            )
        last_stats[row["video_id"]] = current
    last_profile: dict[str, tuple] = {}
    for row in conn.execute(
        "SELECT username, captured_at, followers, hearts FROM account_snapshots "
        "ORDER BY username, captured_at, id"
    ):
        current = (row["followers"], row["hearts"])
        previous = last_profile.get(row["username"])
        if previous is not None:
            follower_delta = int(current[0] or 0) - int(previous[0] or 0)
            heart_delta = int(current[1] or 0) - int(previous[1] or 0)
            if follower_delta or heart_delta:
                add_growth(
                    conn, row["username"],
                    local_date(int(row["captured_at"]), config),
                    followers=follower_delta, hearts=heart_delta,
                    captured_at=int(row["captured_at"]),
                )
        last_profile[row["username"]] = current
    conn.commit()


def rebuild_daily(conn: sqlite3.Connection, config: dict) -> None:
    keep_days = int(config.get("keep_days", 30))
    metric_days = int(config.get("keep_daily_metrics_days", 60))
    since = int(time.time()) - keep_days * 86400
    rows = conn.execute(
        """
        SELECT v.video_id, v.username, v.create_time,
               s.play, s.like_count, s.comment_count, s.share_count, s.save_count
        FROM videos v
        JOIN video_snapshots s ON s.id = (
            SELECT id FROM video_snapshots
            WHERE video_id = v.video_id
            ORDER BY captured_at DESC, id DESC LIMIT 1
        )
        WHERE v.create_time >= ?
        """,
        (since,),
    ).fetchall()
    account_rows = conn.execute(
        """
        SELECT a.username, a.owner,
               s.followers, s.hearts
        FROM accounts a
        JOIN account_snapshots s ON s.id = (
            SELECT id FROM account_snapshots
            WHERE username = a.username
            ORDER BY captured_at DESC, id DESC LIMIT 1
        )
        """
    ).fetchall()
    followers = {
        row["username"]: (row["followers"] or 0, row["hearts"] or 0) for row in account_rows
    }
    owners = {row["username"]: row["owner"] for row in conn.execute("SELECT username, owner FROM accounts")}

    grouped: dict[tuple[str, str], dict] = {}
    for row in rows:
        date = local_date(int(row["create_time"]), config)
        owner = owners.get(row["username"], "未分配")
        item = grouped.setdefault(
            (date, owner),
            {
                "accounts": set(),
                "videos": 0,
                "play": 0,
                "like": 0,
                "comment": 0,
                "share": 0,
                "save": 0,
                "accounts_list": set(),
            },
        )
        item["accounts"].add(row["username"])
        item["videos"] += 1
        item["play"] += int(row["play"] or 0)
        item["like"] += int(row["like_count"] or 0)
        item["comment"] += int(row["comment_count"] or 0)
        item["share"] += int(row["share_count"] or 0)
        item["save"] += int(row["save_count"] or 0)

    now = int(time.time())
    conn.execute(
        "DELETE FROM daily_metrics WHERE date < ?",
        (local_date(now - metric_days * 86400, config),),
    )
    conn.execute(
        "DELETE FROM daily_metrics WHERE date >= ?",
        (local_date(since, config),),
    )
    for (date, owner), item in grouped.items():
        follower_total = sum(followers.get(name, (0, 0))[0] for name in item["accounts"])
        heart_total = sum(followers.get(name, (0, 0))[1] for name in item["accounts"])
        conn.execute(
            "INSERT INTO daily_metrics(date, owner, accounts_posted, videos_posted, play, "
            "like_count, comment_count, share_count, save_count, followers, hearts, captured_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(date, owner) DO UPDATE SET "
            "accounts_posted=excluded.accounts_posted, videos_posted=excluded.videos_posted, "
            "play=excluded.play, like_count=excluded.like_count, "
            "comment_count=excluded.comment_count, share_count=excluded.share_count, "
            "save_count=excluded.save_count, followers=excluded.followers, "
            "hearts=excluded.hearts, captured_at=excluded.captured_at",
            (
                date,
                owner,
                len(item["accounts"]),
                item["videos"],
                item["play"],
                item["like"],
                item["comment"],
                item["share"],
                item["save"],
                follower_total,
                heart_total,
                now,
            ),
        )
    conn.commit()


def cleanup(conn: sqlite3.Connection, config: dict) -> dict:
    now = int(time.time())
    snapshot_days = int(config.get("keep_snapshot_days", 30))
    video_days = int(config.get("keep_video_days", 30))
    snapshot_cutoff = now - snapshot_days * 86400
    video_cutoff = now - video_days * 86400
    unseen_cutoff = now - 7 * 86400
    deleted_snapshots = conn.execute(
        "DELETE FROM video_snapshots WHERE captured_at < ?", (snapshot_cutoff,)
    ).rowcount
    deleted_videos = conn.execute(
        "DELETE FROM videos WHERE create_time < ? AND last_seen < ?",
        (video_cutoff, unseen_cutoff),
    ).rowcount
    conn.execute(
        "DELETE FROM video_snapshots WHERE NOT EXISTS "
        "(SELECT 1 FROM videos v WHERE v.video_id = video_snapshots.video_id)"
    )
    deleted_accounts = conn.execute(
        "DELETE FROM account_snapshots WHERE captured_at < ?", (snapshot_cutoff,)
    ).rowcount
    growth_days = int(config.get("keep_growth_days", 60))
    deleted_growth = conn.execute(
        "DELETE FROM account_daily WHERE date < ?",
        (local_date(now - growth_days * 86400, config),),
    ).rowcount
    conn.commit()
    vacuumed = False
    vacuum_days = int(config.get("vacuum_interval_days", 7))
    last_vacuum = int(get_state(conn, "last_vacuum_at", 0) or 0)
    if now - last_vacuum >= vacuum_days * 86400:
        conn.execute("VACUUM")
        set_state(conn, "last_vacuum_at", now)
        conn.commit()
        vacuumed = True
    return {
        "snapshots": max(0, deleted_snapshots),
        "videos": max(0, deleted_videos),
        "account_snapshots": max(0, deleted_accounts),
        "growth": max(0, deleted_growth),
        "vacuumed": vacuumed,
    }


def acquire_lock() -> bool:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if LOCK_PATH.exists():
        try:
            pid = int(LOCK_PATH.read_text().strip())
            os.kill(pid, 0)
            return False
        except (ValueError, ProcessLookupError, PermissionError, OSError):
            LOCK_PATH.unlink(missing_ok=True)
    LOCK_PATH.write_text(str(os.getpid()))
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="ignore schedule and run now")
    parser.add_argument("--if-due", action="store_true", help="run only when next_run_at is reached")
    parser.add_argument("--limit", type=int, default=0, help="max accounts in this run")
    parser.add_argument("--only", nargs="*", default=[], help="only these usernames")
    parser.add_argument("--cleanup-only", action="store_true", help="run data cleanup and exit")
    parser.add_argument("--rebuild-growth", action="store_true", help="rebuild growth ledger")
    args = parser.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler(LOG_PATH, encoding="utf-8"), logging.StreamHandler()],
    )
    config = load_config()
    conn = connect()
    init_db(conn)

    now = int(time.time())
    next_run = get_state(conn, "next_run_at", 0)
    if args.if_due and not args.force:
        due = latest_slot_epoch(config, now)
        last_run = int(get_state(conn, "last_run_at", 0) or 0)
        if due and last_run >= due:
            logging.info("no new scheduled slot, last run after %s", datetime.fromtimestamp(due))
            return 0
        if not due and now < int(next_run or 0):
            logging.info("not due, next run at %s", datetime.fromtimestamp(next_run))
            return 0
    if not acquire_lock():
        logging.info("another collector is running")
        return 0

    if args.cleanup_only:
        info = cleanup(conn, config)
        logging.info("cleanup %s", info)
        conn.close()
        LOCK_PATH.unlink(missing_ok=True)
        return 0

    if args.rebuild_growth:
        rebuild_growth(conn, config, force=True)
        logging.info("growth ledger rebuilt")
        conn.close()
        LOCK_PATH.unlink(missing_ok=True)
        return 0

    rebuild_growth(conn, config)

    accounts = load_accounts(conn)
    skipped = {str(name).strip().lstrip("@") for name in config.get("skip_accounts", [])}
    if skipped:
        accounts = [account for account in accounts if account["username"] not in skipped]
    if args.only:
        wanted = {normalize_username(name) for name in args.only}
        accounts = [account for account in accounts if account["username"] in wanted]
    configured_limit = int(config.get("max_accounts_per_run") or 0)
    limit = args.limit or (configured_limit if configured_limit > 0 else len(accounts))
    if limit > 0:
        accounts = accounts[:limit]
    logging.info("collecting %s accounts", len(accounts))
    post_limit = int(config.get("playlist_end", 30))
    logging.info("video_limit=%s", post_limit)
    errors = []
    posts_total = 0
    ok = 0
    started = time.time()
    try:
        for index, account in enumerate(accounts, 1):
            username = account["username"]
            captured_at = int(time.time())
            try:
                posts = fetch_posts(config, username, post_limit)
                profile = None
                try:
                    profile = fetch_profile(config, username)
                except Exception as exc:  # profile failure must not drop video data
                    logging.warning("%s profile failed: %s", username, exc)
                posts_total += store_account_data(
                    conn, account, posts, profile, captured_at, config
                )
                conn.commit()
                ok += 1
                logging.info(
                    "[%s/%s] %s owner=%s posts=%s followers=%s",
                    index,
                    len(accounts),
                    username,
                    account["owner"],
                    len(posts),
                    (profile or {}).get("followers"),
                )
            except Exception as exc:
                conn.rollback()
                errors.append({"username": username, "error": str(exc)[:300]})
                logging.warning("[%s/%s] %s failed: %s", index, len(accounts), username, exc)
            time.sleep(float(config.get("request_gap_seconds", 0.4)))
        rebuild_daily(conn, config)
        cleanup_info = cleanup(conn, config)
        logging.info("cleanup %s", cleanup_info)
        try:
            import low_follower_notify
            notify_result = low_follower_notify.notify_low_followers(conn, config)
            if notify_result not in {"none", "disabled", "dedupe"}:
                logging.info("low follower notify: %s", notify_result)
        except Exception as exc:
            logging.warning("low follower notify failed: %s", exc)
        set_state(conn, "last_run_at", int(time.time()))
        set_state(conn, "last_success_at", int(time.time()))
        set_state(conn, "last_ok_count", ok)
        set_state(conn, "last_posts_count", posts_total)
        set_state(conn, "last_error_count", len(errors))
        set_state(conn, "last_errors", errors[-50:])
        set_state(conn, "next_run_at", next_schedule_epoch(config))
        conn.commit()
        logging.info(
            "done ok=%s errors=%s posts=%s elapsed=%.1fs",
            ok,
            len(errors),
            posts_total,
            time.time() - started,
        )
        return 0
    finally:
        conn.close()
        LOCK_PATH.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
