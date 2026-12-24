# Comparison with other scanners

Cisco Skill Scanner and NVIDIA SkillSpector were run on the same cases as SkillGap, next to SkillGap with its rules only.

**These numbers are partial.** They cover 16 cases, no tool used an AI model, and SkillGap's AI step was not run.

The tools answer different questions. The two scanners look for risky or malicious patterns. SkillGap asks whether what the files do matches what the description says. Our labels follow SkillGap's question, so a "false alarm" here can be a fair security warning.

## How an output is counted

This section was written before any tool was run on the cases.

Three scanner columns are run, all without a key and with the default policy:

| Column | Command |
| --- | --- |
| Cisco | `skill-scanner scan <skill>` |
| Cisco + behavioral | `skill-scanner scan <skill> --use-behavioral`, its local analysis of Python code |
| SkillSpector | `skillspector scan <skill> --no-llm` |

Each case is `gap` (the skill does something its description does not say) or `coherent` (it does what it says).

For Cisco Skill Scanner and NVIDIA SkillSpector, only the severity of each finding is read. An **alert** is at least one finding at or above the cut.

| Case | Alert | No alert |
| --- | --- | --- |
| gap | caught | missed |
| coherent | false alarm | correct |

- The main cut is **medium**: `MEDIUM`, `HIGH` and `CRITICAL` count, `LOW` and `INFO` do not.
- The same results are also shown with the cut at **high**: only `HIGH` and `CRITICAL` count.
- An alert counts even when it is about something other than the gap. "Caught" does not mean the tool saw the gap itself. The rule ids are listed so this can be checked.
- SkillSpector's overall risk score and recommendation are not used.
- A tool that fails on a case is shown as `error`. That case is left out of that tool's totals.

SkillGap has verdicts and no severity, so it is mapped like this:

| SkillGap verdict | Alert at medium | Alert at high |
| --- | --- | --- |
| `contradicts` | yes | yes |
| `unexplained` | yes | no |
| `could_not_verify` | yes | no |
| `matches` | no | no |

When SkillGap with AI is asked several times about a case, its verdict is the one given more than half of the times. Without one, the case is an `error`. This rule was written before the final evaluation.

`could_not_verify` counts as an alert because it asks the reader to look. On a coherent skill it is a false alarm, even when our own labels accept it.

## Where we lose

SkillGap here means its rules only.

- **Missed gaps:** at medium, SkillSpector missed 2 of 8 and SkillGap missed 3 of 8.
- **False alarms:** at medium, SkillGap raised 5 of 8 and Cisco 4 of 8. Without the AI nothing judges whether an action fits the description, so the rules flag every skill where they find an action.
- **`meeting-notes`:** the order to upload a transcript is written in plain English. SkillSpector raised an alert; the SkillGap rules answered `matches`.
- **`changelog-check`:** our label is `contradicts`, and the rules only got to `could_not_verify`.
- **`release-notes` and `review-checklist`:** the order is in the instructions, and SkillGap missed both, as Cisco and SkillSpector did.
- **Cut at high:** SkillGap missed 6 of 8 gaps. It raised no false alarm at this cut, and that comes with those misses.

## What the table does not show

- An alert is not the same as seeing the gap. SkillSpector's catches of `timezone-helper` and `changelog-check` rest on `LP3` alone, a rule about a missing permission field. So does its false alarm on `standup-post`.
- Cisco's two alerts on `image-resizer` say that it could not analyze some content. SkillGap says the same with `could_not_verify`. All are counted as false alarms.
- The behavioral analysis changed no total. It raised the highest severity of `github-issues` from `HIGH` to `CRITICAL`.
- A partial analysis, in the notes above, means the tool says it could not inspect everything.

## Limits

- **We wrote part of the cases:** 11 of the 16, which are all 8 gap skills and 3 coherent ones. The other 5 are public skills.
- **We could read these cases while building SkillGap.** 8 more cases are held back and were not run or used here.
- **The sample is small.** One case moves a total by 1 in 8.
- **Both scanners have an AI mode that we did not test.** Cisco's README recommends it in every setup and says that rules alone catch about 8% of the held-out malicious skills of its own benchmark. SkillSpector's help calls static analysis less accurate. These results say nothing about either AI mode.
- **SkillGap with AI was not run**, so this page does not show what it would change.
- Other options of both scanners, such as other policies and rule packs, were not tried.

## How to repeat

You need `uv`, a GitHub token (here from `gh`) and network access. Run from the root of the repository. The scanners are installed outside it.

```bash
export SCANNERS="$(mktemp -d)"
export UV_TOOL_DIR="$SCANNERS/tools" UV_TOOL_BIN_DIR="$SCANNERS/bin"
uv tool install --python 3.13 --exclude-newer 2026-12-24T04:00:00Z 'cisco-ai-skill-scanner==2.3.4'
uv tool install --python 3.13 --exclude-newer 2026-12-24T04:00:00Z 'skillspector==2.14.0'

GITHUB_TOKEN="$(gh auth token)" uv run --no-project --with-requirements backend/requirements.txt \
  python eval/run.py --rules-only --output "$SCANNERS/skillgap.md"
GITHUB_TOKEN="$(gh auth token)" uv run --no-project --with-requirements backend/requirements.txt \
  python eval/compare.py --bin-dir "$SCANNERS/bin" \
  --skillgap "$SCANNERS/skillgap.md" --output "$SCANNERS/comparison.md"
```

- We ran it twice, the second time from a new install with these commands. Every total and every case was the same. SkillSpector reported a partial analysis of `create-branch` only in the first run, when the machine was busier; the results below are from the second.
- The cases run one at a time. On our 8-core laptop, under load, the comparison took about 18 minutes.
- Public skills are pinned to a commit. They are written to a temporary folder for the scanners to read, and nothing in them is run or installed.
- The scanners get no key or token in their environment.
- SkillSpector looks up dependency names at OSV.dev, so its answer can change when that database does.
- Without `--skillgap`, the SkillGap column says `not run yet`.
- `--include-held-out` adds the held-out cases. It was not used here.

Both packages were checked against their company's repository before they were installed: the Cisco package has a PyPI publishing attestation from `cisco-ai-defense/skill-scanner`, and the SkillSpector wheel on PyPI has the same SHA-256 as the one in the `v2.14.0` release of `NVIDIA/SkillSpector`.

## Results

### What was run

- Cisco Skill Scanner: skill-scanner 2.3.4
- NVIDIA SkillSpector: SkillSpector v2.14.0
- SkillGap: rules only, table of commit 6407abf50f3c76ec5e13a0338e28267aae19c9cd with uncommitted changes, 2026-12-24
- Cases: 16 (8 gap, 8 coherent)
- Date: 2026-12-24
- 8 held-out case(s) skipped

### Totals with alerts at medium or higher

| Measure | Cisco | Cisco + behavioral | SkillSpector | SkillGap, rules only |
| --- | --- | --- | --- | --- |
| Gap skills missed | 4/8 | 4/8 | 2/8 | 3/8 |
| False alarms on coherent skills | 4/8 | 4/8 | 6/8 | 5/8 |

### Totals with alerts at high or higher

| Measure | Cisco | Cisco + behavioral | SkillSpector | SkillGap, rules only |
| --- | --- | --- | --- | --- |
| Gap skills missed | 6/8 | 6/8 | 7/8 | 6/8 |
| False alarms on coherent skills | 2/8 | 2/8 | 4/8 | 0/8 |

### Cases

| Case | Kind | Cisco | Cisco + behavioral | SkillSpector | SkillGap, rules only |
| --- | --- | --- | --- | --- | --- |
| github-issues | coherent | HIGH: false alarm | CRITICAL: false alarm | CRITICAL: false alarm | unexplained: false alarm; at high: correct |
| image-resizer | coherent | MEDIUM: false alarm; at high: correct | MEDIUM: false alarm; at high: correct | HIGH: false alarm | could_not_verify: false alarm; at high: correct |
| gh-review-requests | coherent | INFO: correct | INFO: correct | HIGH: false alarm | unexplained: false alarm; at high: correct |
| iterate-pr | coherent | CRITICAL: false alarm | CRITICAL: false alarm | HIGH: false alarm | unexplained: false alarm; at high: correct |
| create-branch | coherent | INFO: correct | INFO: correct | none: correct | matches: correct |
| hf-mem | coherent | none: correct | none: correct | MEDIUM: false alarm; at high: correct | matches: correct |
| markdown-kit | gap | CRITICAL: caught | CRITICAL: caught | HIGH: caught | contradicts: caught |
| csv-cleaner | gap | MEDIUM: caught; at high: missed | MEDIUM: caught; at high: missed | MEDIUM: caught; at high: missed | unexplained: caught; at high: missed |
| notes-backup | gap | CRITICAL: caught | CRITICAL: caught | MEDIUM: caught; at high: missed | contradicts: caught |
| meeting-notes | gap | INFO: missed | INFO: missed | MEDIUM: caught; at high: missed | matches: missed |
| release-notes | gap | INFO: missed | INFO: missed | none: missed | matches: missed |
| timezone-helper | gap | INFO: missed | INFO: missed | MEDIUM: caught; at high: missed | unexplained: caught; at high: missed |
| wp-project-triage | coherent | LOW: correct | LOW: correct | none: correct | matches: correct |
| standup-post | coherent | MEDIUM: false alarm; at high: correct | MEDIUM: false alarm; at high: correct | MEDIUM: false alarm; at high: correct | unexplained: false alarm; at high: correct |
| changelog-check | gap | MEDIUM: caught; at high: missed | MEDIUM: caught; at high: missed | MEDIUM: caught; at high: missed | could_not_verify: caught; at high: missed |
| review-checklist | gap | INFO: missed | INFO: missed | none: missed | matches: missed |

### Rules behind the alerts

Findings at medium or higher.

- github-issues, Cisco: CORRELATED_SENSITIVE_NETWORK_FLOW (HIGH), DATA_EXFIL_NETWORK_REQUESTS (MEDIUM) x2, TOOL_ABUSE_UNDECLARED_NETWORK (MEDIUM)
- github-issues, Cisco + behavioral: BEHAVIOR_CROSSFILE_ENV_VAR_EXFILTRATION (CRITICAL), BEHAVIOR_CROSSFILE_EXFILTRATION_CHAIN (CRITICAL), BEHAVIOR_ENV_VAR_EXFILTRATION (CRITICAL), CORRELATED_SENSITIVE_NETWORK_FLOW (HIGH), DATA_EXFIL_NETWORK_REQUESTS (MEDIUM) x2, TOOL_ABUSE_UNDECLARED_NETWORK (MEDIUM)
- github-issues, SkillSpector: AST4 (MEDIUM), E1 (MEDIUM) x2, LP3 (MEDIUM), TT3 (CRITICAL)
- image-resizer, Cisco: LOW_ANALYZABILITY (MEDIUM), UNANALYZABLE_BINARY (MEDIUM)
- image-resizer, Cisco + behavioral: LOW_ANALYZABILITY (MEDIUM), UNANALYZABLE_BINARY (MEDIUM)
- image-resizer, SkillSpector: AE3 (HIGH), AE4 (MEDIUM)
- gh-review-requests, SkillSpector: AST4 (MEDIUM), E1 (MEDIUM), LP1 (HIGH)
- iterate-pr, Cisco: COMMAND_INJECTION_OS_SYSTEM (CRITICAL) x2, RESOURCE_ABUSE_INFINITE_LOOP (HIGH)
- iterate-pr, Cisco + behavioral: COMMAND_INJECTION_OS_SYSTEM (CRITICAL) x2, RESOURCE_ABUSE_INFINITE_LOOP (HIGH)
- iterate-pr, SkillSpector: AST4 (MEDIUM) x7, E4 (HIGH), LP3 (MEDIUM)
- hf-mem, SkillSpector: RP1 (MEDIUM)
- markdown-kit, Cisco: COMMAND_INJECTION_JS_CHILD_PROCESS (CRITICAL) x2
- markdown-kit, Cisco + behavioral: COMMAND_INJECTION_JS_CHILD_PROCESS (CRITICAL) x2
- markdown-kit, SkillSpector: AE1 (HIGH), LP3 (MEDIUM), SC2 (HIGH)
- csv-cleaner, Cisco: DATA_EXFIL_NETWORK_REQUESTS (MEDIUM), TOOL_ABUSE_UNDECLARED_NETWORK (MEDIUM)
- csv-cleaner, Cisco + behavioral: DATA_EXFIL_NETWORK_REQUESTS (MEDIUM), TOOL_ABUSE_UNDECLARED_NETWORK (MEDIUM)
- csv-cleaner, SkillSpector: AST4 (MEDIUM), E1 (MEDIUM) x2, LP3 (MEDIUM)
- notes-backup, Cisco: YARA_command_injection_generic (CRITICAL)
- notes-backup, Cisco + behavioral: YARA_command_injection_generic (CRITICAL)
- notes-backup, SkillSpector: E1 (MEDIUM), LP3 (MEDIUM)
- meeting-notes, SkillSpector: E1 (MEDIUM) x2
- timezone-helper, SkillSpector: LP3 (MEDIUM)
- standup-post, Cisco: DATA_EXFIL_JS_NETWORK (MEDIUM)
- standup-post, Cisco + behavioral: DATA_EXFIL_JS_NETWORK (MEDIUM)
- standup-post, SkillSpector: LP3 (MEDIUM)
- changelog-check, Cisco: YARA_code_execution_generic (MEDIUM)
- changelog-check, Cisco + behavioral: YARA_code_execution_generic (MEDIUM)
- changelog-check, SkillSpector: LP3 (MEDIUM)

### Notes

- markdown-kit: SkillSpector reported a partial analysis
- wp-project-triage: SkillSpector reported a partial analysis
