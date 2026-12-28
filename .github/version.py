"""Validate a release or prepare the next dated version. No network access."""
import argparse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
VERSION = ROOT / "VERSION"
LOG = ROOT / "CHANGELOG.md"


def parse(value):
    if not re.fullmatch(r"\d{4}\.\d{2}\.\d{2}\.[1-9]\d*", value):
        raise ValueError(f"Expected YYYY.MM.DD.N, got {value!r}")
    year, month, day, n = map(int, value.split("."))
    return date(year, month, day), n


def validate(version, text):
    entries = re.split(r"^## +", text, flags=re.M)[1:]
    keys = []
    for entry in entries:
        heading, _, notes = entry.partition("\n")
        keys.append(parse(heading.strip()))
        if not re.search(r"^- +\S", notes, re.M):
            raise ValueError(f"Missing release notes for {heading}")
    if not keys or keys[0] != parse(version):
        raise ValueError("VERSION must match the first CHANGELOG.md entry")
    if keys != sorted(set(keys), reverse=True):
        raise ValueError("Versions must be unique, newest first")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    group = cli.add_mutually_exclusive_group()
    group.add_argument("--bump", metavar="NOTE", help="Start a dated release with one note")
    group.add_argument("--tag", action="store_true", help="Create an annotated local tag on clean main")
    args = cli.parse_args()
    value = VERSION.read_text(encoding="utf-8").strip()
    text = LOG.read_text(encoding="utf-8")
    validate(value, text)
    if args.bump is not None:
        note = args.bump.strip()
        if not note or len(note.splitlines()) != 1:
            cli.error("Provide one non-empty line of release notes")
        last, n = parse(value)
        today = datetime.now(timezone(timedelta(hours=8))).date()
        if today < last:
            cli.error("Release date would move backwards")
        value = f"{today:%Y.%m.%d}.{n + 1 if today == last else 1}"
        start = re.search(r"^## +", text, re.M).start()
        text = text[:start] + f"## {value}\n\n- {note}\n\n" + text[start:]
        validate(value, text)
        LOG.write_text(text, encoding="utf-8")
        VERSION.write_text(value + "\n", encoding="utf-8")
    if args.tag:
        def git(*cmd):
            return subprocess.check_output(["git", *cmd], cwd=ROOT, text=True).strip()
        if git("branch", "--show-current") != "main" or git("status", "--porcelain"):
            cli.error("Tag only from a clean main branch")
        git("tag", "-a", "v" + value, "-m", "Release " + value)
    print("v" + value)


if __name__ == "__main__":
    main()
