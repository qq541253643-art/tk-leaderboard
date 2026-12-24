#!/usr/bin/env python3
"""Local dashboard server for the TikTok account leaderboard."""

from __future__ import annotations

import json
import hashlib
import hmac
import html
import mimetypes
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

ROOT = Path(__file__).resolve().parent.parent
APP_DIR = ROOT / "app"
STATIC_DIR = APP_DIR / "static"
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "leaderboard.db"
FUNNEL_PATH = DATA_DIR / "funnel.json"
CONFIG_PATH = APP_DIR / "config.json"
AUTH_PATH = ROOT / "auth.json"
SESSION_SECRET_PATH = ROOT / ".session_secret"
COOKIE_NAME = "tk_session"
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{2,32}$")

_cache = {"at": 0.0, "key": None, "payload": None}
_cache_lock = threading.Lock()
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
REPORT_ROLES = {"admin", "leader", "viewer"}
ROUTER_ROLES = {"admin", "leader"}
ACCOUNT_DETAIL_ROLES = {"admin", "leader", "owner"}
LOW_FOLLOWER_THRESHOLD = 10000

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))
import router_control
import revenue


def load_config() -> dict:
    with CONFIG_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


def save_config(config: dict) -> None:
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(config, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    tmp.replace(CONFIG_PATH)


def load_auth():
    if not AUTH_PATH.exists():
        return None
    try:
        return json.loads(AUTH_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def session_secret() -> str:
    if SESSION_SECRET_PATH.exists():
        return SESSION_SECRET_PATH.read_text(encoding="utf-8").strip()
    secret = secrets.token_hex(32)
    SESSION_SECRET_PATH.write_text(secret + chr(10), encoding="utf-8")
    os.chmod(SESSION_SECRET_PATH, 0o600)
    return secret


def connect_rw() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), 200000
    ).hex()
    return salt, digest


def verify_user_password(row: sqlite3.Row, password: str) -> bool:
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        str(row["salt"]).encode("utf-8"),
        200000,
    ).hex()
    return hmac.compare_digest(digest, str(row["password_hash"]))


def ensure_users_schema() -> None:
    conn = connect_rw()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                username TEXT PRIMARY KEY,
                salt TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'owner',
                owner TEXT NOT NULL DEFAULT '',
                owners TEXT NOT NULL DEFAULT '[]',
                active INTEGER NOT NULL DEFAULT 1,
                must_change_password INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL DEFAULT 0,
                last_login INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(users)")
        }
        if "owners" not in columns:
            conn.execute(
                "ALTER TABLE users ADD COLUMN owners TEXT NOT NULL DEFAULT '[]'"
            )
        if "must_change_password" not in columns:
            conn.execute(
                "ALTER TABLE users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0"
            )
        count = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
        if count == 0:
            auth = load_auth() or {}
            username = str(auth.get("username") or "admin")
            salt = str(auth.get("salt") or "")
            password_hash = str(auth.get("password_hash") or "")
            if not salt or not password_hash:
                initial_password = secrets.token_urlsafe(12)
                salt, password_hash = hash_password(initial_password)
                password_file = ROOT / "initial_admin_password.txt"
                try:
                    password_file.write_text(
                        f"{username}\n{initial_password}\n", encoding="utf-8"
                    )
                    os.chmod(password_file, 0o600)
                except OSError:
                    pass
            conn.execute(
                "INSERT INTO users(username, salt, password_hash, role, owner, owners, active, created_at) "
                "VALUES(?, ?, ?, 'admin', '', '[]', 1, ?)",
                (username, salt, password_hash, int(time.time())),
            )
        conn.commit()
    finally:
        conn.close()


def ensure_logs_schema() -> None:
    conn = connect_rw()
    try:
        conn.executescript(
            """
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
        conn.commit()
    finally:
        conn.close()


def ensure_router_schema() -> None:
    conn = connect_rw()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS router_audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                changed_at INTEGER NOT NULL,
                actor TEXT NOT NULL DEFAULT '',
                actor_role TEXT NOT NULL DEFAULT '',
                phone_id TEXT NOT NULL DEFAULT '',
                target_ip TEXT NOT NULL DEFAULT '',
                previous_ip TEXT NOT NULL DEFAULT '',
                current_ip TEXT NOT NULL DEFAULT '',
                changed INTEGER NOT NULL DEFAULT 0,
                detail TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_router_audit_changed_at
                ON router_audit_logs(changed_at);
            """
        )
        conn.commit()
    finally:
        conn.close()


def ensure_revenue_schema() -> None:
    conn = connect_rw()
    try:
        revenue.ensure_schema(conn)
    finally:
        conn.close()


def record_router_audit(
    actor,
    role,
    phone_id,
    target_ip,
    previous_ip,
    current_ip,
    changed: bool,
    detail: str = "",
) -> None:
    try:
        conn = connect_rw()
        try:
            conn.execute(
                "INSERT INTO router_audit_logs(changed_at, actor, actor_role, phone_id, "
                "target_ip, previous_ip, current_ip, changed, detail) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(time.time()),
                    str(actor or ""),
                    str(role or ""),
                    str(phone_id or ""),
                    str(target_ip or ""),
                    str(previous_ip or ""),
                    str(current_ip or ""),
                    1 if changed else 0,
                    str(detail or "")[:500],
                ),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass


def get_user(username: str):
    conn = connect()
    try:
        return conn.execute(
            "SELECT * FROM users WHERE username=?", (username,)
        ).fetchone()
    finally:
        conn.close()


def list_users() -> list[dict]:
    conn = connect()
    try:
        users = []
        for row in conn.execute(
            "SELECT username, role, owner, owners, active, must_change_password, created_at, last_login "
            "FROM users ORDER BY role, username"
        ):
            item = dict(row)
            try:
                item["owners"] = json.loads(item.get("owners") or "[]")
            except (TypeError, json.JSONDecodeError):
                item["owners"] = []
            users.append(item)
        return users
    finally:
        conn.close()


def all_owners() -> list[str]:
    conn = connect()
    try:
        return [
            row["owner"]
            for row in conn.execute(
                "SELECT DISTINCT owner FROM accounts WHERE owner<>'' ORDER BY owner"
            )
        ]
    finally:
        conn.close()


def create_user(
    username: str,
    password: str,
    role: str,
    owner: str,
    owners: list[str] | None = None,
) -> None:
    username = username.strip()
    if not USERNAME_RE.match(username):
        raise ValueError("账号需为 2–32 位字母、数字、下划线、点或横线")
    if len(password) < 6:
        raise ValueError("密码至少 6 位")
    if role not in {"admin", "owner", "leader", "viewer"}:
        raise ValueError("角色不正确")
    valid_owners = set(all_owners())
    owners = [str(item) for item in (owners or []) if str(item) in valid_owners]
    if role == "owner" and owner not in valid_owners:
        raise ValueError("请选择有效的负责人")
    if role == "leader" and not owners:
        raise ValueError("组长账号至少选择一个负责人")
    if role != "owner":
        owner = ""
    if role == "viewer":
        owners = []
    salt, password_hash = hash_password(password)
    must_change_password = 0 if role == "admin" else 1
    conn = connect_rw()
    try:
        conn.execute(
            "INSERT INTO users(username, salt, password_hash, role, owner, owners, active, "
            "must_change_password, created_at) VALUES(?, ?, ?, ?, ?, ?, 1, ?, ?)",
            (
                username, salt, password_hash, role, owner,
                json.dumps(owners if role == "leader" else [], ensure_ascii=False),
                must_change_password,
                int(time.time()),
            ),
        )
        conn.commit()
    except sqlite3.IntegrityError as exc:
        raise ValueError("账号已存在") from exc
    finally:
        conn.close()


def update_user(actor: str, username: str, payload: dict) -> None:
    user = get_user(username)
    if not user:
        raise ValueError("账号不存在")
    updates = {}
    if "active" in payload:
        active = 1 if payload["active"] else 0
        if username == actor and not active:
            raise ValueError("不能停用当前登录账号")
        updates["active"] = active
    if "password" in payload:
        password = str(payload["password"])
        if len(password) < 6:
            raise ValueError("密码至少 6 位")
        updates["salt"], updates["password_hash"] = hash_password(password)
    if "role" in payload:
        role = str(payload["role"])
        if role not in {"admin", "owner", "leader", "viewer"}:
            raise ValueError("角色不正确")
        if user["role"] == "admin" and role != "admin":
            conn = connect()
            try:
                admins = conn.execute(
                    "SELECT COUNT(*) AS n FROM users WHERE role='admin' AND active=1"
                ).fetchone()["n"]
            finally:
                conn.close()
            if admins <= 1:
                raise ValueError("至少保留一个管理员")
        updates["role"] = role
    if "owner" in payload:
        owner = str(payload["owner"] or "")
        if owner and owner not in all_owners():
            raise ValueError("负责人不存在")
        updates["owner"] = owner
    if "owners" in payload:
        valid_owners = set(all_owners())
        owners = [
            str(item) for item in (payload.get("owners") or [])
            if str(item) in valid_owners
        ]
        updates["owners"] = json.dumps(owners, ensure_ascii=False)
    if not updates:
        return
    final_role = updates.get("role", user["role"])
    final_owner = updates.get("owner", user["owner"])
    if final_role == "owner" and not final_owner:
        raise ValueError("负责人账号必须绑定负责人")
    if final_role == "leader":
        raw_owners = updates.get("owners", user["owners"])
        try:
            parsed_owners = json.loads(raw_owners or "[]")
        except (TypeError, json.JSONDecodeError):
            parsed_owners = []
        if not parsed_owners:
            raise ValueError("组长账号至少选择一个负责人")
        updates["owner"] = ""
    if final_role == "admin":
        updates["owner"] = ""
        updates["owners"] = "[]"
        updates["must_change_password"] = 0
    if final_role == "owner":
        updates["owners"] = "[]"
    if final_role == "viewer":
        updates["owner"] = ""
        updates["owners"] = "[]"
    columns = ", ".join(f"{key}=?" for key in updates)
    conn = connect_rw()
    try:
        conn.execute(
            f"UPDATE users SET {columns} WHERE username=?",
            [*updates.values(), username],
        )
        conn.commit()
    finally:
        conn.close()


def delete_user(actor: str, username: str) -> None:
    user = get_user(username)
    if not user:
        raise ValueError("账号不存在")
    if username == actor:
        raise ValueError("不能删除当前登录账号")
    if user["role"] == "admin":
        conn = connect()
        try:
            admins = conn.execute(
                "SELECT COUNT(*) AS n FROM users WHERE role='admin' AND active=1"
            ).fetchone()["n"]
        finally:
            conn.close()
        if admins <= 1:
            raise ValueError("至少保留一个管理员")
    conn = connect_rw()
    try:
        conn.execute("DELETE FROM users WHERE username=?", (username,))
        conn.commit()
    finally:
        conn.close()


def change_user_password(username: str, password: str) -> None:
    if len(password) < 6:
        raise ValueError("密码至少 6 位")
    salt, password_hash = hash_password(password)
    conn = connect_rw()
    try:
        conn.execute(
            "UPDATE users SET salt=?, password_hash=?, must_change_password=0 "
            "WHERE username=?",
            (salt, password_hash, username),
        )
        conn.commit()
    finally:
        conn.close()


def make_session(user) -> tuple[str, int]:
    days = 30
    expires = int(time.time()) + days * 86400
    username = str(user["username"])
    signature = hmac.new(
        session_secret().encode("utf-8"),
        f"{username}:{expires}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{username}:{expires}:{signature}", days


def parse_session(token: str):
    if not token:
        return None
    parts = token.split(":")
    if len(parts) != 3:
        return None
    username, expires_text, signature = parts
    try:
        expires = int(expires_text)
    except ValueError:
        return None
    expected = hmac.new(
        session_secret().encode("utf-8"),
        f"{username}:{expires}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if expires <= time.time() or not hmac.compare_digest(signature, expected):
        return None
    return username


def allowed_owner_names(user):
    if not user:
        return set()
    role = user.get("role")
    if role == "admin":
        return None
    if role == "owner":
        return {str(user.get("owner") or "")} - {""}
    if role == "leader":
        return set(user.get("owners_list") or [])
    if role == "viewer":
        return set()
    return set()


def can_view_owner(user, owner: str) -> bool:
    allowed = allowed_owner_names(user)
    return allowed is None or owner in allowed


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def tz(config: dict) -> timezone:
    return timezone(timedelta(hours=float(config.get("timezone_offset_hours", 8))))


def today_str(config: dict) -> str:
    return datetime.now(tz(config)).strftime("%Y-%m-%d")


def range_start_epoch(config: dict, days: int) -> int:
    days = max(1, min(60, int(days)))
    now = datetime.now(tz(config))
    start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days - 1)
    return int(start.timestamp())


def period_label(days: int) -> str:
    return "今日" if int(days) == 1 else f"近 {int(days)} 天"


def resolve_range(config: dict, days: int) -> dict:
    raw = int(days)
    zone = tz(config)
    today = datetime.now(zone).date()
    if raw <= 0:
        end = today - timedelta(days=1)
        start = end
        selected = -1
        display_days = 1
        label = "昨日"
    else:
        display_days = max(1, min(60, raw))
        end = today
        start = today - timedelta(days=display_days - 1)
        selected = display_days
        label = "今日" if display_days == 1 else f"近 {display_days} 天"
    start_dt = datetime.combine(start, datetime.min.time(), tzinfo=zone)
    end_dt = datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=zone)
    return {
        "start_date": start.strftime("%Y-%m-%d"),
        "end_date": end.strftime("%Y-%m-%d"),
        "start_epoch": int(start_dt.timestamp()),
        "end_epoch": int(end_dt.timestamp()),
        "selected_days": selected,
        "range_days": display_days,
        "label": label,
        "today": today.strftime("%Y-%m-%d"),
    }


def resolve_growth_range(config: dict, days: int) -> dict:
    raw = int(days)
    zone = tz(config)
    today = datetime.now(zone).date()
    if raw <= 0:
        current_start = current_end = today - timedelta(days=1)
        previous_start = previous_end = current_start - timedelta(days=1)
        selected = -1
        display_days = 1
        label = "昨日"
    else:
        display_days = max(1, min(60, raw))
        current_end = today
        current_start = today - timedelta(days=display_days - 1)
        previous_end = current_start - timedelta(days=1)
        previous_start = previous_end - timedelta(days=display_days - 1)
        selected = display_days
        label = "今日" if display_days == 1 else f"近 {display_days} 天"
    return {
        "current_start": current_start,
        "current_end": current_end,
        "previous_start": previous_start,
        "previous_end": previous_end,
        "selected_days": selected,
        "range_days": display_days,
        "label": label,
    }


def get_state(conn: sqlite3.Connection, key: str, default=None):
    row = conn.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except (TypeError, json.JSONDecodeError):
        return row["value"]


def as_int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def low_followers(user=None) -> dict:
    config = load_config()
    threshold = int(config.get("low_follower_threshold", LOW_FOLLOWER_THRESHOLD))
    conn = connect()
    try:
        rows = conn.execute(
            """
            SELECT a.username, a.owner, a.phone_id, s.followers
            FROM accounts a
            JOIN account_snapshots s ON s.id = (
                SELECT id FROM account_snapshots
                WHERE username = a.username
                ORDER BY captured_at DESC, id DESC LIMIT 1
            )
            WHERE a.status = '【新】过中号'
              AND s.followers IS NOT NULL
            """
        ).fetchall()
    finally:
        conn.close()
    allowed = allowed_owner_names(user)
    items = []
    for row in rows:
        owner = str(row["owner"] or "")
        if allowed is not None and owner not in allowed:
            continue
        followers = as_int(row["followers"])
        if followers >= threshold:
            continue
        items.append(
            {
                "phone_id": str(row["phone_id"] or ""),
                "username": str(row["username"] or ""),
                "followers": followers,
                "owner": owner,
            }
        )
    items.sort(key=lambda item: (item["followers"], item["owner"], item["username"]))
    return {
        "ok": True,
        "threshold": threshold,
        "count": len(items),
        "items": items,
    }


def funnel_report() -> dict:
    if not FUNNEL_PATH.exists():
        return {"ok": False, "error": "漏斗报告尚未同步，请等待下一次 WPS 同步。"}
    try:
        report = json.loads(FUNNEL_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": f"漏斗报告读取失败：{exc}"}
    if not isinstance(report, dict):
        return {"ok": False, "error": "漏斗报告格式错误"}
    payload = {"ok": True}
    payload.update(report)
    return payload


def overview(days: int, user=None) -> dict:
    config = load_config()
    if not DB_PATH.exists():
        return {
            "ok": False,
            "error": "数据库还没有生成，请先运行一次采集。",
            "config": config,
        }
    conn = connect()
    try:
        rng = resolve_range(config, days)
        today = rng["today"]
        start = rng["start_date"]
        end = rng["end_date"]
        start_epoch = rng["start_epoch"]
        end_epoch = rng["end_epoch"]

        daily_rows = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM daily_metrics WHERE date >= ? AND date <= ? ORDER BY date",
                (start, end),
            )
        ]
        latest_date = end
        kpi_rows = daily_rows

        range_stats = conn.execute(
            """
            SELECT COUNT(DISTINCT v.username) AS accounts,
                   COUNT(DISTINCT a.owner) AS owners
            FROM videos v
            JOIN accounts a ON a.username = v.username
            WHERE v.create_time >= ? AND v.create_time < ?
            """,
            (start_epoch, end_epoch),
        ).fetchone()
        range_profiles = conn.execute(
            """
            SELECT COALESCE(SUM(s.followers), 0) AS followers,
                   COALESCE(SUM(s.hearts), 0) AS hearts
            FROM accounts a
            JOIN account_snapshots s ON s.id = (
                SELECT id FROM account_snapshots
                WHERE username = a.username
                ORDER BY captured_at DESC, id DESC LIMIT 1
            )
            WHERE a.username IN (
                SELECT DISTINCT username FROM videos
                WHERE create_time >= ? AND create_time < ?
            )
            """,
            (start_epoch, end_epoch),
        ).fetchone()

        def total(rows, key):
            return sum(as_int(row[key]) for row in rows)

        kpis = {
            "date": end,
            "start": start,
            "period_label": rng["label"],
            "accounts_posted": as_int(range_stats["accounts"]),
            "owners_posted": as_int(range_stats["owners"]),
            "videos_posted": total(kpi_rows, "videos_posted"),
            "play": total(kpi_rows, "play"),
            "like": total(kpi_rows, "like_count"),
            "comment": total(kpi_rows, "comment_count"),
            "share": total(kpi_rows, "share_count"),
            "save": total(kpi_rows, "save_count"),
            "followers": as_int(range_profiles["followers"]),
            "hearts": as_int(range_profiles["hearts"]),
        }

        owner_range: dict[str, dict] = {}
        for row in daily_rows:
            owner = row["owner"]
            item = owner_range.setdefault(
                owner,
                {
                    "owner": owner,
                    "accounts": 0,
                    "accounts_posted": 0,
                    "videos": 0,
                    "play": 0,
                    "like": 0,
                    "comment": 0,
                    "share": 0,
                    "save": 0,
                    "followers": 0,
                    "hearts": 0,
                },
            )
            item["videos"] += as_int(row["videos_posted"])
            item["play"] += as_int(row["play"])
            item["like"] += as_int(row["like_count"])
            item["comment"] += as_int(row["comment_count"])
            item["share"] += as_int(row["share_count"])
            item["save"] += as_int(row["save_count"])
            if row["date"] == latest_date:
                item["accounts_posted"] = as_int(row["accounts_posted"])
                item["followers"] = as_int(row["followers"])
                item["hearts"] = as_int(row["hearts"])

        owner_totals = {
            row["owner"]: row
            for row in conn.execute(
                """
                SELECT a.owner,
                       COUNT(*) AS accounts,
                       COALESCE(SUM(s.followers), 0) AS followers,
                       COALESCE(SUM(s.hearts), 0) AS hearts
                FROM accounts a
                LEFT JOIN account_snapshots s ON s.id = (
                    SELECT id FROM account_snapshots
                    WHERE username = a.username
                    ORDER BY captured_at DESC, id DESC LIMIT 1
                )
                GROUP BY a.owner
                """
            )
        }
        for owner, total_row in owner_totals.items():
            item = owner_range.setdefault(
                owner,
                {
                    "owner": owner,
                    "accounts": 0,
                    "accounts_posted": 0,
                    "videos": 0,
                    "play": 0,
                    "like": 0,
                    "comment": 0,
                    "share": 0,
                    "save": 0,
                    "followers": 0,
                    "hearts": 0,
                },
            )
            item["accounts"] = as_int(total_row["accounts"])
            item["followers"] = as_int(total_row["followers"])
            item["hearts"] = as_int(total_row["hearts"])

        for row in conn.execute(
            """
            SELECT a.owner, COUNT(DISTINCT v.username) AS posted
            FROM videos v
            JOIN accounts a ON a.username = v.username
            WHERE v.create_time >= ? AND v.create_time < ?
            GROUP BY a.owner
            """,
            (start_epoch, end_epoch),
        ):
            item = owner_range.get(row["owner"])
            if item is not None:
                item["accounts_posted"] = as_int(row["posted"])

        day_series: dict[str, dict] = {}
        for row in daily_rows:
            item = day_series.setdefault(
                row["date"],
                {"date": row["date"], "videos": 0, "play": 0, "like": 0, "save": 0, "share": 0},
            )
            item["videos"] += as_int(row["videos_posted"])
            item["play"] += as_int(row["play"])
            item["like"] += as_int(row["like_count"])
            item["save"] += as_int(row["save_count"])
            item["share"] += as_int(row["share_count"])
        days_list = [day_series[key] for key in sorted(day_series)]

        account_rows = conn.execute(
            """
            SELECT a.username, a.owner, a.status, a.phone_id,
                   COUNT(v.video_id) AS videos,
                   MAX(v.create_time) AS last_post,
                   COALESCE(SUM(s.play), 0) AS play,
                   COALESCE(SUM(s.like_count), 0) AS like,
                   COALESCE(SUM(s.comment_count), 0) AS comment,
                   COALESCE(SUM(s.share_count), 0) AS share,
                   COALESCE(SUM(s.save_count), 0) AS save
            FROM accounts a
            LEFT JOIN videos v ON v.username = a.username
                AND v.create_time >= ? AND v.create_time < ?
            LEFT JOIN video_snapshots s ON s.id = (
                SELECT id FROM video_snapshots
                WHERE video_id = v.video_id
                ORDER BY captured_at DESC, id DESC LIMIT 1
            )
            GROUP BY a.username
            ORDER BY play DESC, videos DESC
            """,
            (start_epoch, end_epoch),
        ).fetchall()
        account_stats = {row["username"]: dict(row) for row in account_rows}
        account_latest = {
            row["username"]: dict(row)
            for row in conn.execute(
                """
                SELECT a.username, s.followers, s.hearts, s.video_count, s.captured_at
                FROM accounts a
                LEFT JOIN account_snapshots s ON s.id = (
                    SELECT id FROM account_snapshots
                    WHERE username = a.username
                    ORDER BY captured_at DESC, id DESC LIMIT 1
                )
                """
            )
        }
        accounts = []
        allowed_owners = allowed_owner_names(user)
        for row in conn.execute("SELECT * FROM accounts ORDER BY owner, username"):
            if allowed_owners is not None and row["owner"] not in allowed_owners:
                continue
            name = row["username"]
            stats = account_stats.get(name, {})
            latest = account_latest.get(name, {})
            accounts.append(
                {
                    "username": name,
                    "owner": row["owner"],
                    "status": row["status"],
                    "phone_id": row["phone_id"],
                    "videos": as_int(stats.get("videos")),
                    "last_post": as_int(stats.get("last_post")),
                    "play": as_int(stats.get("play")),
                    "like": as_int(stats.get("like")),
                    "comment": as_int(stats.get("comment")),
                    "share": as_int(stats.get("share")),
                    "save": as_int(stats.get("save")),
                    "followers": as_int(latest.get("followers")),
                    "hearts": as_int(latest.get("hearts")),
                    "video_count": as_int(latest.get("video_count")),
                    "profile_at": as_int(latest.get("captured_at")),
                }
            )

        state = {
            key: get_state(conn, key)
            for key in (
                "last_run_at",
                "last_success_at",
                "last_ok_count",
                "last_error_count",
                "last_posts_count",
                "next_run_at",
                "last_errors",
            )
        }
        roster_total = conn.execute(
            "SELECT COUNT(*) AS n FROM accounts WHERE status='【新】过中号'"
        ).fetchone()
        rocket_total = conn.execute(
            "SELECT COUNT(*) AS n FROM accounts WHERE status='已经过中（小火箭号）'"
        ).fetchone()
        monitored_total = conn.execute("SELECT COUNT(*) AS n FROM accounts").fetchone()
        owner_total = conn.execute("SELECT COUNT(DISTINCT owner) AS n FROM accounts").fetchone()
        collecting = False
        lock_path = DATA_DIR / "collector.lock"
        if lock_path.exists():
            try:
                os.kill(int(lock_path.read_text().strip()), 0)
                collecting = True
            except (ValueError, ProcessLookupError, PermissionError, OSError):
                collecting = False
        return {
            "ok": True,
            "collecting": collecting,
            "user": (
                {
                    "username": user.get("username"),
                    "role": user.get("role"),
                    "owner": user.get("owner"),
                    "owners": user.get("owners_list") or [],
                }
                if user
                else None
            ),
            "roster_total": as_int(roster_total["n"]),
            "rocket_total": as_int(rocket_total["n"]),
            "monitored_total": as_int(monitored_total["n"]),
            "owner_total": as_int(owner_total["n"]),
            "range_days": rng["range_days"],
            "selected_days": rng["selected_days"],
            "start": start,
            "today": today,
            "kpis": kpis,
            "owners": sorted(
                owner_range.values(),
                key=lambda item: (item["play"], item["accounts"]),
                reverse=True,
            ),
            "days": days_list,
            "accounts": accounts,
            "state": state,
            "config": {
                "interval_hours": config.get("interval_hours", 12),
                "schedule_times": config.get("schedule_times", []),
                "max_accounts_per_run": config.get("max_accounts_per_run", 0),
                "proxy": f"{config.get('proxy_host')}:{config.get('proxy_port')}",
                "router_control_enabled": router_control.is_enabled(config),
            },
            "generated_at": int(time.time()),
        }
    finally:
        conn.close()


def day_detail(date: str, user=None) -> dict:
    config = load_config()
    conn = connect()
    try:
        offset = int(config.get("timezone_offset_hours", 8))
        modifier = f"{offset:+d} hours"
        rows = conn.execute(
            """
            SELECT a.owner, v.username, a.phone_id, COUNT(*) AS videos,
                   COALESCE(SUM(s.play), 0) AS play,
                   COALESCE(SUM(s.like_count), 0) AS like_count,
                   COALESCE(SUM(s.comment_count), 0) AS comment_count,
                   COALESCE(SUM(s.share_count), 0) AS share_count,
                   COALESCE(SUM(s.save_count), 0) AS save_count
            FROM videos v
            JOIN accounts a ON a.username = v.username
            JOIN video_snapshots s ON s.id = (
                SELECT id FROM video_snapshots
                WHERE video_id = v.video_id
                ORDER BY captured_at DESC, id DESC LIMIT 1
            )
            WHERE date(v.create_time, 'unixepoch', ?) = ?
            GROUP BY v.username
            ORDER BY play DESC
            """,
            (modifier, date),
        ).fetchall()
        latest = {
            row["username"]: row
            for row in conn.execute(
                """
                SELECT a.username, s.followers, s.hearts
                FROM accounts a
                LEFT JOIN account_snapshots s ON s.id = (
                    SELECT id FROM account_snapshots
                    WHERE username = a.username
                    ORDER BY captured_at DESC, id DESC LIMIT 1
                )
                """
            )
        }
        result = []
        allowed_owners = allowed_owner_names(user)
        for row in rows:
            if allowed_owners is not None and row["owner"] not in allowed_owners:
                continue
            item = dict(row)
            profile = latest.get(item["username"])
            item["followers"] = as_int(profile["followers"] if profile else 0)
            item["hearts"] = as_int(profile["hearts"] if profile else 0)
            result.append(item)
        return {
            "ok": True,
            "date": date,
            "rows": result,
            "totals": {
                "accounts": len(result),
                "videos": sum(as_int(row["videos"]) for row in result),
                "play": sum(as_int(row["play"]) for row in result),
                "like": sum(as_int(row["like_count"]) for row in result),
                "comment": sum(as_int(row["comment_count"]) for row in result),
                "share": sum(as_int(row["share_count"]) for row in result),
                "save": sum(as_int(row["save_count"]) for row in result),
                "followers": sum(as_int(row["followers"]) for row in result),
                "hearts": sum(as_int(row["hearts"]) for row in result),
            },
        }
    finally:
        conn.close()


def owner_detail(owner: str, days: int = 30, user=None) -> dict:
    conn = connect()
    try:
        config = load_config()
        rng = resolve_range(config, days)
        days = rng["selected_days"]
        since = rng["start_epoch"]
        until = rng["end_epoch"]
        accounts = [dict(row) for row in conn.execute(
            "SELECT * FROM accounts WHERE owner=? ORDER BY username", (owner,)
        )]
        if not accounts:
            return {"ok": False, "error": "没有找到这个负责人"}
        names = [row["username"] for row in accounts]
        placeholders = ",".join("?" for _ in names)
        profiles = {
            row["username"]: dict(row)
            for row in conn.execute(
                f"""
                SELECT a.username, s.followers, s.hearts, s.video_count, s.captured_at
                FROM accounts a
                LEFT JOIN account_snapshots s ON s.id = (
                    SELECT id FROM account_snapshots
                    WHERE username = a.username
                    ORDER BY captured_at DESC, id DESC LIMIT 1
                )
                WHERE a.username IN ({placeholders})
                """,
                names,
            )
        }
        stats = {
            row["username"]: dict(row)
            for row in conn.execute(
                f"""
                SELECT v.username, COUNT(*) AS videos, MAX(v.create_time) AS last_post,
                       COALESCE(SUM(s.play), 0) AS play,
                       COALESCE(SUM(s.like_count), 0) AS like_count,
                       COALESCE(SUM(s.comment_count), 0) AS comment_count,
                       COALESCE(SUM(s.share_count), 0) AS share_count,
                       COALESCE(SUM(s.save_count), 0) AS save_count
                FROM videos v
                JOIN video_snapshots s ON s.id = (
                    SELECT id FROM video_snapshots
                    WHERE video_id = v.video_id
                    ORDER BY captured_at DESC, id DESC LIMIT 1
                )
                WHERE v.create_time >= ? AND v.create_time < ?
                  AND v.username IN ({placeholders})
                GROUP BY v.username
                """,
                [since, until, *names],
            )
        }
        rows = []
        for account in accounts:
            name = account["username"]
            profile = profiles.get(name) or {}
            stat = stats.get(name) or {}
            rows.append(
                {
                    "username": name,
                    "phone_id": account.get("phone_id") or "",
                    "status": account.get("status") or "",
                    "followers": as_int(profile.get("followers")),
                    "hearts": as_int(profile.get("hearts")),
                    "video_count": as_int(profile.get("video_count")),
                    "videos": as_int(stat.get("videos")),
                    "play": as_int(stat.get("play")),
                    "like": as_int(stat.get("like_count")),
                    "comment": as_int(stat.get("comment_count")),
                    "save": as_int(stat.get("save_count")),
                    "share": as_int(stat.get("share_count")),
                    "last_post": as_int(stat.get("last_post")),
                }
            )
        restricted = bool(user and not can_view_owner(user, owner))
        return {
            "ok": True,
            "owner": owner,
            "days": days,
            "start": rng["start_date"],
            "period_label": rng["label"],
            "restricted": restricted,
            "accounts": [] if restricted else rows,
            "totals": {
                "accounts": len(rows),
                "followers": sum(row["followers"] for row in rows),
                "hearts": sum(row["hearts"] for row in rows),
                "videos": sum(row["videos"] for row in rows),
                "play": sum(row["play"] for row in rows),
                "like": sum(row["like"] for row in rows),
                "comment": sum(row["comment"] for row in rows),
                "save": sum(row["save"] for row in rows),
                "share": sum(row["share"] for row in rows),
            },
        }
    finally:
        conn.close()


def owner_growth(owner: str, days: int = 30, user=None) -> dict:
    config = load_config()
    conn = connect()
    try:
        rng = resolve_growth_range(config, days)
        days = rng["selected_days"]
        current_start = rng["current_start"]
        current_end = rng["current_end"]
        previous_start = rng["previous_start"]
        previous_end = rng["previous_end"]

        def day_str(value):
            return value.strftime("%Y-%m-%d")

        def sums(start, end):
            rows = conn.execute(
                """
                SELECT username, SUM(new_videos) AS new_videos,
                       SUM(play_growth) AS play, SUM(like_growth) AS like_count,
                       SUM(comment_growth) AS comment_count,
                       SUM(share_growth) AS share_count,
                       SUM(save_growth) AS save_count,
                       SUM(followers_growth) AS followers,
                       SUM(hearts_growth) AS hearts
                FROM account_daily
                WHERE date >= ? AND date <= ?
                GROUP BY username
                """,
                (day_str(start), day_str(end)),
            )
            return {row["username"]: dict(row) for row in rows}

        current = sums(current_start, current_end)
        previous = sums(previous_start, previous_end)
        growth_start = get_state(conn, "growth_start_date")
        previous_available = bool(growth_start and str(growth_start) <= day_str(previous_start))

        accounts = [dict(row) for row in conn.execute(
            "SELECT * FROM accounts WHERE owner=? ORDER BY username", (owner,)
        )]
        if not accounts:
            return {"ok": False, "error": "没有找到这个负责人"}
        latest = {
            row["username"]: dict(row)
            for row in conn.execute(
                """
                SELECT a.username, s.followers, s.hearts
                FROM accounts a
                LEFT JOIN account_snapshots s ON s.id = (
                    SELECT id FROM account_snapshots
                    WHERE username = a.username
                    ORDER BY captured_at DESC, id DESC LIMIT 1
                )
                WHERE a.owner=?
                """,
                (owner,),
            )
        }

        def current_stats(username):
            row = current.get(username) or {}
            return {
                "new_videos": as_int(row.get("new_videos")),
                "play": as_int(row.get("play")),
                "like": as_int(row.get("like_count")),
                "comment": as_int(row.get("comment_count")),
                "share": as_int(row.get("share_count")),
                "save": as_int(row.get("save_count")),
                "followers": as_int(row.get("followers")),
                "hearts": as_int(row.get("hearts")),
            }

        def previous_stats(username):
            row = previous.get(username) or {}
            return {
                "new_videos": as_int(row.get("new_videos")),
                "play": as_int(row.get("play")),
                "like": as_int(row.get("like_count")),
                "comment": as_int(row.get("comment_count")),
                "share": as_int(row.get("share_count")),
                "save": as_int(row.get("save_count")),
                "followers": as_int(row.get("followers")),
                "hearts": as_int(row.get("hearts")),
            }

        def changes(cur, prev):
            change = {key: cur[key] - prev[key] for key in cur}
            rate = {
                key: (change[key] / abs(prev[key]) if prev[key] else None)
                for key in cur
            }
            return change, rate

        rows = []
        for account in accounts:
            name = account["username"]
            cur = current_stats(name)
            prev = previous_stats(name)
            change, rate = changes(cur, prev)
            rows.append({
                "username": name,
                "phone_id": account.get("phone_id") or "",
                "status": account.get("status") or "",
                "followers": as_int((latest.get(name) or {}).get("followers")),
                "hearts": as_int((latest.get(name) or {}).get("hearts")),
                "current": cur,
                "previous": prev,
                "change": change,
                "rate": rate,
            })
        total_current = {key: sum(row["current"][key] for row in rows) for key in rows[0]["current"]}
        total_previous = {key: sum(row["previous"][key] for row in rows) for key in rows[0]["previous"]}
        total_change, total_rate = changes(total_current, total_previous)
        restricted = bool(user and not can_view_owner(user, owner))
        return {
            "ok": True,
            "owner": owner,
            "days": days,
            "range_days": rng["range_days"],
            "selected_days": rng["selected_days"],
            "period_label": rng["label"],
            "current_start": day_str(current_start),
            "current_end": day_str(current_end),
            "previous_start": day_str(previous_start),
            "previous_end": day_str(previous_end),
            "previous_available": previous_available,
            "restricted": restricted,
            "rows": [] if restricted else rows,
            "totals": {
                "current": total_current,
                "previous": total_previous,
                "change": total_change,
                "rate": total_rate,
            },
        }
    finally:
        conn.close()


def account_detail(username: str, days: int = 30, user=None) -> dict:
    conn = connect()
    try:
        config = load_config()
        rng = resolve_range(config, days)
        days = rng["selected_days"]
        since = rng["start_epoch"]
        until = rng["end_epoch"]
        account = conn.execute(
            "SELECT * FROM accounts WHERE username=?", (username,)
        ).fetchone()
        if not account:
            return {"ok": False, "error": "没有找到这个账号"}
        if user and not can_view_owner(user, str(account["owner"])):
            return {"ok": False, "error": "无权查看该账号明细", "forbidden": True}
        profile = conn.execute(
            """
            SELECT followers, hearts, video_count, captured_at
            FROM account_snapshots WHERE username=?
            ORDER BY captured_at DESC, id DESC LIMIT 1
            """,
            (username,),
        ).fetchone()
        video_rows = conn.execute(
            """
            SELECT v.video_id, v.create_time, v.title, v.url, v.duration,
                   s.play, s.like_count, s.comment_count, s.share_count, s.save_count,
                   s.captured_at
            FROM videos v
            JOIN video_snapshots s ON s.id = (
                SELECT id FROM video_snapshots
                WHERE video_id = v.video_id
                ORDER BY captured_at DESC, id DESC LIMIT 1
            )
            WHERE v.username=? AND v.create_time >= ? AND v.create_time < ?
            ORDER BY v.create_time DESC
            LIMIT 200
            """,
            (username, since, until),
        ).fetchall()
        ids = [row["video_id"] for row in video_rows]
        histories: dict[str, list] = {}
        if ids:
            placeholders = ",".join("?" for _ in ids)
            for row in conn.execute(
                f"""
                SELECT video_id, captured_at, play FROM video_snapshots
                WHERE video_id IN ({placeholders})
                ORDER BY captured_at
                """,
                ids,
            ):
                histories.setdefault(row["video_id"], []).append(
                    [as_int(row["captured_at"]), as_int(row["play"])]
                )
        cutoff = int(time.time()) - 86400
        videos = []
        for row in video_rows:
            item = dict(row)
            history = histories.get(item["video_id"], [])
            latest = as_int(item["play"])
            previous = None
            for ts, play in history:
                if ts <= cutoff:
                    previous = play
                else:
                    break
            item["delta_play"] = max(0, latest - previous) if previous is not None else None
            item["history"] = history[-60:]
            videos.append(item)
        recent = videos
        delta_available = sum(1 for row in recent if row["delta_play"] is not None)
        return {
            "ok": True,
            "days": days,
            "start": rng["start_date"],
            "period_label": rng["label"],
            "account": {
                "username": account["username"],
                "owner": account["owner"],
                "phone_id": account["phone_id"],
                "status": account["status"],
                "followers": as_int(profile["followers"] if profile else 0),
                "hearts": as_int(profile["hearts"] if profile else 0),
                "video_count": as_int(profile["video_count"] if profile else 0),
                "captured_at": as_int(profile["captured_at"] if profile else 0),
            },
            "totals": {
                "videos": len(recent),
                "play": sum(as_int(row["play"]) for row in recent),
                "like": sum(as_int(row["like_count"]) for row in recent),
                "comment": sum(as_int(row["comment_count"]) for row in recent),
                "share": sum(as_int(row["share_count"]) for row in recent),
                "save": sum(as_int(row["save_count"]) for row in recent),
                "delta_play": sum(as_int(row["delta_play"]) for row in recent),
                "delta_available": delta_available,
            },
            "videos": videos,
        }
    finally:
        conn.close()


class Handler(BaseHTTPRequestHandler):
    server_version = "TKLeaderboard/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _cookie_token(self) -> str:
        raw = self.headers.get("Cookie", "")
        for part in raw.split(";"):
            if "=" not in part:
                continue
            name, value = part.strip().split("=", 1)
            if name == COOKIE_NAME:
                return value
        return ""

    def _current_user(self):
        token = self._cookie_token() or self.headers.get("X-Session", "")
        username = parse_session(token)
        if not username:
            return None
        user = get_user(username)
        if not user or not user["active"]:
            return None
        item = dict(user)
        try:
            item["owners_list"] = json.loads(item.get("owners") or "[]")
        except (TypeError, json.JSONDecodeError):
            item["owners_list"] = []
        return item

    def _session_ok(self) -> bool:
        return self._current_user() is not None

    def _require_admin(self) -> bool:
        user = self._current_user()
        return bool(user and user.get("role") == "admin")

    def _require_report_access(self) -> bool:
        user = self._current_user()
        return bool(user and user.get("role") in REPORT_ROLES)

    def _require_router_control(self) -> bool:
        user = self._current_user()
        return bool(user and user.get("role") in ROUTER_ROLES)

    def _send_router_error(self, exc) -> None:
        if isinstance(exc, router_control.RouterInputError):
            self._send_json({"ok": False, "error": str(exc)}, 400)
        elif isinstance(exc, router_control.RouterConnectError):
            self._send_json({"ok": False, "error": str(exc)}, 502)
        else:
            self._send_json({"ok": False, "error": "路由器控制失败"}, 500)

    def _redirect(self, location: str, cookie: str | None = None) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _login_page(self, error: bool = False, next_path: str = "/") -> None:
        try:
            content = (STATIC_DIR / "login.html").read_text(encoding="utf-8")
        except OSError:
            self.send_error(500)
            return
        message = '<div class="error">账号或密码错误</div>' if error else ""
        content = content.replace("<!--ERROR-->", message)
        content = content.replace("<!--NEXT-->", html.escape(next_path or "/"))
        body = content.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _change_password_page(self, user, error: str = "") -> None:
        try:
            content = (STATIC_DIR / "change_password.html").read_text(encoding="utf-8")
        except OSError:
            self.send_error(500)
            return
        message = f'<div class="error">{html.escape(error)}</div>' if error else ""
        content = content.replace("<!--ERROR-->", message)
        content = content.replace(
            "<!--USERNAME-->", html.escape(str(user.get("username") or ""))
        )
        body = content.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path):
        if not path.exists() or not path.is_file():
            self.send_error(404)
            return
        body = path.read_bytes()
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix in {".html", ".css", ".js"}:
            mime += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        if path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/login":
            error = (query.get("error") or [""])[0] == "1"
            next_path = (query.get("next") or ["/"])[0]
            if not next_path.startswith("/") or next_path.startswith("//"):
                next_path = "/"
            user = self._current_user()
            if user and user.get("must_change_password"):
                self._redirect("/change-password")
                return
            if not error and user:
                self._redirect(next_path)
                return
            self._login_page(error, next_path)
            return
        if path == "/change-password":
            user = self._current_user()
            if not user:
                self._redirect("/login")
                return
            self._change_password_page(user)
            return
        if path == "/logout":
            cookie = f"{COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax"
            self._redirect("/login", cookie)
            return
        if path.startswith("/static/"):
            candidate = (STATIC_DIR / path[len("/static/") :]).resolve()
            if STATIC_DIR.resolve() in candidate.parents:
                self._send_file(candidate)
                return
        user = self._current_user()
        if not user:
            if path.startswith("/api/"):
                self._send_json({"ok": False, "error": "未登录"}, 401)
            else:
                self._redirect("/login?next=" + quote(self.path))
            return
        if user.get("must_change_password"):
            if path.startswith("/api/"):
                self._send_json(
                    {"ok": False, "error": "请先修改初始密码", "must_change_password": True},
                    403,
                )
            else:
                self._redirect("/change-password")
            return
        if path == "/api/overview":
            days = 7
            try:
                raw_days = int((query.get("days") or ["7"])[0])
                days = -1 if raw_days <= 0 else max(1, min(60, raw_days))
            except ValueError:
                pass
            user = self._current_user()
            key = (
                f"overview:{days}:{user['username'] if user else ''}:"
                f"{user['role'] if user else ''}:{user['owner'] if user else ''}"
            )
            now = time.time()
            with _cache_lock:
                if _cache["key"] == key and now - _cache["at"] < 20:
                    self._send_json(_cache["payload"])
                    return
            try:
                payload = overview(days, user)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 500)
                return
            with _cache_lock:
                _cache.update({"at": now, "key": key, "payload": payload})
            self._send_json(payload)
            return
        if path == "/api/users":
            if not self._require_admin():
                self._send_json({"ok": False, "error": "仅管理员可管理账号"}, 403)
                return
            current = self._current_user()
            self._send_json(
                {
                    "ok": True,
                    "users": list_users(),
                    "owners": all_owners(),
                    "current": current["username"] if current else "",
                }
            )
            return
        if path == "/api/logs":
            if not self._require_report_access():
                self._send_json({"ok": False, "error": "无权查看变更日志"}, 403)
                return
            try:
                limit = max(1, min(1000, int((query.get("limit") or ["300"])[0] or 300)))
            except ValueError:
                limit = 300
            event = (query.get("event") or [""])[0].strip()
            keyword = (query.get("q") or [""])[0].strip()
            clauses = []
            params: list = []
            if event:
                clauses.append("event=?")
                params.append(event)
            if keyword:
                like = "%" + keyword + "%"
                clauses.append(
                    "(username LIKE ? OR phone_id LIKE ? OR owner_old LIKE ? OR owner_new LIKE ? "
                    "OR status_old LIKE ? OR status_new LIKE ? OR detail LIKE ?)"
                )
                params.extend([like] * 7)
            sql = "SELECT * FROM roster_logs"
            if clauses:
                sql += " WHERE " + " AND ".join(clauses)
            sql += " ORDER BY changed_at DESC, id DESC LIMIT ?"
            params.append(limit)
            conn = connect()
            try:
                rows = [dict(row) for row in conn.execute(sql, params)]
            finally:
                conn.close()
            self._send_json({"ok": True, "logs": rows})
            return
        if path == "/api/router/exit":
            if not self._require_router_control():
                self._send_json({"ok": False, "error": "仅管理员和组长可控制出口 IP"}, 403)
                return
            phone_id = (query.get("phone_id") or [""])[0].strip()
            try:
                config = load_config()
                if not router_control.is_enabled(config):
                    raise router_control.RouterInputError("出口切换功能未启用")
                normalized = router_control.normalize_phone_id(phone_id)
                target = router_control.resolve_target_ip(normalized, config)
                router = router_control.OpenClashRouter(config)
                preview = router.preview(target)
                self._send_json(
                    {
                        "ok": True,
                        "phone_id": normalized,
                        "target": target,
                        "previous": preview.get("previous") or "",
                        "current": preview.get("current") or "",
                        "changed": bool(preview.get("changed")),
                        "verified": False,
                    }
                )
            except router_control.RouterError as exc:
                self._send_router_error(exc)
            except Exception:
                self._send_router_error(None)
            return
        if path == "/api/funnel":
            if not self._require_report_access():
                self._send_json({"ok": False, "error": "无权查看漏斗报告"}, 403)
                return
            self._send_json(funnel_report())
            return
        if path == "/api/low-followers":
            user = self._current_user()
            if not user or user.get("role") not in ACCOUNT_DETAIL_ROLES:
                self._send_json({"ok": False, "error": "无权查看低粉账号"}, 403)
                return
            try:
                self._send_json(low_followers(user))
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 500)
            return
        if path == "/api/revenue":
            user = self._current_user()
            if not user:
                self._send_json({"ok": False, "error": "未登录"}, 401)
                return
            role = user.get("role")
            allowed = None if role in {"admin", "viewer"} else allowed_owner_names(user)
            include_details = role != "viewer"
            range_key = (query.get("range") or ["month"])[0].strip().lower()
            owner = (query.get("owner") or [""])[0].strip()
            account = (query.get("account") or [""])[0].strip()
            start = (query.get("start") or [""])[0].strip()
            end = (query.get("end") or [""])[0].strip()
            conn = connect()
            try:
                payload = revenue.report(conn, load_config(), allowed, include_details,
                                         owner=owner, range_key=range_key, start=start, end=end,
                                         account=account)
            finally:
                conn.close()
            self._send_json(payload)
            return
        if path == "/api/day":
            date = (query.get("date") or [""])[0]
            if not DATE_RE.match(date):
                self._send_json({"ok": False, "error": "日期格式应为 YYYY-MM-DD"}, 400)
                return
            try:
                self._send_json(day_detail(date, self._current_user()))
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 500)
            return
        if path == "/api/owner":
            name = (query.get("name") or [""])[0].strip()
            try:
                days = int((query.get("days") or ["30"])[0])
            except ValueError:
                days = 30
            if not name:
                self._send_json({"ok": False, "error": "缺少负责人"}, 400)
                return
            try:
                self._send_json(owner_detail(name, days, self._current_user()))
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 500)
            return
        if path == "/api/owner-growth":
            name = (query.get("name") or [""])[0].strip()
            try:
                days = int((query.get("days") or ["30"])[0])
            except ValueError:
                days = 30
            if not name:
                self._send_json({"ok": False, "error": "缺少负责人"}, 400)
                return
            try:
                self._send_json(owner_growth(name, days, self._current_user()))
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 500)
            return
        if path == "/api/account":
            username = (query.get("username") or [""])[0].strip().lstrip("@")
            try:
                days = int((query.get("days") or ["30"])[0])
            except ValueError:
                days = 30
            if not username:
                self._send_json({"ok": False, "error": "缺少账号"}, 400)
                return
            try:
                payload = account_detail(username, days, self._current_user())
                self._send_json(payload, 403 if payload.get("forbidden") else 200)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 500)
            return
        if path == "/api/settings" and self.command == "GET":
            config = load_config()
            self._send_json(
                {
                    "interval_hours": config.get("interval_hours", 12),
                    "schedule_times": config.get("schedule_times", []),
                    "max_accounts_per_run": config.get("max_accounts_per_run", 0),
                }
            )
            return
        if path in {"/", "/index.html"}:
            self._send_file(STATIC_DIR / "index.html")
            return
        if path.startswith("/static/"):
            candidate = (STATIC_DIR / path[len("/static/") :]).resolve()
            if STATIC_DIR.resolve() in candidate.parents:
                self._send_file(candidate)
                return
        self.send_error(404)

    def do_POST(self):
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if parsed.path == "/login":
            form = parse_qs(raw.decode("utf-8", "replace"))
            username = (form.get("username") or [""])[0]
            password = (form.get("password") or [""])[0]
            next_path = (form.get("next") or ["/"])[0]
            if not next_path.startswith("/") or next_path.startswith("//"):
                next_path = "/"
            user = get_user(username)
            if user and user["active"] and verify_user_password(user, password):
                token, days = make_session(user)
                conn = connect_rw()
                conn.execute(
                    "UPDATE users SET last_login=? WHERE username=?",
                    (int(time.time()), username),
                )
                conn.commit()
                conn.close()
                cookie = (
                    f"{COOKIE_NAME}={token}; Path=/; Max-Age={days * 86400}; "
                    "HttpOnly; Secure; SameSite=Lax"
                )
                if user["must_change_password"]:
                    self._redirect("/change-password", cookie)
                else:
                    self._redirect(next_path, cookie)
            else:
                self._redirect("/login?error=1&next=" + quote(next_path))
            return
        if parsed.path == "/api/revenue/ingest":
            config = load_config()
            expected = str(config.get("revenue_ingest_token") or "")
            supplied = self.headers.get("X-Revenue-Token", "")
            if not expected or not supplied or not hmac.compare_digest(expected, supplied):
                self._send_json({"ok": False, "error": "收益采集令牌无效"}, 401)
                return
            try:
                payload = json.loads(raw or b"{}")
                snapshots = payload if isinstance(payload, list) else [payload]
                conn = connect_rw()
                try:
                    revenue.ensure_schema(conn)
                    results = [revenue.ingest_snapshot(conn, item) for item in snapshots]
                finally:
                    conn.close()
                self._send_json({"ok": True, "ingested": len(results), "results": results})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
            return
        if parsed.path == "/change-password":
            user = self._current_user()
            if not user:
                self._redirect("/login")
                return
            form = parse_qs(raw.decode("utf-8", "replace"))
            password = (form.get("password") or [""])[0]
            confirm = (form.get("confirm") or [""])[0]
            try:
                if len(password) < 6:
                    raise ValueError("密码至少 6 位")
                if password != confirm:
                    raise ValueError("两次输入的新密码不一致")
                if verify_user_password(user, password):
                    raise ValueError("新密码不能与初始密码相同")
                change_user_password(user["username"], password)
            except ValueError as exc:
                self._change_password_page(user, str(exc))
                return
            self._redirect("/")
            return
        user = self._current_user()
        if not user:
            self._send_json({"ok": False, "error": "未登录"}, 401)
            return
        if user.get("must_change_password"):
            self._send_json(
                {"ok": False, "error": "请先修改初始密码", "must_change_password": True},
                403,
            )
            return
        if parsed.path == "/api/router/exit":
            current = self._current_user()
            if not current or current.get("role") not in ROUTER_ROLES:
                self._send_json({"ok": False, "error": "仅管理员和组长可控制出口 IP"}, 403)
                return
            try:
                payload = json.loads(raw or b"{}")
            except json.JSONDecodeError:
                self._send_json({"ok": False, "error": "请求格式不正确"}, 400)
                return
            if not isinstance(payload, dict):
                self._send_json({"ok": False, "error": "请求格式不正确"}, 400)
                return
            phone_id = ""
            target = ""
            try:
                phone_id = str(payload.get("phone_id") or "").strip()
                config = load_config()
                if not router_control.is_enabled(config):
                    raise router_control.RouterInputError("出口切换功能未启用")
                phone_id = router_control.normalize_phone_id(phone_id)
                target = router_control.resolve_target_ip(phone_id, config)
                router = router_control.OpenClashRouter(config)
                result = router.set_manual_exit(target)
                previous = result.get("previous") or ""
                current_ip = result.get("current") or ""
                changed = bool(result.get("changed"))
                record_router_audit(
                    current.get("username"),
                    current.get("role"),
                    phone_id,
                    target,
                    previous,
                    current_ip,
                    changed,
                    "切换成功" if changed else "当前已是目标出口",
                )
                self._send_json(
                    {
                        "ok": True,
                        "phone_id": phone_id,
                        "target": target,
                        "previous": previous,
                        "current": current_ip,
                        "changed": changed,
                        "verified": False,
                    }
                )
            except router_control.RouterError as exc:
                record_router_audit(
                    current.get("username"), current.get("role"), phone_id,
                    target, "", "", False, str(exc),
                )
                self._send_router_error(exc)
            except Exception:
                record_router_audit(
                    current.get("username"), current.get("role"), phone_id,
                    target, "", "", False, "路由器控制失败",
                )
                self._send_router_error(None)
            return
        if parsed.path == "/api/users":
            current = self._current_user()
            if not current or current.get("role") != "admin":
                self._send_json({"ok": False, "error": "仅管理员可管理账号"}, 403)
                return
            try:
                payload = json.loads(raw or b"{}")
                action = str(payload.get("action") or "create")
                username = str(payload.get("username") or "").strip()
                if action == "create":
                    create_user(
                        username,
                        str(payload.get("password") or ""),
                        str(payload.get("role") or "owner"),
                        str(payload.get("owner") or ""),
                        payload.get("owners") or [],
                    )
                elif action in {"update", "disable", "enable"}:
                    if action == "disable":
                        payload = {"active": False}
                    elif action == "enable":
                        payload = {"active": True}
                    update_user(current["username"], username, payload)
                elif action == "delete":
                    delete_user(current["username"], username)
                else:
                    raise ValueError("未知操作")
                self._send_json(
                    {
                        "ok": True,
                        "users": list_users(),
                        "owners": all_owners(),
                    }
                )
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 500)
            return
        if parsed.path in {"/api/settings", "/api/refresh"} and not self._require_admin():
            self._send_json({"ok": False, "error": "仅管理员可操作"}, 403)
            return
        if parsed.path == "/api/settings":
            try:
                payload = json.loads(raw or b"{}")
                config = load_config()
                if "interval_hours" in payload:
                    config["interval_hours"] = max(0.5, min(168, float(payload["interval_hours"])))
                if "max_accounts_per_run" in payload:
                    config["max_accounts_per_run"] = max(1, min(500, int(payload["max_accounts_per_run"])))
                if "schedule_times" in payload:
                    items = payload["schedule_times"]
                    if not isinstance(items, list) or not 1 <= len(items) <= 6:
                        raise ValueError("采集时间需要 1–6 个")
                    cleaned = []
                    for item in items:
                        match = re.match(r"^(\d{1,2}):(\d{2})$", str(item).strip())
                        if not match:
                            raise ValueError("时间格式应为 HH:MM")
                        hour, minute = int(match.group(1)), int(match.group(2))
                        if hour > 23 or minute > 59:
                            raise ValueError("时间超出范围")
                        cleaned.append(f"{hour:02d}:{minute:02d}")
                    config["schedule_times"] = sorted(set(cleaned))
                    try:
                        import collector
                        epoch = collector.next_schedule_epoch(config)
                        state_conn = sqlite3.connect(DB_PATH)
                        state_conn.execute(
                            "INSERT INTO state(key, value) VALUES('next_run_at', ?) "
                            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                            (str(epoch),),
                        )
                        state_conn.commit()
                        state_conn.close()
                    except Exception:
                        pass
                save_config(config)
                self._send_json({"ok": True, "config": config})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
            return
        if parsed.path == "/api/refresh":
            subprocess.Popen(
                [sys.executable, str(APP_DIR / "collector.py"), "--force"],
                cwd=str(ROOT),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self._send_json({"ok": True, "started": True})
            return
        self.send_error(404)


def main():
    config = load_config()
    ensure_users_schema()
    ensure_logs_schema()
    ensure_router_schema()
    ensure_revenue_schema()
    port = int(config.get("web_port", 8090))
    host = str(config.get("web_host") or "0.0.0.0")
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"dashboard: http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
