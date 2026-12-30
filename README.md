# chutu | Wire harness drafting

Use chutu to check pin assignments, recalculate wire lengths, compare a bill of materials (BOM) with a drawing, or plan an assembly sequence. With a compatible CAD integration, your agent can also draft and revise drawings.

Each project starts with an empty rule library. Teach the agent how you work by giving it approved examples, reviewing the patterns it finds, and choosing which rules to use.

## Install

Install Node.js and Git. Copy the one-line install command from this repository's **About** section, or replace `REPO_URL` below with the repository's HTTPS URL. Select your agent when prompted.

```sh
npx skills@1.13.1 add REPO_URL --skill chutu -g --copy
```

If you downloaded the source, open a terminal in the folder containing this README. This command installs the skill for Codex, Claude Code, and Cursor in one step.

```sh
npx skills@1.13.1 add . --skill chutu -a codex claude-code cursor -g --copy
```

Omit `-g` for a project-only installation. If you already have a customized skill named `chutu`, back it up before installing. For other compatible agents, use the [skills CLI](https://github.com/vercel-labs/skills) or copy the entire [chutu folder](skills/chutu) into the agent's skills directory.

Reload skills or start a new session. CAD software, drivers, drawing templates, and customer files are supplied by the user.

## Try it

| Agent | Example request |
| --- | --- |
| [Codex](https://developers.openai.com/codex/skills/) | `$chutu Compare the attached drawing with the BOM. List discrepancies without editing either file.` |
| [Claude Code](https://code.claude.com/docs/en/skills) | `/chutu Draft an assembly sequence for this harness. Stop for review before drawing.` |
| Cursor and other compatible agents | Select chutu from the skills menu if available, or ask the agent to use chutu to check wire lengths. |

## Learn from your drawings

Local rule management requires Python 3.9 or later. Try these requests in order.

1. “Use chutu to compare these two approved drawings for project demo. Show the units and layout conventions they share, with evidence.”
2. “Approve only the wire length unit we just reviewed. Show any remaining conflicts.”
3. “Check this new drawing against the active rules for project demo. Give me a location for each discrepancy.”

The [local rules guide](skills/chutu/references/learning.md) walks through importing a CSV, reviewing candidates, approving a rule, and revoking it. The script groups observations by project and condition. It does not train model weights.

The rule database lives outside the skill directory and survives skill updates. Only share files with services authorized to process them. Keep private examples and databases out of source control.

## Run the tests

From the repository root, run the following command. Tests use synthetic data in temporary directories.

```sh
python -B -m unittest discover -s tests -v
```
