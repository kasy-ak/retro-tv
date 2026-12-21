# تلاوات مستمرة — Retro Quran TV

A static page that plays 16 YouTube recitation playlists as "live" channels. Every channel
follows a deterministic clock, so all viewers see the same video at the same position.

## Files

| File | Purpose |
| --- | --- |
| `index.html` | The TV (UI, playback engine, sleep timer) |
| `schedules.json` | Real video durations per playlist (empty until generated) |
| `fetch_schedules.py` | Generates `schedules.json` from the YouTube Data API v3 |
| `quran-manahj-thumbnail.png` | Optional channel-change image (page works without it) |

## Run

Serve the folder over HTTP (`python3 -m http.server`) and open it. Opening `index.html` via
`file://` works, but `schedules.json` cannot be fetched there.

## Generate accurate schedules

```bash
export YOUTUBE_API_KEY=your_key
python3 fetch_schedules.py            # all 16 playlists
python3 fetch_schedules.py --only PLtw-yKamuH9t2uocC8ZFpZ0497u_ZDJMW
```

* Playlist IDs are read from `index.html`, so they stay in sync.
* Bad items are skipped; a failing playlist keeps its previous data.
* The file is rewritten atomically after each playlist (partial progress is kept).
* Exit codes: `0` all updated, `2` partial, `1` nothing updated.

Without real durations the page uses a fixed slot per video (`slotSeconds`), so the live
position is approximate. Re-run the script occasionally, since playlists change.

## Notes

* Durations are only used when their count equals the real playlist length reported by
  YouTube; otherwise the fixed slot is used for that channel.
* Newly fetched `schedules.json` data applies the next time a channel is started.
