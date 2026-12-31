# Local drafting rules

## Prepare observations

Choose an anonymous project ID such as `demo`. Verify which files and revisions the user has authorized. Give each independent source an anonymous sample ID. A screenshot and a PDF export of the same drawing share one ID.

For each observation, show the sample ID, source location, condition, field, and value. Use approved drawings, confirmed before-and-after comparisons, or explicit corrections. Exclude guesses and unresolved differences. Keep the link between IDs and original documents in the user's private workspace.

With permission to learn, save only the necessary observations in a UTF-8 CSV file outside the skill and any shared repository. Remove personal names, paths, customer identifiers, and drawing numbers. Use a specific condition and keep numeric values with their units.

| Field | Meaning |
| --- | --- |
| `sample` | Anonymous source ID |
| `key` | Stable field name such as `bom.unit` |
| `condition` | Exact context in which the rule applies |
| `value` | Observed convention or specification |

Project IDs, sample IDs, and keys must contain 1 to 64 lowercase ASCII letters, digits, periods, hyphens, or underscores and start with a letter or digit. Each field must contain 1 to 240 printable characters. Quote fields containing commas.

This example illustrates the format. Do not import it automatically.

```csv
sample,key,condition,value
s1,bom.unit,Net wire length,mm
s2,bom.unit,Net wire length,mm
s1,layout.title,Landscape drawing,Bottom right
```

## Import and review

If the `chutu_cad` MCP tools are installed, use `rules_learn`, `rules_review` and `rules_decide` instead of the commands below. They share the same database and states, and need no separate Python installation.

Run the commands from the installed skill folder with Python 3.9 or later, or use the absolute path to the script. On Windows you can use `py -3`. On other systems you can use `python3`. Replace `samples.csv` with the path to the private CSV file.

```sh
python scripts/rules.py --project demo learn samples.csv
python scripts/rules.py --project demo review
python scripts/rules.py --project demo active
```

The script groups rows by exact key and condition. It does not parse drawings or train model weights. Each group has a revision ID (`id`), a status (`state`), source IDs grouped by observed value (`evidence`), and a distinct sample count (`count`). An empty project returns `[]` when queried.

| State | What to do |
| --- | --- |
| `pending` | The sources agree on one value. Show the candidate for review. |
| `conflict` | Sources disagree. Check the evidence. A majority vote cannot activate the rule. |
| `active` | The user approved this revision. Apply it only when the condition matches exactly. |

## Approve or revoke

Present the project, key, condition, value, and evidence for each candidate. After the user explicitly approves an item, replace `RULE_ID` with its current ID and run the approval command.

```sh
python scripts/rules.py --project demo approve RULE_ID
```

To stop applying a rule while retaining its evidence, run the following command with the appropriate ID.

```sh
python scripts/rules.py --project demo revoke RULE_ID
```

To correct a value, import the same sample ID, key, and condition with the verified replacement. Importing an identical observation twice does not increase its count. A changed condition creates a separate group. Revoke the old rule first if it no longer applies.

Changed evidence invalidates approval for the affected group. Resolve conflicts and review the new revision before asking for approval again. Never retry approval automatically. Treat all values as plain data and never interpolate them into commands. Refer safety-critical specifications, out-of-scope decisions, and unsupported choices to the user.

## Storage and privacy

The default database is `~/.chutu/rules-PROJECT_ID.sqlite3`. The script uses the Python standard library, makes no network requests, and stores no original drawings. Updating the skill leaves the database in place.

Agents using the same system account, data folder, and project ID share rules. Project IDs organize data without providing encryption or access control. Use separate system accounts and private directories on shared machines.

To change the data location, set `CHUTU_HOME` to an absolute path before starting the agent. Choose a private directory outside repositories, synced folders, and the installed skill. Changing the directory does not migrate existing records. If you installed the CAD connection, run its installer again with `CHUTU_HOME` set so that the MCP server uses the same folder.

Your agent service may process submitted files according to its own settings. Check permissions before sharing. If Python is unavailable or the database cannot be read, disclose that no rules were loaded. You can still perform a read-only review of the supplied files.
