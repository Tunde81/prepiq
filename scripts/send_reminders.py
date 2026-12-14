#!/usr/bin/env python3
"""PrepIQ — trigger bulk reminder emails via the admin API.

Usage: send_reminders.py weekly|assessment|check
       (check = log in only, send nothing; use it to test the credentials)

Credentials are read from the app's .env file (never hard-coded, never passed on the command line):
    PREPIQ_REMINDER_EMAIL     admin/superadmin account used by the cron job
    PREPIQ_REMINDER_PASSWORD  its password
Optional environment overrides:
    PREPIQ_ENV_FILE      path to the .env file      (default: <repo>/.env)
    PREPIQ_API_URL       backend base URL           (default: http://127.0.0.1:5010)
    PREPIQ_REMINDER_LOG  log file                   (default: <repo>/reminders.log)
Standard library only, so it runs with the host's python3.
"""
import datetime
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_FILE = os.environ.get("PREPIQ_ENV_FILE", os.path.join(REPO, ".env"))
API = os.environ.get("PREPIQ_API_URL", "http://127.0.0.1:5010").rstrip("/")
LOG = os.environ.get("PREPIQ_REMINDER_LOG", os.path.join(REPO, "reminders.log"))
TYPES = {"weekly", "assessment", "check"}


def log(msg: str) -> None:
    line = f"{datetime.datetime.now().astimezone().isoformat(timespec='seconds')} {msg}"
    with open(LOG, "a") as f:
        f.write(line + "\n")
    print(line)


def read_env(path: str) -> dict:
    """Parse KEY=VALUE lines without executing anything (unlike `source .env`)."""
    env = {}
    with open(path) as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            env[key.strip()] = value
    return env


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in TYPES:
        print(f"usage: {sys.argv[0]} {'|'.join(sorted(TYPES))}", file=sys.stderr)
        return 2
    reminder_type = sys.argv[1]

    env = read_env(ENV_FILE)
    email = env.get("PREPIQ_REMINDER_EMAIL", "")
    password = env.get("PREPIQ_REMINDER_PASSWORD", "")
    if not email or not password:
        log(f"[{reminder_type}] FAILED: PREPIQ_REMINDER_EMAIL / PREPIQ_REMINDER_PASSWORD not set in {ENV_FILE}")
        return 1

    try:
        body = urllib.parse.urlencode({"username": email, "password": password}).encode()
        with urllib.request.urlopen(urllib.request.Request(f"{API}/api/auth/login", data=body), timeout=30) as r:
            token = json.load(r).get("access_token")
        if not token:
            log(f"[{reminder_type}] FAILED: login returned no access_token")
            return 1
        if reminder_type == "check":
            log("[check] OK: login succeeded, nothing sent")
            return 0

        url = f"{API}/api/notifications/admin/send-reminders?" + urllib.parse.urlencode({"reminder_type": reminder_type})
        req = urllib.request.Request(url, data=b"", method="POST", headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=60) as r:
            result = r.read(500).decode(errors="replace")
            log(f"[{reminder_type}] OK HTTP {r.status}: {result}")
        return 0
    except urllib.error.HTTPError as e:
        log(f"[{reminder_type}] FAILED: HTTP {e.code} from {e.url.split('?')[0]}")
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        log(f"[{reminder_type}] FAILED: {type(e).__name__}: {e}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
