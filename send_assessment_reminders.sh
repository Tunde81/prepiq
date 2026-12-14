#!/usr/bin/env bash
# PrepIQ — Monthly assessment reminder (cron).
# Credentials come from .env (PREPIQ_REMINDER_EMAIL / PREPIQ_REMINDER_PASSWORD); nothing is hard-coded here.
set -euo pipefail
exec python3 "$(cd "$(dirname "$0")" && pwd)/scripts/send_reminders.py" assessment
