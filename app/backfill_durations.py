#!/usr/bin/env python3
"""Backfill video durations and remove videos shorter than the threshold."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import collector


def parse_duration(value) -> int | None:
    if value is None:
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def fetch_single_duration(config: dict, url: str) -> int | None:
    ytdlp = config.get("ytdlp") or "yt-dlp"
    command = [ytdlp, "--no-warnings", "-J", url]
    proxy = collector.proxy_url(config)
    if proxy:
        command[2:2] = ["--proxy", proxy]
    proc = subprocess.run(command, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        return None
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None
    return parse_duration(payload.get("duration"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--min-duration", type=int, default=60)
    args = parser.parse_args()
    config = collector.load_config()
    min_duration = int(config.get("min_video_duration", args.min_duration))
    conn = collector.connect()
    collector.init_db(conn)
    playlist_end = int(config.get("playlist_end", 120))
    gap = float(config.get("request_gap_seconds", 0.4))
    accounts = [
        row["username"]
        for row in conn.execute("SELECT username FROM accounts ORDER BY username")
    ]
    updated = 0
    unresolved: dict[str, tuple[str, str]] = {}
    failed_accounts = []
    for index, username in enumerate(accounts, 1):
        count = conn.execute(
            "SELECT COUNT(*) FROM videos WHERE username=?", (username,)
        ).fetchone()[0]
        if not count:
            continue
        limit = max(playlist_end, count + 10)
        try:
            posts = collector.fetch_posts(config, username, limit)
        except Exception as exc:
            failed_accounts.append((username, str(exc)[:200]))
            print(f"[{index}/{len(accounts)}] {username} failed: {exc}", flush=True)
            continue
        durations = {}
        for item in posts:
            video_id = str(item.get("id") or "").strip()
            if not video_id:
                continue
            durations[video_id] = parse_duration(item.get("duration"))
        rows = conn.execute(
            "SELECT video_id, url, duration FROM videos WHERE username=?", (username,)
        ).fetchall()
        account_updated = 0
        for row in rows:
            video_id = row["video_id"]
            duration = durations.get(video_id)
            if duration is None and row["duration"] is not None:
                duration = int(row["duration"])
            if duration is not None:
                if row["duration"] != duration:
                    conn.execute(
                        "UPDATE videos SET duration=? WHERE video_id=?",
                        (duration, video_id),
                    )
                account_updated += 1
            else:
                unresolved[video_id] = (username, row["url"] or "")
        conn.commit()
        updated += account_updated
        print(
            f"[{index}/{len(accounts)}] {username}: posts={len(posts)} "
            f"updated={account_updated}/{len(rows)}",
            flush=True,
        )
        time.sleep(gap)

    if unresolved:
        print(f"resolving {len(unresolved)} videos by direct metadata", flush=True)
        for index, (video_id, (username, url)) in enumerate(unresolved.items(), 1):
            if not url:
                url = f"https://www.tiktok.com/@{username}/video/{video_id}"
            duration = fetch_single_duration(config, url)
            if duration is not None:
                conn.execute(
                    "UPDATE videos SET duration=? WHERE video_id=?",
                    (duration, video_id),
                )
                updated += 1
            if index % 20 == 0:
                print(f"  direct metadata {index}/{len(unresolved)}", flush=True)
            time.sleep(gap)
        conn.commit()

    short_count = conn.execute(
        "SELECT COUNT(*) FROM videos WHERE duration IS NULL OR duration < ?",
        (min_duration,),
    ).fetchone()[0]
    conn.execute(
        "DELETE FROM video_snapshots WHERE video_id IN "
        "(SELECT video_id FROM videos WHERE duration IS NULL OR duration < ?)",
        (min_duration,),
    )
    conn.execute(
        "DELETE FROM videos WHERE duration IS NULL OR duration < ?",
        (min_duration,),
    )
    collector.rebuild_daily(conn, config)
    collector.rebuild_growth(conn, config, force=True)
    conn.commit()
    remaining = conn.execute("SELECT COUNT(*) FROM videos").fetchone()[0]
    unknown = conn.execute(
        "SELECT COUNT(*) FROM videos WHERE duration IS NULL"
    ).fetchone()[0]
    print(
        f"done updated={updated} removed_short={short_count} remaining={remaining} "
        f"unknown_duration={unknown} failed_accounts={len(failed_accounts)}",
        flush=True,
    )
    if failed_accounts:
        print("failed_accounts:", failed_accounts[:20], flush=True)
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
