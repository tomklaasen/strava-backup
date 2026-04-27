#!/usr/bin/env python3

import json
import os
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import requests
from dotenv import load_dotenv

load_dotenv()

CLIENT_ID = os.environ.get("STRAVA_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("STRAVA_CLIENT_SECRET", "")
REDIRECT_PORT = 8080
REDIRECT_URI = f"http://localhost:{REDIRECT_PORT}/callback"
TOKEN_FILE = Path(".tokens.json")
BACKUP_DIR = Path("backup")

API_BASE = "https://www.strava.com/api/v3"
AUTH_URL = "https://www.strava.com/oauth/authorize"
TOKEN_URL = "https://www.strava.com/oauth/token"
SCOPES = "read,activity:read_all,profile:read_all"

STREAM_TYPES = "time,distance,latlng,altitude,velocity_smooth,heartrate,cadence,watts,temp,moving,grade_smooth"

# Strava allows 100 requests/15min, 1000/day — conservative pacing
REQUEST_DELAY = 1.0


class _OAuthHandler(BaseHTTPRequestHandler):
    code = None

    def do_GET(self):
        if urlparse(self.path).path == "/callback":
            params = parse_qs(urlparse(self.path).query)
            _OAuthHandler.code = params.get("code", [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<h1>Authorization successful! You can close this tab.</h1>")

    def log_message(self, *_):
        pass


def _oauth_flow():
    if not CLIENT_ID or not CLIENT_SECRET:
        raise SystemExit("Set STRAVA_CLIENT_ID and STRAVA_CLIENT_SECRET environment variables.")

    params = {
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "approval_prompt": "auto",
        "scope": SCOPES,
    }
    print("Opening browser for Strava authorization...")
    webbrowser.open(f"{AUTH_URL}?{urlencode(params)}")

    server = HTTPServer(("localhost", REDIRECT_PORT), _OAuthHandler)
    while _OAuthHandler.code is None:
        server.handle_request()

    resp = requests.post(TOKEN_URL, data={
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "code": _OAuthHandler.code,
        "grant_type": "authorization_code",
    })
    resp.raise_for_status()
    tokens = resp.json()
    TOKEN_FILE.write_text(json.dumps(tokens, indent=2))
    return tokens


def _refresh_tokens(refresh_token):
    resp = requests.post(TOKEN_URL, data={
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    })
    resp.raise_for_status()
    tokens = resp.json()
    TOKEN_FILE.write_text(json.dumps(tokens, indent=2))
    return tokens


def get_tokens():
    if TOKEN_FILE.exists():
        tokens = json.loads(TOKEN_FILE.read_text())
        if tokens["expires_at"] < time.time() + 300:
            print("Refreshing access token...")
            tokens = _refresh_tokens(tokens["refresh_token"])
        return tokens
    return _oauth_flow()


class StravaClient:
    def __init__(self, access_token):
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {access_token}"

    def get(self, path, **params):
        time.sleep(REQUEST_DELAY)
        resp = self.session.get(f"{API_BASE}{path}", params=params or None)

        if resp.status_code == 429:
            limit_reset = resp.headers.get("X-RateLimit-Reset")
            wait = max(int(limit_reset) - time.time(), 60) if limit_reset else 900
            print(f"  Rate limited — waiting {wait:.0f}s...")
            time.sleep(wait)
            return self.get(path, **params)

        resp.raise_for_status()
        return resp.json()

    def get_all(self, path, **params):
        page = 1
        while True:
            batch = self.get(path, page=page, per_page=200, **params)
            if not batch:
                break
            yield from batch
            if len(batch) < 200:
                break
            page += 1


def save(path, data):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2))


def backup_athlete(client):
    print("Athlete profile...")
    athlete = client.get("/athlete")
    save(BACKUP_DIR / "athlete.json", athlete)
    return athlete


def backup_gear(client, athlete):
    ids = [g["id"] for g in athlete.get("bikes", []) + athlete.get("shoes", [])]
    if not ids:
        return
    print(f"Gear ({len(ids)} items)...")
    for gear_id in ids:
        gear = client.get(f"/gear/{gear_id}")
        save(BACKUP_DIR / "gear" / f"{gear_id}.json", gear)
        print(f"  {gear.get('name', gear_id)}")


def backup_routes(client, athlete_id):
    print("Routes...")
    routes = list(client.get_all(f"/athletes/{athlete_id}/routes"))
    save(BACKUP_DIR / "routes.json", routes)
    print(f"  {len(routes)} routes")


def backup_starred_segments(client):
    print("Starred segments...")
    segments = list(client.get_all("/segments/starred"))
    save(BACKUP_DIR / "starred_segments.json", segments)
    print(f"  {len(segments)} segments")


def backup_activities(client):
    print("Activities list...")
    activities = list(client.get_all("/athlete/activities"))
    save(BACKUP_DIR / "activities_list.json", activities)
    print(f"  {len(activities)} activities found\n")

    act_dir = BACKUP_DIR / "activities"
    streams_dir = BACKUP_DIR / "streams"
    laps_dir = BACKUP_DIR / "laps"

    for i, summary in enumerate(activities, 1):
        aid = summary["id"]
        date = summary.get("start_date_local", "")[:10]
        name = summary.get("name", "")
        print(f"  [{i}/{len(activities)}] {date}  {name}")

        if not (act_dir / f"{aid}.json").exists():
            detail = client.get(f"/activities/{aid}")
            save(act_dir / f"{aid}.json", detail)

        if not (streams_dir / f"{aid}.json").exists():
            try:
                streams = client.get(
                    f"/activities/{aid}/streams",
                    keys=STREAM_TYPES,
                    key_by_type="true",
                )
                save(streams_dir / f"{aid}.json", streams)
            except requests.HTTPError as e:
                if e.response.status_code != 404:
                    raise

        if not (laps_dir / f"{aid}.json").exists():
            try:
                laps = client.get(f"/activities/{aid}/laps")
                save(laps_dir / f"{aid}.json", laps)
            except requests.HTTPError as e:
                if e.response.status_code != 404:
                    raise


def main():
    BACKUP_DIR.mkdir(exist_ok=True)

    tokens = get_tokens()
    client = StravaClient(tokens["access_token"])

    athlete = backup_athlete(client)
    backup_gear(client, athlete)
    backup_starred_segments(client)
    backup_routes(client, athlete["id"])
    backup_activities(client)

    print(f"\nDone. Data saved to {BACKUP_DIR}/")


if __name__ == "__main__":
    main()
