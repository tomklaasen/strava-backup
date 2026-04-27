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

## Prerequisites

1. Create a Strava API application at [strava.com/settings/api](https://www.strava.com/settings/api)
2. Set the **Authorization Callback Domain** to `localhost`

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
