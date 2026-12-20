#!/usr/bin/env python3
"""Fetch ordered playlist video durations and write schedules.json."""

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


PLAYLIST_IDS = (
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
OUTPUT = Path(__file__).with_name("schedules.json")
ISO_DURATION = re.compile(
    r"^PT(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?$"
)


def api_get(resource, params, api_key):
    query = urllib.parse.urlencode({**params, "key": api_key})
    request = urllib.request.Request(f"{API_ROOT}/{resource}?{query}")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"YouTube API request failed with HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        raise RuntimeError(f"YouTube API request failed: {error}") from None

    if "error" in payload:
        message = payload["error"].get("message", "unknown API error")
        raise RuntimeError(f"YouTube API error: {message}")
    return payload


def playlist_video_ids(playlist_id, api_key):
    video_ids = []
    page_token = None
    while True:
        params = {
            "part": "contentDetails",
            "playlistId": playlist_id,
            "maxResults": 50,
        }
        if page_token:
            params["pageToken"] = page_token
        page = api_get("playlistItems", params, api_key)
        video_ids.extend(
            item.get("contentDetails", {}).get("videoId")
            for item in page.get("items", [])
        )
        page_token = page.get("nextPageToken")
        if not page_token:
            break
    return video_ids


def duration_seconds(value):
    match = ISO_DURATION.fullmatch(value)
    if not match:
        raise ValueError(f"Unsupported YouTube duration: {value}")
    parts = {key: int(number or 0) for key, number in match.groupdict().items()}
    duration = parts["hours"] * 3600 + parts["minutes"] * 60 + parts["seconds"]
    if duration <= 0:
        raise ValueError(f"Invalid YouTube duration: {value}")
    return duration


def playlist_durations(playlist_id, api_key):
    video_ids = playlist_video_ids(playlist_id, api_key)
    if not video_ids:
        raise RuntimeError(f"Playlist {playlist_id} returned no video IDs")
    if any(not video_id for video_id in video_ids):
        raise RuntimeError(
            f"Playlist {playlist_id} contains an item without a video ID; "
            "cannot build a complete schedule"
        )

    durations_by_id = {}
    for offset in range(0, len(video_ids), 50):
        batch = video_ids[offset : offset + 50]
        response = api_get(
            "videos",
            {"part": "contentDetails", "id": ",".join(batch), "maxResults": 50},
            api_key,
        )
        for video in response.get("items", []):
            durations_by_id[video["id"]] = duration_seconds(
                video["contentDetails"]["duration"]
            )

    missing = [video_id for video_id in video_ids if video_id not in durations_by_id]
    if missing:
        raise RuntimeError(
            f"Could not retrieve durations for {len(missing)} item(s) in "
            f"playlist {playlist_id}; schedules.json was not updated"
        )
    return [durations_by_id[video_id] for video_id in video_ids]


def main():
    api_key = os.environ.get("YOUTUBE_API_KEY")
    if not api_key:
        raise RuntimeError("Set the YOUTUBE_API_KEY environment variable first")

    schedules = {
        playlist_id: playlist_durations(playlist_id, api_key)
        for playlist_id in PLAYLIST_IDS
    }
    temporary_output = OUTPUT.with_suffix(".json.tmp")
    temporary_output.write_text(
        json.dumps(schedules, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary_output.replace(OUTPUT)
    total = sum(len(durations) for durations in schedules.values())
    print(f"Wrote {total} durations for {len(schedules)} playlists to {OUTPUT}")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
