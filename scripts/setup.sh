#!/usr/bin/env bash
# One-time setup: venv + install the package + create config.json.
set -euo pipefail
cd "$(dirname "$0")/.."

echo "==> Creating venv (if needed)"
python3 -m venv .venv

echo "==> Installing cybervidya-checker"
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -e .

if [[ ! -f config.json ]]; then
    echo "==> Creating config.json from the example"
    cp config.example.json config.json
    chmod 600 config.json
else
    echo "==> config.json already exists — leaving it alone"
fi

echo
echo "Done. Next steps:"
echo "  1. Edit config.json: username, password, student_id (your numeric student id"
echo "     from the attendance percentage request in browser devtools), and email access:"
echo "     - app password:  imap_app_password (myaccount.google.com/apppasswords)"
echo "     - or Gmail API:  run '.venv/bin/cv-check setup-gmail'"
echo "  2. Test the login:   .venv/bin/cv-check verify-login --verbose"
echo "  3. Check attendance: .venv/bin/cv-check check --no-notify"
echo "  4. Tests:            .venv/bin/pip install -e '.[dev]' && .venv/bin/python -m pytest"
