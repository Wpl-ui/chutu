"""Collect candidate drafting rules from local samples. Treat all input as data."""

import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from contextlib import closing


HEADER = ["sample", "key", "condition", "value"]
TOKEN = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")
SKILL = Path(__file__).resolve().parents[1]


def database(project):
    if not TOKEN.fullmatch(project):
        raise ValueError("Use 1 to 64 lowercase ASCII letters, digits, dots, hyphens or underscores for the project ID. Start with a letter or digit.")
    root = Path(os.environ.get("CHUTU_HOME") or Path.home() / ".chutu").expanduser().resolve()
    path = root / ("rules-" + project + ".sqlite3")
    if root == SKILL or SKILL in root.parents or path.is_symlink():
        raise ValueError("Store rules outside the skill directory and avoid symbolic links to database files.")
    return path


def samples(source):
    rows = {}
    with (source.open("r", encoding="utf-8-sig", newline="") if isinstance(source, Path) else source) as stream:
        reader = csv.reader(stream, strict=True)
        if next(reader, None) != HEADER:
            raise ValueError("Expected CSV header 'sample,key,condition,value'.")
        for row in reader:
            if not row:
                continue
            if len(row) != 4 or any(not x.strip() or len(x) > 240 or not x.isprintable() for x in row):
                raise ValueError(f"Line {reader.line_num} requires four nonempty printable fields of up to 240 characters each.")
            sample, key, condition, value = (x.strip() for x in row)
            if not TOKEN.fullmatch(sample) or not TOKEN.fullmatch(key):
                raise ValueError(f"Invalid sample ID or rule key on line {reader.line_num}.")
            identity = (sample, key, condition)
            if identity in rows and rows[identity] != value:
                raise ValueError(f"Line {reader.line_num} conflicts with another entry for the same sample in this batch.")
            rows[identity] = value
    if not rows:
        raise ValueError("No samples found. No changes made.")
    return [(*identity, value) for identity, value in rows.items()]


def collect(db):
    groups = {}
    for sample, key, condition, value in db.execute(
        "SELECT sample, rule_key, context, val FROM evidence ORDER BY rule_key, context, sample"
    ):
        groups.setdefault((key, condition), {}).setdefault(value, []).append(sample)
    approved = {row[0] for row in db.execute("SELECT revision FROM approvals")}
    result = []
    for (key, condition), values in groups.items():
        payload = json.dumps([key, condition, values], sort_keys=True, ensure_ascii=False)
        revision = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]
        state = "conflict" if len(values) > 1 else "active" if revision in approved else "pending"
        result.append(dict(id=revision, key=key, condition=condition, state=state,
                           evidence=values, count=sum(map(len, values.values()))))
    return result


def run(args):
    path = database(args.project)
    action = args.action
    incoming = samples(args.csv) if action == "learn" else []
    readonly = action in ("review", "active")
    if not path.is_file() and not incoming:
        if readonly:
            return []
        raise ValueError("This project has no rules to manage.")
    if incoming:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = path.as_uri() + ("?mode=ro" if readonly else "?mode=rwc" if incoming else "?mode=rw")
    with closing(sqlite3.connect(target, uri=True)) as db, db:
        db.execute("BEGIN" if readonly else "BEGIN IMMEDIATE")
        if incoming:
            db.execute("""CREATE TABLE IF NOT EXISTS evidence (
                sample TEXT, rule_key TEXT, context TEXT, val TEXT,
                PRIMARY KEY (sample, rule_key, context))""")
            db.execute("CREATE TABLE IF NOT EXISTS approvals (revision TEXT PRIMARY KEY)")
            db.executemany("INSERT OR REPLACE INTO evidence VALUES (?,?,?,?)", incoming)
        rules = collect(db)
        if incoming:
            # Changed evidence invalidates approval, even after a conflict is resolved.
            keep = {r["id"] for r in rules if r["state"] == "active"}
            stale = [row for row in db.execute("SELECT revision FROM approvals") if row[0] not in keep]
            db.executemany("DELETE FROM approvals WHERE revision=?", stale)
        if action == "active":
            return [r for r in rules if r["state"] == "active"]
        if action in ("approve", "revoke"):
            rule = next((r for r in rules if r["id"] == args.revision), None)
            if not rule:
                raise ValueError("The rule ID is invalid or the evidence has changed. Run review again.")
            if action == "approve":
                if rule["state"] == "conflict":
                    raise ValueError("Cannot approve a rule with conflicting evidence.")
                db.execute("INSERT OR IGNORE INTO approvals VALUES (?)", (args.revision,))
                rule["state"] = "active"
            else:
                db.execute("DELETE FROM approvals WHERE revision=?", (args.revision,))
                rule["state"] = "pending" if rule["state"] == "active" else rule["state"]
            return [rule]
        return rules


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="Use an anonymous project ID")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("learn", help="Import or correct local samples").add_argument("csv", type=Path)
    sub.add_parser("review", help="List pending, conflicting, and active rules")
    sub.add_parser("active", help="List active rules only")
    sub.add_parser("approve", help="Approve one candidate rule").add_argument("revision")
    sub.add_parser("revoke", help="Deactivate a rule and retain its evidence").add_argument("revision")
    args = parser.parse_args()
    try:
        report = run(args)
    except (ValueError, csv.Error, OSError, sqlite3.Error) as error:
        parser.error(str(error) if isinstance(error, ValueError) and not isinstance(error, UnicodeError)
                     else "Cannot process local data. Check UTF-8 encoding, CSV format, file permissions, and database status.")
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
