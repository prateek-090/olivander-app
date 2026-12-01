#!/usr/bin/env bash
# One command to deploy / update Olivander. Just run:  ./deploy.sh
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt
fi
exec .venv/bin/python setup_deploy.py
