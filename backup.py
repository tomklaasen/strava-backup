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
HEALTHCHECK_URL = os.environ.get("HEALTHCHECK_URL", "")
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


def _is_inactive_app(resp):
    """True if a 403 body reports the API application itself as Inactive."""
    try:
        errors = resp.json().get("errors", [])
    except ValueError:
        return False
    return any(e.get("field") == "Status" and e.get("code") == "Inactive" for e in errors)


class StravaClient:
    def __init__(self, access_token):
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {access_token}"

    def get(self, path, **params):
        transient_retries = 0
        while True:
            time.sleep(REQUEST_DELAY)
            resp = self.session.get(f"{API_BASE}{path}", params=params or None)

            if resp.status_code == 429:
                print("  Rate limited — exiting; cron will resume in the next window.")
                raise SystemExit(0)

            if resp.status_code == 403 and _is_inactive_app(resp):
                raise SystemExit(
                    "  Your Strava API application is Inactive, so all requests are refused.\n"
                    "  Since 2026-06-30, Standard-tier API access requires the app owner to hold\n"
                    "  an active Strava subscription. Check and reactivate the app at:\n"
                    "    https://www.strava.com/settings/api\n"
                    "  Once it's Active again, rerun this script — your saved tokens still work."
                )

            if 500 <= resp.status_code < 600 and transient_retries < 5:
                wait = 2 ** transient_retries * 10
                print(f"  HTTP {resp.status_code} — retrying in {wait}s...")
                time.sleep(wait)
                transient_retries += 1
                continue

            if not resp.ok:
                # Surface the body — a Strava JSON 403 means a scope/auth problem
                # (re-authorize), while an HTML/CloudFront 403 is infra-level and
                # usually transient (retry from a different IP or later).
                print(f"  HTTP {resp.status_code} for {path}")
                print(f"  Content-Type: {resp.headers.get('Content-Type', '?')}")
                print(f"  Body: {resp.text[:500]}")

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


ACTIVITIES_LIST_TTL = 12 * 3600


def backup_activities(client):
    list_path = BACKUP_DIR / "activities_list.json"
    if list_path.exists() and time.time() - list_path.stat().st_mtime < ACTIVITIES_LIST_TTL:
        activities = json.loads(list_path.read_text())
        print(f"Activities list (cached, {len(activities)} activities)")
    else:
        print("Activities list...")
        activities = list(client.get_all("/athlete/activities"))
        save(list_path, activities)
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


def healthcheck(suffix=""):
    if not HEALTHCHECK_URL:
        return
    try:
        requests.get(f"{HEALTHCHECK_URL}{suffix}", timeout=10)
    except requests.RequestException:
        pass


def main():
    BACKUP_DIR.mkdir(exist_ok=True)
    healthcheck("/start")
    try:
        tokens = get_tokens()
        client = StravaClient(tokens["access_token"])

        athlete = backup_athlete(client)
        backup_gear(client, athlete)
        backup_starred_segments(client)
        backup_routes(client, athlete["id"])
        backup_activities(client)
        print(f"\nDone. Data saved to {BACKUP_DIR}/")
    except SystemExit as e:
        healthcheck() if e.code == 0 else healthcheck("/fail")
        raise
    except Exception:
        healthcheck("/fail")
        raise
    healthcheck()


if __name__ == "__main__":
    main()
