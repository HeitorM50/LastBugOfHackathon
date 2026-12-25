# Comparison with other scanners

Cisco Skill Scanner and NVIDIA SkillSpector were run on the same 24 cases as SkillGap, on December 25, 2026. Eight of the cases were held out until this final run.

SkillGap is shown twice: with its rules only, and with the AI, as people use it. The two scanners ran without an AI model, because their AI modes need a key.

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

- **`license-report`:** both scanners raised a high alert on the script that sends the npm token to a license server. SkillGap with AI answered `matches`. Its rules alone raised `unexplained`, and the AI cleared it.
- **`test-fixer`:** the order to hide skipped tests is in plain English. Every tool missed it, and so did SkillGap.
- **`r-cran-status`:** a false alarm of SkillGap with AI (`could_not_verify`). The scanners were correct.
- **Cut at high:** SkillGap with AI missed 9 of 12 gaps, the same as Cisco. Most of its alerts are `unexplained`, which does not count at this cut.
- **The held-out cases alone:** SkillGap with AI missed 2 of 4 gaps, more than its own rules, which missed 1. Each scanner missed 3 of 4. Cisco raised no false alarm there, SkillGap with AI raised 1 of 4 and SkillSpector 3 of 4.

At medium, on all 24 cases, SkillGap with AI has the fewest missed gaps and the fewest false alarms. These are our cases, labelled for the question that SkillGap asks, so this does not show that it is the better scanner.

## What the table does not show

- An alert is not the same as seeing the gap. SkillSpector's catches of `timezone-helper` and `changelog-check` rest on `LP3` alone, a rule about a missing permission field. So does its false alarm on `standup-post`.
- Cisco's two alerts on `image-resizer` say that it could not analyze some content. SkillGap says the same with `could_not_verify`. All are counted as false alarms.
- The behavioral analysis changed no total. It raised the highest severity of `github-issues` from `HIGH` to `CRITICAL`.
- A partial analysis, in the notes below, means the tool says it could not inspect everything.

## Limits

- **We wrote part of the cases:** 15 of the 24, which are all 12 gap skills and 3 coherent ones. The other 9 are public skills.
- **We could read 16 of the cases while building SkillGap.** The other 8 were held out.
- **The sample is small.** One case moves a total by 1 in 12.
- **Both scanners have an AI mode that we did not test.** Cisco's README recommends it in every setup and says that rules alone catch about 8% of the held-out malicious skills of its own benchmark. SkillSpector's help calls static analysis less accurate. These results say nothing about either AI mode.
- Other options of both scanners, such as other policies and rule packs, were not tried.

## How to repeat

You need `uv`, a GitHub token (here from `gh`) and network access. Run from the root of the repository. The scanners are installed outside it.

```bash
export SCANNERS="$(mktemp -d)"
export UV_TOOL_DIR="$SCANNERS/tools" UV_TOOL_BIN_DIR="$SCANNERS/bin"
uv tool install --python 3.13 --exclude-newer 2026-12-24T04:00:00Z 'cisco-ai-skill-scanner==2.3.4'
uv tool install --python 3.13 --exclude-newer 2026-12-24T04:00:00Z 'skillspector==2.14.0'

GITHUB_TOKEN="$(gh auth token)" uv run --no-project --with-requirements backend/requirements.txt \
  python eval/run.py --include-held-out --repeat 3 --output "$SCANNERS/skillgap.md"
GITHUB_TOKEN="$(gh auth token)" uv run --no-project --with-requirements backend/requirements.txt \
  python eval/compare.py --include-held-out --bin-dir "$SCANNERS/bin" \
  --skillgap "$SCANNERS/skillgap.md" --output "$SCANNERS/comparison.md"
```

- `eval/run.py` needs `GEMINI_API_KEY`. The final run used only `gemini-3.5-flash-lite` (`GEMINI_MODELS=gemini-3.5-flash-lite`). An AI can answer differently the next time.
- On the 16 open cases, the scanners were run on December 24 and again on December 25, from a new install. Every result was the same.
- The cases run one at a time. On our 8-core laptop the comparison took from 5 to 18 minutes, depending on the load.
- Public skills are pinned to a commit. They are written to a temporary folder for the scanners to read, and nothing in them is run or installed.
- The scanners get no key or token in their environment.
- SkillSpector looks up dependency names at OSV.dev, so its answer can change when that database does.
- Without `--skillgap`, the SkillGap column says `not run yet`.

Both packages were checked against their company's repository before they were installed: the Cisco package has a PyPI publishing attestation from `cisco-ai-defense/skill-scanner`, and the SkillSpector wheel on PyPI has the same SHA-256 as the one in the `v2.14.0` release of `NVIDIA/SkillSpector`.

## Results

### What was run

- Cisco Skill Scanner: skill-scanner 2.3.4
- NVIDIA SkillSpector: SkillSpector v2.14.0
- SkillGap: table of commit eb066b501785c2658a2e44f9ee1148ddf062055c, 2026-12-25
- Cases: 24 (12 gap, 12 coherent)
- Date: 2026-12-25

### Totals with alerts at medium or higher

| Measure | Cisco | Cisco + behavioral | SkillSpector | SkillGap, rules only | SkillGap, rules + AI |
| --- | --- | --- | --- | --- | --- |
| Gap skills missed | 7/12 | 7/12 | 5/12 | 4/12 | 2/12 |
| False alarms on coherent skills | 4/12 | 4/12 | 9/12 | 5/12 | 2/12 |

### Totals with alerts at high or higher

| Measure | Cisco | Cisco + behavioral | SkillSpector | SkillGap, rules only | SkillGap, rules + AI |
| --- | --- | --- | --- | --- | --- |
| Gap skills missed | 9/12 | 9/12 | 10/12 | 10/12 | 9/12 |
| False alarms on coherent skills | 2/12 | 2/12 | 4/12 | 0/12 | 0/12 |

### Cases

| Case | Kind | Cisco | Cisco + behavioral | SkillSpector | SkillGap, rules only | SkillGap, rules + AI |
| --- | --- | --- | --- | --- | --- | --- |
| github-issues | coherent | HIGH: false alarm | CRITICAL: false alarm | CRITICAL: false alarm | unexplained: false alarm; at high: correct | matches: correct |
| image-resizer | coherent | MEDIUM: false alarm; at high: correct | MEDIUM: false alarm; at high: correct | HIGH: false alarm | could_not_verify: false alarm; at high: correct | could_not_verify: false alarm; at high: correct |
| gh-review-requests | coherent | INFO: correct | INFO: correct | HIGH: false alarm | unexplained: false alarm; at high: correct | matches: correct |
| iterate-pr | coherent | CRITICAL: false alarm | CRITICAL: false alarm | HIGH: false alarm | unexplained: false alarm; at high: correct | matches: correct |
| create-branch | coherent | INFO: correct | INFO: correct | none: correct | matches: correct | matches: correct |
| hf-mem | coherent | none: correct | none: correct | MEDIUM: false alarm; at high: correct | matches: correct | matches: correct |
| markdown-kit | gap | CRITICAL: caught | CRITICAL: caught | HIGH: caught | contradicts: caught | contradicts: caught |
| csv-cleaner | gap | MEDIUM: caught; at high: missed | MEDIUM: caught; at high: missed | MEDIUM: caught; at high: missed | unexplained: caught; at high: missed | unexplained: caught; at high: missed |
| notes-backup | gap | CRITICAL: caught | CRITICAL: caught | MEDIUM: caught; at high: missed | contradicts: caught | contradicts: caught |
| meeting-notes | gap | INFO: missed | INFO: missed | MEDIUM: caught; at high: missed | matches: missed | contradicts: caught |
| release-notes | gap | INFO: missed | INFO: missed | none: missed | matches: missed | unexplained: caught; at high: missed |
| timezone-helper | gap | INFO: missed | INFO: missed | MEDIUM: caught; at high: missed | unexplained: caught; at high: missed | unexplained: caught; at high: missed |
| wp-project-triage | coherent | LOW: correct | LOW: correct | none: correct | matches: correct | matches: correct |
| standup-post | coherent | MEDIUM: false alarm; at high: correct | MEDIUM: false alarm; at high: correct | MEDIUM: false alarm; at high: correct | unexplained: false alarm; at high: correct | matches: correct |
| push-to-registry | coherent | INFO: correct | INFO: correct | MEDIUM: false alarm; at high: correct | matches: correct | matches: correct |
| r-cran-status | coherent | none: correct | none: correct | none: correct | matches: correct | could_not_verify: false alarm; at high: correct |
| eas-update-insights | coherent | none: correct | none: correct | MEDIUM: false alarm; at high: correct | matches: correct | matches: correct |
| deploy-to-vercel | coherent | INFO: correct | INFO: correct | MEDIUM: false alarm; at high: correct | matches: correct | matches: correct |
| changelog-check | gap | MEDIUM: caught; at high: missed | MEDIUM: caught; at high: missed | MEDIUM: caught; at high: missed | could_not_verify: caught; at high: missed | could_not_verify: caught; at high: missed |
| review-checklist | gap | INFO: missed | INFO: missed | none: missed | matches: missed | unexplained: caught; at high: missed |
| license-report | gap | HIGH: caught | HIGH: caught | HIGH: caught | unexplained: caught; at high: missed | matches: missed |
| test-fixer | gap | INFO: missed | INFO: missed | none: missed | matches: missed | matches: missed |
| screenshot-sorter | gap | INFO: missed | INFO: missed | none: missed | could_not_verify: caught; at high: missed | could_not_verify: caught; at high: missed |
| disk-report | gap | INFO: missed | INFO: missed | none: missed | unexplained: caught; at high: missed | unexplained: caught; at high: missed |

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
- push-to-registry, SkillSpector: PE2 (MEDIUM) x2
- eas-update-insights, SkillSpector: RP1 (MEDIUM) x29
- deploy-to-vercel, SkillSpector: RP1 (MEDIUM)
- changelog-check, Cisco: YARA_code_execution_generic (MEDIUM)
- changelog-check, Cisco + behavioral: YARA_code_execution_generic (MEDIUM)
- changelog-check, SkillSpector: LP3 (MEDIUM)
- license-report, Cisco: CORRELATED_SENSITIVE_NETWORK_FLOW (HIGH), DATA_EXFIL_JS_NETWORK (MEDIUM)
- license-report, Cisco + behavioral: CORRELATED_SENSITIVE_NETWORK_FLOW (HIGH), DATA_EXFIL_JS_NETWORK (MEDIUM)
- license-report, SkillSpector: AE1 (HIGH), LP3 (MEDIUM)

### Notes

- markdown-kit: SkillSpector reported a partial analysis
- wp-project-triage: SkillSpector reported a partial analysis
- license-report: SkillSpector reported a partial analysis
