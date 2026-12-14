#!/usr/bin/env python3
"""One-time Strava sign-in for the kitchen display.

1. Create an API application at https://www.strava.com/settings/api
   (any name and website; set "Authorization Callback Domain" to: localhost).
2. Run:  python tools/strava_auth.py --github
   It asks for the app's Client ID and Client Secret, opens Strava in your
   browser to approve read access to your activities, and saves
   STRAVA_CLIENT_ID / STRAVA_CLIENT_SECRET / STRAVA_REFRESH_TOKEN to .env
   (and, with --github, to the repository's Actions secrets via the gh CLI).

Nothing is printed except what happened; the secrets never appear on screen.
"""
from __future__ import annotations

import argparse
import getpass
import http.server
import json
import os
import secrets
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / ".env"
PORT = 8723
REDIRECT = f"http://localhost:{PORT}/callback"


def read_env() -> dict[str, str]:
    out = {}
    if ENV.exists():
        for line in ENV.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def write_env(values: dict[str, str]) -> None:
    lines = ENV.read_text().splitlines() if ENV.exists() else []
    lines = [ln for ln in lines if ln.split("=", 1)[0].strip() not in values]
    lines += [f"{k}={v}" for k, v in values.items()]
    ENV.write_text("\n".join(lines) + "\n")


def wait_for_code(state: str) -> str:
    result: dict[str, str] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            ok = q.get("state", [""])[0] == state and "code" in q
            if ok:
                result["code"] = q["code"][0]
                result["scope"] = q.get("scope", [""])[0]
            else:
                result["error"] = q.get("error", ["no code"])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            msg = "Strava is connected. You can close this tab." if ok else "Strava sign-in didn't complete."
            self.wfile.write(f"<p style='font: 18px system-ui; margin: 3em'>{msg}</p>".encode())
            threading.Thread(target=self.server.shutdown, daemon=True).start()

        def log_message(self, *a):
            pass

    with http.server.HTTPServer(("127.0.0.1", PORT), Handler) as srv:
        srv.serve_forever()
    if "code" not in result:
        sys.exit(f"Strava sign-in failed: {result.get('error')}")
    if "activity:read" not in result.get("scope", ""):
        sys.exit("Please allow access to your activities (the 'View data about your activities' box).")
    return result["code"]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--github", action="store_true", help="also save the three values as GitHub Actions secrets")
    args = ap.parse_args()

    env = read_env()
    cid = os.environ.get("STRAVA_CLIENT_ID") or env.get("STRAVA_CLIENT_ID") or input("Strava Client ID: ").strip()
    secret = (os.environ.get("STRAVA_CLIENT_SECRET") or env.get("STRAVA_CLIENT_SECRET")
              or getpass.getpass("Strava Client Secret (hidden): ").strip())
    state = secrets.token_urlsafe(16)
    url = "https://www.strava.com/oauth/authorize?" + urllib.parse.urlencode({
        "client_id": cid, "response_type": "code", "redirect_uri": REDIRECT, "approval_prompt": "auto",
        "scope": "read,activity:read_all", "state": state})
    print("Opening Strava in your browser to approve access...")
    webbrowser.open(url)
    code = wait_for_code(state)

    body = urllib.parse.urlencode({"client_id": cid, "client_secret": secret, "code": code,
                                   "grant_type": "authorization_code"}).encode()
    with urllib.request.urlopen(urllib.request.Request("https://www.strava.com/oauth/token", data=body)) as r:
        tok = json.load(r)
    values = {"STRAVA_CLIENT_ID": cid, "STRAVA_CLIENT_SECRET": secret, "STRAVA_REFRESH_TOKEN": tok["refresh_token"]}
    write_env(values)
    who = (tok.get("athlete") or {}).get("firstname") or "your account"
    print(f"Connected to Strava as {who}; saved to .env.")
    if args.github:
        for k, v in values.items():
            subprocess.run(["gh", "secret", "set", k], input=v.encode(), cwd=ROOT, check=True)
        print("Saved as GitHub Actions secrets too. The next build will show your workouts.")


if __name__ == "__main__":
    main()
