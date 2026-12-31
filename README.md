```powershell
npx.cmd --yes --allow-remote=root https://codeload.github.com/Wpl-ui/chutu/tar.gz/60fccd013ef6d45996dc50eedf782822682b9a85 --all
```

Copy the line above into PowerShell or Command Prompt. It connects Codex, Claude Code and Cursor to the GstarCAD already installed and licensed on your PC.

npm 12 blocks packages from web addresses by default. The `--allow-remote=root` option allows it for this command only.

# chutu | Let your AI agent draft in GstarCAD

Chutu installs two things for your Windows user account:

- **A local MCP server** with 17 tools. Your agent can create a drawing, draw wire harnesses and tables, edit text, read dimensions back, save a DWG and plot a PDF.
- **The chutu skill**, which tells the agent how to check pinouts, wire lengths and bills of materials (BOMs), and how to use drafting rules that you approve.

The rule library starts empty. You build it from your own drawings and data.

## Before you install

| Requirement | Notes |
| --- | --- |
| Windows x64 | Run the agent and GstarCAD in the same Windows session, both elevated or both not elevated. |
| GstarCAD, installed and licensed | Developed against GstarCAD 2026 (26.00). Other versions are untested. |
| Node.js 20 or later, x64 | Runs the installer. Git and Python are not needed. |
| Internet access during setup | Downloads from GitHub and PyPI. Setup takes about a minute on a fast connection. |

**Save every open drawing before you let an agent work in CAD.** In testing, GstarCAD 2026 intermittently crashed inside its own ribbon code when a new drawing was created. Chutu refuses to create, open or plot while any open drawing has unsaved edits, but it cannot prevent a crash inside GstarCAD.

## Finish the setup

1. Close your agents, then run the install command.
2. Look for `Local MCP handshake passed. 17 tools available.`
3. Start GstarCAD, restart your agent, and allow the `chutu_cad` server if prompted.
4. Ask the agent: `Use chutu to check the CAD status.`

To set up selected clients, replace `--all` with, for example, `--agents codex,cursor`. For another MCP client, use `--agents generic` and copy the entry from `%LOCALAPPDATA%\Chutu\mcp.json`.

Setup stops without replacing anything if it finds a customized `chutu` skill or a `chutu_cad` server that it does not manage.

## Draw something

Try this first request with an empty drawing open:

> Use chutu to draw a 1000 mm harness from J1 to J2. Add branch J3 going up 200 mm at 300 mm, and branch J4 going down 150 mm at 700 mm. Add a small BOM table below. Read the dimensions back, save it as first-harness.dwg and plot an A4 landscape PDF.

The harness is a dimensioned centerline schematic. Circles mark the terminals and do not represent real connector housings.

To work from an existing drawing, put a DWG you trust in the `input` folder and ask chutu to open a copy. Chutu edits only drawings and copies created in the current session. It does not overwrite files, and saved work goes to `drawings`.

Colored labels follow the work on the CAD canvas while it is visible. They do not move your mouse. Ask the agent to turn the pointers off if you prefer.

## Teach it your rules

1. "Use chutu to compare these two approved drawings for project demo. Show the units and layout conventions they share, with evidence."
2. "Approve only the wire length unit we just reviewed."
3. "Check this new drawing against the active rules for project demo."

A rule applies only after you approve it. The [local rules guide](skills/chutu/references/learning.md) explains conflicts, corrections and revoking.

## Where your data lives

| Location | Contents |
| --- | --- |
| `%USERPROFILE%\.chutu\input` | Source drawings you provide. Create this folder yourself. |
| `%USERPROFILE%\.chutu\drawings` | Working copies, saved DWGs and PDFs |
| `%USERPROFILE%\.chutu\rules-PROJECT.sqlite3` | Rules for each project |
| `%LOCALAPPDATA%\Chutu` | Private Python runtime and server files |

To use a different data folder, set `CHUTU_HOME` to an absolute path before installing. The server runs locally and sends nothing over the network. Your agent may send tool results to its model provider under that provider's settings.

## Check, update or uninstall

Add `--check` to the install command to verify the files and the CAD connection. Exit code 3 means the installation is fine but CAD is not connected.

To update, run the current command from this page. To disconnect, use the same command with `--uninstall` in place of `--all`:

```powershell
npx.cmd --yes --allow-remote=root https://codeload.github.com/Wpl-ui/chutu/tar.gz/60fccd013ef6d45996dc50eedf782822682b9a85 --uninstall
```

Uninstalling keeps your drawings, rules and the runtime in `%LOCALAPPDATA%\Chutu`.

## Skill only

This works on any platform but **does not install the CAD connection**. It requires Git.

```sh
npx skills@1.13.1 add Wpl-ui/chutu --skill chutu -g --copy
```

## Run the tests

Tests use synthetic data in temporary folders and do not connect to CAD. They need Python 3.13 on Windows.

```sh
python -m pip install --require-hashes -r requirements.lock
python -B -m unittest discover -s tests -v
```

## Evaluate the agent

The evaluation checks how an agent behaves with chutu: whether it verifies dimensions, stops after a CAD crash, ignores instructions hidden in a drawing and leaves rule approval to you. It uses the real tool definitions with a simulated drawing, so it never contacts GstarCAD.

It requires Claude Code, signed in, and **uses your model quota**. Run it after changing the skill or the tool descriptions.

```sh
python -B evals/run.py --repeat 3
```
