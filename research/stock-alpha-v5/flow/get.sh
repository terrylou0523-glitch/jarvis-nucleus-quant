#!/usr/bin/env bash
# Serial downloads and local compaction keep peak disk and request rates low.
set -eu
: "${SEC_USER_AGENT:?Set SEC_USER_AGENT to your application name and a valid contact email}"
python3 process.py
python3 crosswalk.py
python3 panel.py "${1:?Pass the ticker universe CSV as argument}"
