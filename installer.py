"""Per-user installation. No elevated rights, shell profiles or system PATH changes."""

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

import tomlkit
from tomlkit.exceptions import ParseError

SOURCE = Path(__file__).resolve().parent
CLIENTS = ("codex", "claude-code", "cursor")
SERVER = "chutu_cad"
PREVIOUS = "c5ff3f1323e2eb3c2d600217f799a7cb6b7c6e3fa1cf4da3d70a14a3105f1d3c"
SKILL_FILES = ("SKILL.md", "agents/openai.yaml", "references/learning.md", "scripts/rules.py")
BRIDGE = ("__init__.py", "start.py", "service.py", "geometry.py", "driver.py", "overlay.py")
REQUIRED = {"cad_status", "cad_start", "cad_new", "cad_open_copy", "cad_draw", "cad_edit",
            "cad_harness", "cad_table", "cad_entities", "cad_zoom", "cad_save_as",
            "cad_close", "cad_pointers", "cad_plot_pdf", "rules_learn", "rules_review", "rules_decide"}


class Refuse(Exception):
    pass


def digest(data):
    return hashlib.sha256(b"".join(
        name.encode() + b"\0" + hashlib.sha256(data[name].replace(b"\r\n", b"\n")).digest()
        for name in sorted(data))).hexdigest()


def paths(profile):
    codex = Path(os.environ.get("CODEX_HOME") or profile / ".codex")
    custom = os.environ.get("CLAUDE_CONFIG_DIR")
    claude = Path(custom or profile / ".claude")
    cursor = profile / ".cursor"
    shared = profile / ".agents" / "skills" / "chutu"
    return {
        "codex": (codex / "config.toml", shared),
        "claude-code": ((claude if custom else profile) / ".claude.json", claude / "skills" / "chutu"),
        "cursor": (cursor / "mcp.json", shared),
    }


def detect(places):
    present = []
    for client, (config, skill) in places.items():
        directory = skill.parent.parent if client == "claude-code" else config.parent
        if config.is_file() or directory.is_dir() or shutil.which("claude" if client == "claude-code" else client):
            present.append(client)
    return present


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Refuse("Duplicate JSON keys. Inspect the client configuration before installing.")
        result[key] = value
    return result


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def json_object(data):
    obj = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique)
    if not isinstance(obj, dict):
        raise Refuse("Expected a JSON object in client configuration.")
    return obj


def json_clean(raw):
    # Preserve byte positions in JSON with comments by replacing comments with spaces.
    def mask(m):
        value = m[0]
        if value.startswith('"'):
            return value
        return re.sub(r"[^\r\n]", " ", value)
    plain = re.sub(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*[\s\S]*?\*/', mask, raw)
    return re.sub(r'"(?:\\.|[^"\\])*"|,(?=\s*[\]}])', mask, plain)


def field(plain, offset, name):
    decoder = json.JSONDecoder()
    i = plain.index("{", offset) + 1
    while True:
        i = re.compile(r"\s*").match(plain, i).end()
        if plain[i] == "}":
            return None
        start = i
        key, i = decoder.raw_decode(plain, i)
        i = re.compile(r"\s*:\s*").match(plain, i).end()
        value_at = i
        _, i = decoder.raw_decode(plain, i)
        if key == name:
            return start, value_at, i
        i = re.compile(r"\s*").match(plain, i).end()
        if plain[i] == "}":
            return None
        i += 1


def splice_json(raw, obj, entry):
    plain = json_clean(raw)
    group = field(plain, 0, "mcpServers")
    at = group[1] if group else plain.index("{")
    part = field(plain, at, SERVER) if group else None
    if part and entry is None:
        a, _, b = part
        comma = re.match(r"\s*,", plain[b:])
        if comma:
            b += comma.end()
        elif plain[:a].rstrip().endswith(","):
            a = plain[:a].rindex(",")
        elif re.match(r"\s*,", raw[b:]):
            b += re.match(r"\s*,", raw[b:]).end()
        return raw[:a] + raw[b:]
    block = json.dumps(entry, ensure_ascii=False)
    if part:
        return raw[:part[1]] + block + raw[part[2]:]
    content = '"chutu_cad": ' + block
    if not group:
        content = '"mcpServers": {' + content + "}"
    comma = "," if (obj["mcpServers"] if group else obj) else ""
    return raw[:at+1] + "\n  " + content + comma + "\n" + raw[at+1:]


def configuration(client, raw, entry, previous):
    toml = client == "codex"
    text = raw.decode("utf-8-sig") if raw else ("" if toml else "{}")
    group = "mcp_servers" if toml else "mcpServers"
    obj = tomlkit.parse(text) if toml else json_object(json_clean(text).encode())
    servers = obj.get(group, {})
    if not isinstance(servers, dict):
        raise Refuse(f"Invalid {group} configuration for {client}.")
    if SERVER in servers and servers[SERVER] != previous:
        raise Refuse(f"Existing {SERVER} settings in {client} are not managed or were edited. Kept unchanged.")
    if SERVER not in servers and previous is not None:
        raise Refuse(f"Managed {client} entry is missing. Check the current config directory.")
    if entry == previous:
        return raw
    if toml:
        if entry is None:
            del obj[group][SERVER]
            if not obj[group]:
                del obj[group]
        else:
            if group not in obj:
                obj[group] = tomlkit.table()
            obj[group][SERVER] = entry
        changed = tomlkit.dumps(obj)
        checked = tomlkit.parse(changed).unwrap()
        expected = tomlkit.parse(text).unwrap()
        if entry is None:
            del expected[group][SERVER]
            if not expected[group]:
                del expected[group]
        else:
            expected.setdefault(group, {})[SERVER] = entry
        if expected != checked:
            raise Refuse(f"Unexpected change to {client} settings.")
    else:
        changed = splice_json(text, obj, entry)
        checked = json_object(json_clean(changed).encode())
        expected = obj.setdefault(group, {})
        if entry is None:
            expected.pop(SERVER)
        else:
            expected[SERVER] = entry
        if obj != checked:
            raise Refuse(f"Unexpected change to {client} settings.")
    if checked.get(group, {}).get(SERVER) != entry:
        raise Refuse(f"Could not verify the new {client} configuration.")
    return (b"\xef\xbb\xbf" if raw and raw.startswith(b"\xef\xbb\xbf") else b"") + changed.encode()


def read(path):
    if not path.is_absolute() or path.is_junction() or path.is_symlink():
        raise Refuse(f"Expected an ordinary file: {path.name}.")
    return path.read_bytes() if path.exists() else None


def replace(path, expected, data):
    if read(path) != expected:
        raise Refuse(f"{path.name} changed during setup. Close the client and try again.")
    if data is None:
        path.unlink()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(data)
            f.close()
            if read(path) != expected:
                raise Refuse(f"Concurrent update to {path.name}.")
            if expected is None:
                temp.rename(path)
            else:
                os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


class Changes:
    def __init__(self):
        self.entries = {}

    def add(self, path, data):
        old = read(path)
        if path in self.entries and self.entries[path] != (old, data):
            raise Refuse("Conflicting installation targets.")
        if old != data:
            self.entries[path] = old, data

    def apply(self, check):
        done = []
        try:
            for path, (old, data) in self.entries.items():
                replace(path, old, data)
                done.append((path, old, data))
            return check()
        except BaseException as exc:
            failed = []
            for path, old, data in reversed(done):
                try:
                    replace(path, data, old)
                except (OSError, Refuse):
                    failed.append(path.name)
            if failed:
                raise Refuse("Manual review needed for: " + ", ".join(failed)) from exc
            raise


def skill_snapshot(target):
    if target.is_symlink() or target.is_junction():
        raise Refuse("A linked chutu skill already exists. Keep the custom skill or use a clean profile.")
    if not target.exists():
        return {}
    if not target.is_dir():
        raise Refuse("The skill destination is not a folder.")
    collected = {}
    for f in target.rglob("*"):
        if f.is_junction() or f.is_symlink():
            raise Refuse("Linked content in the existing skill. No changes made.")
        if f.is_file():
            name = f.relative_to(target).as_posix()
            if name not in SKILL_FILES:
                raise Refuse("The chutu skill has custom files. Kept unchanged.")
            collected[name] = f.read_bytes()
    return collected


async def probe(entry):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    process = StdioServerParameters(command=entry["command"], args=entry["args"], env=entry.get("env"))
    async with asyncio.timeout(40):
        async with stdio_client(process) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                await client.initialize()
                names = {t.name for t in (await client.list_tools()).tools}
                if not REQUIRED.issubset(names):
                    raise Refuse("MCP tool discovery failed.")
                response = await client.call_tool("cad_status", {})
                if response.isError or not isinstance(response.structuredContent, dict):
                    raise Refuse("MCP connection check failed.")
                return len(names), response.structuredContent


def install(home, profile, selected, mode, verify):
    places = paths(profile)
    manifest = home / "installed.json"
    state = json_object(read(manifest) or b'{"clients":{},"skills":{}}')
    clients = state["clients"]
    skills = state["skills"]
    if not selected:
        selected = detect(places) if mode == "install" else list(clients)
    if not selected and mode == "install":
        print("No supported client detected. Preparing a generic MCP profile.")
        selected = ["generic"]
    if not selected or any(c not in (*CLIENTS, "generic") for c in selected):
        raise Refuse("Specify --agents codex,claude-code,cursor or --agents generic.")
    if mode != "install" and any(c not in clients for c in selected):
        raise Refuse("The requested client is not managed by this installation.")
    changes = Changes()
    skill = {n: (SOURCE / "skills/chutu" / n).read_bytes() for n in SKILL_FILES}
    files = {"bridge/" + n: (SOURCE / "bridge" / n).read_bytes() for n in BRIDGE}
    files.update({"skills/chutu/" + n: b for n, b in skill.items()})
    release = home / "versions" / digest(files)[:20]
    app = {"command": sys.executable, "args": ["-I", "-B", "-u", str(release / "bridge/start.py")]}
    # Clients may not forward variables, so record a custom data folder in the server entry.
    known = next((clients[c]["entry"]["env"] for c in selected if "env" in clients.get(c, {}).get("entry", {})), None)
    custom = os.environ.get("CHUTU_HOME") if mode == "install" else None
    if custom and not Path(custom).is_absolute():
        raise Refuse("CHUTU_HOME must be an absolute private directory.")
    if custom or known:
        app["env"] = {"CHUTU_HOME": custom} if custom else dict(known)
    if mode != "uninstall":
        for name, binary in files.items():
            actual = read(release / name)
            if actual is None and mode == "install":
                changes.add(release / name, binary)
            elif actual != binary:
                raise Refuse("Release files differ. Check this version of the installer.")
    places["generic"] = (home / "mcp.json", home / "skills/chutu")
    touched = set()
    for client in selected:
        config, dest = places[client]
        if not config.is_absolute() or not dest.is_absolute():
            raise Refuse("Use absolute configuration directories.")
        if client == "claude-code" and (dest.is_symlink() or dest.is_junction()):
            if dest.resolve() == places["codex"][1].resolve():
                dest = places["codex"][1]
        dest_key = str(dest)
        touched.add(dest_key)
        record = clients.get(client, {})
        if record and (record["config"] != str(config) or record["skill"] != dest_key):
            raise Refuse(f"{client} changed profile paths. Use the original profile.")
        entry = dict(app)
        if client == "codex":
            entry["startup_timeout_sec"] = 30
        else:
            entry["type"] = "stdio"
        if mode == "check" and record.get("entry") != entry:
            raise Refuse(f"{client} uses a different version. Run the matching installer.")
        if mode == "uninstall":
            entry = None
        raw = read(config)
        updated = configuration(client, raw, entry, record.get("entry"))
        if entry is None:
            del clients[client]
        else:
            clients[client] = {"config": str(config), "skill": dest_key, "entry": entry}
        if raw != updated:
            changes.add(config, updated)
    for target in touched:
        dest = Path(target)
        actual = skill_snapshot(dest)
        previous = skills.get(target)
        if previous and digest(actual) != previous["hash"]:
            raise Refuse("The installed skill was customized. No files were replaced.")
        if not previous and actual and digest(actual) not in (PREVIOUS, digest(skill)):
            raise Refuse("Another chutu skill exists. No files were replaced.")
        active = any(c["skill"] == target for c in clients.values())
        if mode == "uninstall" and active:
            continue
        prior = home / "previous" / hashlib.sha256(target.encode()).hexdigest()[:16]
        if mode == "uninstall":
            original = {}
            if previous["adopted"]:
                original = skill_snapshot(prior)
                if digest(original) != previous["adopted"]:
                    raise Refuse("The prior skill copy could not be verified.")
            for name in actual:
                changes.add(dest / name, original.get(name))
            del skills[target]
        else:
            if not previous and actual:
                for name, data in actual.items():
                    changes.add(prior / name, data)
            for name, data in skill.items():
                changes.add(dest / name, data)
            skills[target] = {"hash": digest(skill), "adopted": previous["adopted"] if previous else (
                digest(actual) if actual else None)}
    changes.add(manifest, json_bytes(state))
    if mode == "check" and changes.entries:
        raise Refuse("Installed files do not match this version.")
    result = changes.apply(lambda: verify(app) if mode != "uninstall" else None)
    print("Clients: " + ", ".join(selected))
    if mode == "uninstall":
        print("Disconnected. Existing drawings, rules and runtime files were retained.")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    clients = parser.add_mutually_exclusive_group()
    clients.add_argument("--agents", help="Comma-separated client IDs, or generic")
    clients.add_argument("--all", action="store_true", help="Set up Codex, Claude Code and Cursor")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--uninstall", action="store_true")
    args = parser.parse_args()
    selected = list(CLIENTS) if args.all else list(dict.fromkeys(args.agents.split(","))) if args.agents else []
    mode = "check" if args.check else "uninstall" if args.uninstall else "install"
    home = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "Chutu"
    try:
        result = install(home, Path.home(), selected, mode, lambda e: asyncio.run(probe(e)))
    except Refuse as exc:
        print(f"Chutu: {exc}", file=sys.stderr)
        return 1
    except ExceptionGroup as exc:
        refused = exc.subgroup(Refuse)
        while isinstance(refused, ExceptionGroup):
            refused = refused.exceptions[0]
        print(f"Chutu: {refused or 'MCP verification failed. Check permissions and client state.'}", file=sys.stderr)
        return 1
    except (ParseError, ValueError, KeyError, TypeError):
        print("Chutu: Invalid client configuration or manifest. Inspect local files before retrying.", file=sys.stderr)
        return 1
    except (TimeoutError, OSError) as exc:
        print(f"Chutu: Setup or MCP verification failed ({type(exc).__name__}). Check permissions and client state.",
              file=sys.stderr)
        return 1
    if result:
        count, status = result
        print(f"Local MCP handshake passed. {count} tools available.")
        if status["connected"]:
            print("Connected to GstarCAD " + status["version"])
        else:
            print("Bridge installed. CAD is not connected. " + status["reason"])
        print("Restart the agent, allow the local server if prompted, and ask Chutu to check CAD status.")
        print("Generic profile location, when selected: %LOCALAPPDATA%\\Chutu\\mcp.json")
        if args.check and not status["connected"]:
            return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
