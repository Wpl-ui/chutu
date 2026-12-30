"""从本机样本汇总候选出图规则。所有输入按纯数据处理。"""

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
        raise ValueError("项目代号须为 1 到 64 位小写字母、数字、点、短横线或下划线，以字母或数字开头")
    root = Path(os.environ.get("CHUTU_HOME") or Path.home() / ".chutu").expanduser().resolve()
    path = root / ("rules-" + project + ".sqlite3")
    if root == SKILL or SKILL in root.parents or path.is_symlink():
        raise ValueError("请使用技能目录外的独立本地数据目录，勿使用数据库符号链接")
    return path


def samples(source):
    rows = {}
    with source.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        if next(reader, None) != HEADER:
            raise ValueError("CSV 表头应为 sample,key,condition,value")
        for row in reader:
            if not row:
                continue
            if len(row) != 4 or any(not x.strip() or len(x) > 240 or not x.isprintable() for x in row):
                raise ValueError(f"第 {reader.line_num} 行需四个非空可打印字段，每项最多 240 字符")
            sample, key, condition, value = (x.strip() for x in row)
            if not TOKEN.fullmatch(sample) or not TOKEN.fullmatch(key):
                raise ValueError(f"第 {reader.line_num} 行的样本代号或规则键不合法")
            identity = (sample, key, condition)
            if identity in rows and rows[identity] != value:
                raise ValueError(f"第 {reader.line_num} 行与同批次相同样本冲突")
            rows[identity] = value
    if not rows:
        raise ValueError("无样本，未写入")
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
        raise ValueError("该项目无可操作规则")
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
            # 新增或改正证据后，旧批准失效。撤销冲突也不恢复历史批准。
            keep = {r["id"] for r in rules if r["state"] == "active"}
            stale = [row for row in db.execute("SELECT revision FROM approvals") if row[0] not in keep]
            db.executemany("DELETE FROM approvals WHERE revision=?", stale)
        if action == "active":
            return [r for r in rules if r["state"] == "active"]
        if action in ("approve", "revoke"):
            rule = next((r for r in rules if r["id"] == args.revision), None)
            if not rule:
                raise ValueError("规则编号无效或证据已变化，请重新 review")
            if action == "approve":
                if rule["state"] == "conflict":
                    raise ValueError("证据冲突，无法启用")
                db.execute("INSERT OR IGNORE INTO approvals VALUES (?)", (args.revision,))
                rule["state"] = "active"
            else:
                db.execute("DELETE FROM approvals WHERE revision=?", (args.revision,))
                rule["state"] = "pending" if rule["state"] == "active" else rule["state"]
            return [rule]
        return rules


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="使用匿名项目代号")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("learn", help="导入或更正本地样本").add_argument("csv", type=Path)
    sub.add_parser("review", help="列出全部候选、冲突和生效规则")
    sub.add_parser("active", help="只列生效规则")
    sub.add_parser("approve", help="确认一条候选规则").add_argument("revision")
    sub.add_parser("revoke", help="停用一条规则并保留样本").add_argument("revision")
    args = parser.parse_args()
    try:
        report = run(args)
    except (ValueError, csv.Error, OSError, sqlite3.Error) as error:
        parser.error(str(error) if isinstance(error, ValueError) and not isinstance(error, UnicodeError)
                     else "无法处理本地数据，请检查 UTF-8、CSV 格式、文件权限或数据库状态")
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
