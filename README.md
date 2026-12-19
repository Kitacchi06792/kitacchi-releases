# kitacchi-releases
Public chapter release RSS feed for Kitacchi TL.

## Divine Pet Supplier release dates

GitHub Actions refreshes the feed once daily at 9:10 PM IST (15:40 UTC). Editing
the schedule does not publish immediately. To queue a chapter, add its number
and actual public release time with the timezone to `dps_public_release_schedule`
in `release-config.json`. Example: `"26": "2026-12-18T21:00:00+05:30"`.
The job adds an entry only when that time has passed and Patreon reports the
post is public. If it is still locked, it can be picked up on the next daily
run. The feed uses the listed release time, not the time of the workflow run.
Keep the verified per-post dates for existing entries.
