# strava-backup

A Python script to back up all your Strava data via the Strava API.

## What gets backed up

| Path | Contents |
|---|---|
| `backup/athlete.json` | Athlete profile |
| `backup/gear/` | Bikes & shoes |
| `backup/activities_list.json` | Summary of all activities |
| `backup/activities/` | Detailed metadata per activity |
| `backup/streams/` | GPS, heart rate, power, cadence, altitude per activity |
| `backup/laps/` | Lap data per activity |
| `backup/routes.json` | Saved routes |
| `backup/starred_segments.json` | Starred segments |

Re-running is safe — already-downloaded activities are skipped, making it suitable as an incremental backup.

The script is designed for unattended scheduling: on hitting Strava's rate limit it exits cleanly (status 0) instead of sleeping, so a cron job can resume on the next tick. The activities list is cached for 12 hours to avoid burning API quota on repeated full re-fetches.

## Prerequisites

1. Create a Strava API application at [strava.com/settings/api](https://www.strava.com/settings/api)
2. Set the **Authorization Callback Domain** to `localhost`

> **Active Strava subscription required.** Since **2026-06-30**, Strava's Standard-tier
> API access requires the app owner to hold an active Strava subscription. Without one,
> your API application is flagged **Inactive** and every request returns `403 Forbidden`
> (`errors: [{ field: "Status", code: "Inactive" }]`) — no code or re-auth can work around it.
> If the script exits reporting an Inactive app, reactivate it at
> [strava.com/settings/api](https://www.strava.com/settings/api); your saved tokens keep working once it's Active again.

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env
# fill in your Client ID and Client Secret in .env
```

## Usage

```bash
python backup.py
```

On first run, a browser window will open asking you to authorize the app. After that, tokens are cached in `.tokens.json` and refreshed automatically.

## Scheduling via cron

Because the script exits on rate-limit, it pairs well with a cron schedule. Example crontab:

```cron
*/15 * * * * cd /path/to/strava-backup && /path/to/strava-backup/.venv/bin/python -u backup.py >> /path/to/strava-backup/backup.log 2>&1

0 3 * * * /usr/sbin/logrotate -s /path/to/strava-backup/.logrotate.state /path/to/strava-backup/logrotate.conf
```

A `logrotate.conf` is included for weekly rotation of `backup.log`.

## Optional: monitoring with healthchecks.io

Set `HEALTHCHECK_URL` in `.env` to a [healthchecks.io](https://healthchecks.io) ping URL (e.g. `https://hc-ping.com/<uuid>`). The script will:

- ping `<url>/start` when a run begins
- ping `<url>` on clean exit (including exit-on-rate-limit)
- ping `<url>/fail` on any exception, including when the API application is Inactive (see [Prerequisites](#prerequisites)) — so you're alerted rather than assuming the backup succeeded

If `HEALTHCHECK_URL` is unset, monitoring is silently skipped.
