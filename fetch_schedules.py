#!/usr/bin/env python3
"""Fetch ordered playlist video durations and write schedules.json.

Usage:
    YOUTUBE_API_KEY=... python3 fetch_schedules.py [--output PATH] [--only PLAYLIST_ID ...]

Behaviour:
  * Playlist IDs are read from the CHANNELS table in index.html (falls back to
    the built-in tuple below), so the two files cannot drift apart.
  * Items without a videoId, and videos the API does not return (private,
    deleted, live/upcoming with zero duration), are skipped with a log line
    instead of aborting the whole run.
  * A playlist that fails keeps its previous durations from schedules.json.
  * schedules.json is rewritten atomically after every successful playlist, so
    partial progress is never lost and the file is never half-written.
  * Exit code: 0 all playlists updated, 2 some failed, 1 nothing could run.
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

FALLBACK_PLAYLIST_IDS = (
    "PLtw-yKamuH9t2uocC8ZFpZ0497u_ZDJMW",
    "PLAwFv2Pp2unyyX8kj0B15xHEBaSc0tFBI",
    "PLXcBwi6_gbD7_O6QRjRf25BuaSzFUWsji",
    "PLCF8985757D46B26E",
    "PLyZoZ-_Ib5HFEWieYJsgdB1t-KUQHfL4K",
    "PLF6C386A98BB20FC0",
    "PL0F80E1E017D4CB94",
    "PL750117F9393D7F52",
    "PLdhDqq38-utHs_o0MoiQw-DgJ6efoqF15",
    "PLD6F57DE736BB559F",
    "PLqi7m5ZKUQDF1cxYIwPuRJbpb0NHKxF34",
    "PLCSv-dj2OJ5kgeDRCu0dXVOtPBirdIHGY",
    "PL46FAEC9F9AAA117C",
    "PL6A664D1B30109FFD",
    "PL38CD8C4CE0833639",
    "PLCSv-dj2OJ5nWJiA-1Z53MI7cBB-A82Ky",
)
API_ROOT = "https://www.googleapis.com/youtube/v3"
HERE = Path(__file__).resolve().parent
DEFAULT_OUTPUT = HERE / "schedules.json"
INDEX_HTML = HERE / "index.html"
MAX_ATTEMPTS = 3
QUOTA_REASONS = {"quotaExceeded", "dailyLimitExceeded"}
ISO_DURATION = re.compile(
    r"^P(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?$"
)


class QuotaError(RuntimeError):
    """The API quota is exhausted; remaining playlists cannot be fetched."""


def log(message):
    print(message, file=sys.stderr)


def load_playlist_ids():
    ids = []
    try:
        html = INDEX_HTML.read_text(encoding="utf-8")
        ids = re.findall(r'playlistId:\s*"([^"]+)"', html)
    except OSError:
        pass
    if not ids:
        ids = list(FALLBACK_PLAYLIST_IDS)
    return list(dict.fromkeys(ids))  # de-duplicate, keep order


def api_get(resource, params, api_key):
    query = urllib.parse.urlencode(params)
    request = urllib.request.Request(
        f"{API_ROOT}/{resource}?{query}",
        headers={"X-Goog-Api-Key": api_key},  # header keeps the key out of URLs/logs
    )
    last_error = "unknown error"
    for attempt in range(MAX_ATTEMPTS):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            reason = ""
            try:
                body = json.load(error)
                errors = body.get("error", {}).get("errors") or [{}]
                reason = errors[0].get("reason", "")
            except (ValueError, AttributeError):
                pass
            if error.code == 403 and reason in QUOTA_REASONS:
                raise QuotaError("YouTube API quota exceeded") from None
            if error.code in (429, 500, 502, 503, 504) and attempt < MAX_ATTEMPTS - 1:
                last_error = f"HTTP {error.code}"
                time.sleep(2 ** attempt)
                continue
            raise RuntimeError(
                f"YouTube API request failed with HTTP {error.code}"
                + (f" ({reason})" if reason else "")
            ) from None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
            last_error = str(error)
            if attempt < MAX_ATTEMPTS - 1:
                time.sleep(2 ** attempt)
                continue
    raise RuntimeError(f"YouTube API request failed: {last_error}")


def playlist_video_ids(playlist_id, api_key):
    """Return (ids, skipped) where skipped counts items without a videoId."""
    video_ids = []
    skipped = 0
    page_token = None
    while True:
        params = {"part": "contentDetails", "playlistId": playlist_id, "maxResults": 50}
        if page_token:
            params["pageToken"] = page_token
        page = api_get("playlistItems", params, api_key)
        for item in page.get("items", []):
            video_id = (item.get("contentDetails") or {}).get("videoId")
            if video_id:
                video_ids.append(video_id)
            else:
                skipped += 1
        page_token = page.get("nextPageToken")
        if not page_token:
            break
    return video_ids, skipped


def duration_seconds(value):
    match = ISO_DURATION.fullmatch(value or "")
    if not match:
        raise ValueError(f"Unsupported YouTube duration: {value!r}")
    parts = {key: int(number or 0) for key, number in match.groupdict().items()}
    duration = (
        parts["days"] * 86400 + parts["hours"] * 3600 + parts["minutes"] * 60 + parts["seconds"]
    )
    if duration <= 0:
        raise ValueError(f"Zero-length duration: {value!r}")
    return duration


def playlist_durations(playlist_id, api_key):
    """Return ordered durations for every usable video; log and skip the rest."""
    video_ids, no_id = playlist_video_ids(playlist_id, api_key)
    if no_id:
        log(f"  {playlist_id}: skipped {no_id} item(s) without a videoId")
    if not video_ids:
        raise RuntimeError(f"Playlist {playlist_id} has no usable video IDs")

    durations_by_id = {}
    bad_duration = 0
    for offset in range(0, len(video_ids), 50):
        batch = video_ids[offset : offset + 50]
        response = api_get(
            "videos",
            {"part": "contentDetails", "id": ",".join(batch), "maxResults": 50},
            api_key,
        )
        for video in response.get("items", []):
            try:
                durations_by_id[video["id"]] = duration_seconds(
                    video["contentDetails"]["duration"]
                )
            except (KeyError, ValueError) as error:
                bad_duration += 1
                log(f"  {playlist_id}: skipped video {video.get('id', '?')}: {error}")

    missing = sum(1 for video_id in video_ids if video_id not in durations_by_id) - bad_duration
    if missing > 0:
        log(f"  {playlist_id}: {missing} video(s) unavailable (private/deleted); skipped")

    durations = [durations_by_id[v] for v in video_ids if v in durations_by_id]
    if not durations:
        raise RuntimeError(f"Playlist {playlist_id} returned no usable durations")
    return durations


def valid_durations(value):
    return (
        isinstance(value, list)
        and len(value) > 0
        and all(isinstance(d, int) and not isinstance(d, bool) and d > 0 for d in value)
    )


def load_existing(path, playlist_ids):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {pid: (data[pid] if valid_durations(data.get(pid)) else []) for pid in playlist_ids}


def write_atomic(path, schedules):
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(schedules, indent=2) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(path)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--only", nargs="+", metavar="PLAYLIST_ID",
                        help="refresh only these playlists, keep the rest")
    return parser.parse_args()


def main():
    args = parse_args()
    api_key = os.environ.get("YOUTUBE_API_KEY")
    if not api_key:
        log("Error: set the YOUTUBE_API_KEY environment variable first")
        return 1

    all_ids = load_playlist_ids()
    targets = [pid for pid in (args.only or all_ids) if pid in all_ids] if args.only else all_ids
    if args.only and len(targets) != len(args.only):
        unknown = sorted(set(args.only) - set(all_ids))
        log(f"Ignoring unknown playlist ID(s): {', '.join(unknown)}")

    schedules = load_existing(args.output, all_ids)
    write_atomic(args.output, schedules)  # make sure a complete, valid file always exists

    updated, failed = [], []
    for index, playlist_id in enumerate(targets):
        try:
            schedules[playlist_id] = playlist_durations(playlist_id, api_key)
        except QuotaError as error:
            log(f"Stopping: {error}")
            failed.extend(targets[index:])
            break
        except (RuntimeError, ValueError) as error:
            log(f"Failed {playlist_id}: {error} (keeping previous data)")
            failed.append(playlist_id)
            continue
        write_atomic(args.output, schedules)  # persist progress after each good playlist
        updated.append(playlist_id)
        print(f"OK {playlist_id}: {len(schedules[playlist_id])} durations")

    total = sum(len(d) for d in schedules.values())
    print(f"Updated {len(updated)}/{len(targets)} playlists; "
          f"{total} durations in {args.output}")
    if failed:
        log(f"Not updated: {', '.join(failed)}")
        return 2 if updated else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
