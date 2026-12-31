"""Exercise installation in temporary profiles. No network, CAD or real client is used."""

import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import installer as i

CODEX = '# keep me\nmodel = "x"\n\n[mcp_servers.other]\ncommand = "other"\n\n[tui]\ntheme = "dark"\n'
CLAUDE = '{"numStartups": 3, "mcpServers": {"other": {"command": "other"}}, "note": "a // b"}'
CURSOR = '{\n  // comment\n  "mcpServers": {\n    "other": {"command": "x",},\n  },\n}\n'


class InstallerTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.profile = Path(temp.name).resolve() / "User \u96f6"
        self.home = self.profile / "AppData/Local/Chutu"
        self.configs = {"codex": self.profile / ".codex/config.toml",
                        "claude-code": self.profile / ".claude.json",
                        "cursor": self.profile / ".cursor/mcp.json"}
        for client, body in zip(self.configs, (CODEX, CLAUDE, CURSOR)):
            self.configs[client].parent.mkdir(parents=True, exist_ok=True)
            self.configs[client].write_bytes(body.encode())
        clean = {k: v for k, v in os.environ.items()
                 if k not in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "CHUTU_HOME")}
        patch = mock.patch.dict(os.environ, clean, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.skill = self.profile / ".agents/skills/chutu"

    def run_mode(self, mode="install", clients=i.CLIENTS, verify=lambda entry: None):
        with contextlib.redirect_stdout(io.StringIO()):
            return i.install(self.home, self.profile, list(clients), mode, verify)

    def files(self):
        return {str(p.relative_to(self.profile)): p.read_bytes()
                for p in self.profile.rglob("*") if p.is_file()}

    def entry(self, client):
        text = self.configs[client].read_text("utf-8")
        if client == "codex":
            return tomllib.loads(text)["mcp_servers"][i.SERVER]
        return json.loads(i.json_clean(text))["mcpServers"][i.SERVER]

    def refuses(self, message, *args, **kwargs):
        before = self.files()
        with self.assertRaisesRegex(i.Refuse, message):
            self.run_mode(*args, **kwargs)
        self.assertEqual(self.files(), before)

    def test_install_repeat_check_and_uninstall(self):
        self.run_mode()
        for client in i.CLIENTS:
            self.assertEqual(self.entry(client)["command"], sys.executable)
        self.assertIn("# keep me", self.configs["codex"].read_text())
        self.assertIn("// comment", self.configs["cursor"].read_text())
        self.assertTrue((self.skill / "SKILL.md").is_file())
        installed = self.files()
        self.run_mode()
        self.run_mode("check")
        self.assertEqual(self.files(), installed)
        rules = self.profile / ".chutu/rules-demo.sqlite3"
        rules.parent.mkdir()
        rules.write_bytes(b"user data")
        self.run_mode("uninstall")
        self.assertEqual(rules.read_bytes(), b"user data")
        self.assertFalse((self.skill / "SKILL.md").exists())
        self.assertEqual(tomllib.loads(self.configs["codex"].read_text()), tomllib.loads(CODEX))
        for client, body in (("claude-code", CLAUDE), ("cursor", CURSOR)):
            self.assertEqual(json.loads(i.json_clean(self.configs[client].read_text())),
                             json.loads(i.json_clean(body)))

    def test_shared_skill_stays_until_last_client(self):
        self.run_mode()
        self.run_mode("uninstall", ["codex"])
        self.assertTrue((self.skill / "SKILL.md").is_file())
        self.run_mode("uninstall", ["cursor"])
        self.assertFalse((self.skill / "SKILL.md").exists())
        self.run_mode("check", ["claude-code"])

    def test_missing_configs_and_encodings(self):
        self.configs["codex"].unlink()
        self.configs["cursor"].write_bytes(b'\xef\xbb\xbf{"a": 1}\r\n')
        self.run_mode()
        self.assertTrue(self.configs["cursor"].read_bytes().startswith(b"\xef\xbb\xbf"))
        self.assertEqual(self.entry("codex")["startup_timeout_sec"], 30)
        self.run_mode("uninstall")
        self.assertEqual(json.loads(self.configs["cursor"].read_text("utf-8-sig"))["a"], 1)

    def test_split_toml_server_tables(self):
        self.configs["codex"].write_text('[mcp_servers.a]\ncommand = "a"\n[tui]\nx = 1\n[mcp_servers.b]\ncommand = "b"\n')
        before = tomllib.loads(self.configs["codex"].read_text())
        self.run_mode()
        self.run_mode("uninstall")
        self.assertEqual(tomllib.loads(self.configs["codex"].read_text()), before)

    def test_failed_verification_restores_every_file(self):
        before = self.files()

        def fail(entry):
            self.assertNotEqual(self.files(), before)
            raise TimeoutError
        with self.assertRaises(TimeoutError):
            self.run_mode(verify=fail)
        self.assertEqual(self.files(), before)

    def test_concurrent_edits_are_not_overwritten(self):
        changes = i.Changes()
        first, second = self.profile / "first", self.profile / "second"
        first.write_bytes(b"1")
        second.write_bytes(b"1")
        changes.add(first, b"2")
        changes.add(second, b"2")
        second.write_bytes(b"client update")
        with self.assertRaisesRegex(i.Refuse, "changed during setup"):
            changes.apply(lambda: None)
        self.assertEqual((first.read_bytes(), second.read_bytes()), (b"1", b"client update"))

    def test_rollback_reports_files_changed_by_others(self):
        target = self.configs["codex"]

        def interfere(entry):
            target.write_bytes(b"client update")
            raise TimeoutError
        with self.assertRaisesRegex(i.Refuse, "Manual review needed for: config.toml"):
            self.run_mode(verify=interfere)
        self.assertEqual(target.read_bytes(), b"client update")
        self.assertEqual(self.configs["claude-code"].read_text(), CLAUDE)

    def test_refuses_custom_skill(self):
        self.skill.mkdir(parents=True)
        (self.skill / "SKILL.md").write_text("mine")
        self.refuses("Another chutu skill exists")
        (self.skill / "notes.md").write_text("mine")
        self.refuses("custom files")

    def test_refuses_unmanaged_server_and_edited_entry(self):
        self.configs["cursor"].write_text('{"mcpServers": {"chutu_cad": {"command": "mine"}}}')
        self.refuses("not managed or were edited")
        self.configs["cursor"].write_text(CURSOR)
        self.run_mode()
        text = self.configs["claude-code"].read_text("utf-8")
        self.configs["claude-code"].write_text(text.replace('"stdio"', '"other"'), "utf-8")
        self.refuses("not managed or were edited", "uninstall")

    def test_refuses_customized_installed_skill(self):
        self.run_mode()
        (self.skill / "SKILL.md").write_text("customized")
        self.refuses("customized")
        self.refuses("customized", "uninstall")

    def test_refuses_invalid_inputs(self):
        self.refuses("Specify --agents", clients=["unknown"])
        self.refuses("not managed", "uninstall", ["codex"])
        self.configs["claude-code"].write_text('{"a": 1, "a": 2}')
        self.refuses("Duplicate JSON keys")
        self.configs["claude-code"].write_text("[]")
        self.refuses("JSON object")

    def test_previous_skill_is_restored(self):
        old = {n: b"old " + n.encode() for n in i.SKILL_FILES}
        for name, body in old.items():
            (self.skill / name).parent.mkdir(parents=True, exist_ok=True)
            (self.skill / name).write_bytes(body)
        with mock.patch.object(i, "PREVIOUS", i.digest(old)):
            self.run_mode()
            self.assertNotEqual((self.skill / "SKILL.md").read_bytes(), old["SKILL.md"])
            self.run_mode("uninstall")
        self.assertEqual({n: (self.skill / n).read_bytes() for n in old}, old)

    def test_linked_skill_is_refused(self):
        real = self.profile / "elsewhere"
        real.mkdir()
        self.skill.parent.mkdir(parents=True)
        subprocess.run(["cmd", "/c", "mklink", "/J", str(self.skill), str(real)], check=True, capture_output=True)
        with self.assertRaisesRegex(i.Refuse, "linked chutu skill"):
            self.run_mode()
        self.assertEqual(list(real.iterdir()), [])

    def test_custom_data_folder_is_recorded(self):
        os.environ["CHUTU_HOME"] = "relative"
        self.refuses("absolute")
        os.environ["CHUTU_HOME"] = str(self.profile / "private")
        self.run_mode()
        del os.environ["CHUTU_HOME"]
        self.run_mode("check")
        self.run_mode()
        for client in i.CLIENTS:
            self.assertEqual(self.entry(client)["env"], {"CHUTU_HOME": str(self.profile / "private")})
        self.run_mode("uninstall")

    def test_custom_client_folders(self):
        os.environ["CODEX_HOME"] = str(self.profile / "c")
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.profile / "d")
        self.run_mode(clients=["codex", "claude-code"])
        self.assertTrue((self.profile / "c/config.toml").is_file())
        self.assertTrue((self.profile / "d/.claude.json").is_file())
        self.assertTrue((self.profile / "d/skills/chutu/SKILL.md").is_file())
        self.assertEqual(self.configs["codex"].read_text(), CODEX)


@unittest.skipUnless(os.name == "nt" and shutil.which("node"), "Needs Node.js on Windows")
class LauncherTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.local = Path(temp.name)
        self.lock = self.local / "Chutu/install.lock"

    def launch(self, *args):
        return subprocess.run(["node", str(ROOT / "bin/install.cjs"), *args], capture_output=True,
                              encoding="utf-8", env=dict(os.environ, LOCALAPPDATA=str(self.local)))

    def test_running_setup_is_respected(self):
        self.lock.parent.mkdir()
        self.lock.write_text(str(os.getpid()))
        result = self.launch("--all")
        self.assertEqual(result.returncode, 1)
        self.assertIn("may be running", result.stderr)
        self.assertEqual(self.lock.read_text(), str(os.getpid()))

    def test_check_without_installation_writes_nothing(self):
        for mode in ("--check", "--uninstall"):
            result = self.launch(mode)
            self.assertEqual(result.returncode, 1)
            self.assertIn("No matching runtime", result.stderr)
        self.assertEqual(list(self.local.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
