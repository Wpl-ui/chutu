"""Run the local rule commands in isolation with synthetic data."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "skills/chutu/scripts/rules.py"
HEADER = "sample,key,condition,value\n"
ROW = "s1,bom.unit,Net wire length,mm\n"


class RulesTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.db = self.work / "data"
        self.csv = self.work / "samples.csv"

    def call(self, *args, project="demo", home=None, error=False):
        cmd = [sys.executable, "-B", "-X", "utf8", str(SCRIPT), "--project", project, *args]
        result = subprocess.run(cmd, cwd=self.work, capture_output=True, encoding="utf-8",
                                env=dict(os.environ, CHUTU_HOME=str(home or self.db)))
        self.assertEqual(result.returncode, 2 if error else 0, result.stderr)
        if error:
            self.assertFalse(result.stdout)
            return result.stderr
        return json.loads(result.stdout)

    def learn(self, body, **kwargs):
        self.csv.write_text(HEADER + body, encoding="utf-8-sig")
        return self.call("learn", str(self.csv), **kwargs)

    def test_empty_read_and_isolation(self):
        self.assertEqual(self.call("active"), [])
        self.assertFalse(self.db.exists())
        rule, = self.learn(ROW)
        self.assertEqual(self.call("active"), [])
        active = self.call("approve", rule["id"])
        self.assertEqual(self.call("active"), active)
        self.assertEqual(self.call("review", project="other"), [])
        self.assertEqual(self.call("active", home=self.work / "other"), [])
        self.call("revoke", rule["id"])
        self.assertEqual(self.call("active"), [])
        self.assertEqual(self.call("review"), [rule])

    def test_reimport_and_conflict(self):
        more = "s2,bom.unit,Net wire length,mm\n"
        rule, = self.learn(ROW + ROW + more)
        self.assertEqual(rule["count"], 2)
        self.assertEqual(rule["evidence"], {"mm": ["s1", "s2"]})
        approved = self.call("approve", rule["id"])
        self.assertEqual(self.learn(ROW), approved)
        conflict, = self.learn("s2,bom.unit,Net wire length,m\n")
        self.assertEqual(conflict["state"], "conflict")
        self.assertEqual(self.call("active"), [])
        self.assertIn("conflicting evidence", self.call("approve", conflict["id"], error=True))
        self.assertIn("evidence has changed", self.call("approve", rule["id"], error=True))
        self.assertEqual(self.learn(more), [rule])
        self.assertEqual(self.call("active"), [])

    def test_atomic_validation_and_scope(self):
        self.call("review", project="../demo", error=True)
        self.call("review", home=SCRIPT.parent, error=True)
        self.learn(ROW + "s1,bom.unit,Net wire length,m\n", error=True)
        self.assertFalse(self.db.exists())
        before = self.learn(ROW)
        self.learn("s2,bom.unit,Net wire length,m\nbad,row\n", error=True)
        self.assertEqual(self.call("review"), before)

    def test_conditions_and_literal_input(self):
        first, = self.learn(ROW)
        active = self.call("approve", first["id"])
        self.learn('s2,bom.unit,Reel stock,"Literal text,data only"\n')
        self.assertEqual(len(self.call("review")), 2)
        self.assertEqual(self.call("active"), active)
        self.learn("s3,bom.unit,Net wire length,mm\n")
        self.assertEqual(self.call("active"), [])


if __name__ == "__main__":
    unittest.main()
