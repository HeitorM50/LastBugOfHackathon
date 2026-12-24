"""Rules for shell scripts: one pass that splits the text into commands.

The script is only read. Quotes, comments, line continuations, substitutions,
pipes and here-documents are followed, so that text is not mistaken for a
command. This is not a shell, and it can be evaded.

In a shell every line is a command, so `command_execution` is reported only for
what is not an ordinary builtin or file and text utility (see `_ORDINARY`), a
network tool, or a function of the same script.
"""

import posixpath
import re
from collections import ChainMap

from app.patterns import (
    _CREDENTIAL_PATH,
    _DECODED,
    _NAMED_SECRET,
    _NET,
    _PIPE_TO_SHELL,
    _SECRET_NAME,
    _SECRET_STORE,
    MAX_INLINE_SNIPPETS,
    Findings,
    read_source,
)
from app.schemas import Action, ActionType

_MAX_TOKENS = 200_000
_MAX_NESTING = 40
_MAX_WORDS = 400  # per command
_MAX_VALUE = 4_000  # characters kept of one word
_SECRETS = frozenset({_NAMED_SECRET, _SECRET_STORE})

_CODE = re.compile(
    r"""(?P<space>[ \t\f\v]++)
    |(?P<cont>\\\n)
    |(?P<newline>\n)
    |(?P<ansi>\$'(?:[^'\\]++|\\[\s\S])*+'?)
    |(?P<single>'[^']*+'?)
    |(?P<double>")
    |(?P<arith>\$\(\()
    |(?P<sub>\$\(|<\(|>\()
    |(?P<tick>`)
    |(?P<brace>\$\{[#!]?(?:[A-Za-z_]\w*+|[0-9@*?$#!-])?)
    |(?P<var>\$(?:[A-Za-z_]\w*+|[0-9@*?$#!-]))
    |(?P<op>;;&|;;|;&|&&|\|\||\|&|<<<|<<-|<<|&>>|&>|>>|>&|<&|>\||\(|\)|\||;|&|<|>)
    |(?P<escape>\\[\s\S]?)
    |(?P<comment>\#)
    |(?P<plain>[^ \t\f\v\n'"`$\\;&|()<>\#]++|\$)""",
    re.VERBOSE,
)
_QUOTED = re.compile(
    r"""(?P<end>")
    |(?P<escape>\\[\s\S]?)
    |(?P<arith>\$\(\()
    |(?P<sub>\$\()
    |(?P<tick>`)
    |(?P<brace>\$\{[#!]?(?:[A-Za-z_]\w*+|[0-9@*?$#!-])?)
    |(?P<var>\$(?:[A-Za-z_]\w*+|[0-9@*?$#!-]))
    |(?P<plain>[^"\\`$]++|\$)""",
    re.VERBOSE,
)
_EXPANSION = re.compile(r"\$\{?!?([A-Za-z_]\w*+)")
_ASSIGNMENT = re.compile(r"([A-Za-z_]\w*+)(?:\[[^\]]{0,100}\])?(\+?)=")
_REDIRECTS = {"<<<", "<<-", "<<", "&>>", "&>", ">>", ">&", "<&", ">|", "<", ">"}

_KEYWORDS = set("if then else elif fi do done while until ! { } time coproc esac".split())
# Commands that run another command given in their arguments.
_WRAPPERS = set("sudo doas nohup exec command builtin xargs timeout nice ionice setsid "
                "stdbuf chronic env".split())
_WRAPPER_VALUES = {"-u", "-g", "-n", "-I", "-L", "-P", "-k", "-s", "-C", "-h"}
_ORDINARY = set(
    """echo printf cd pwd mkdir rmdir ls cat cp mv rm ln touch head tail grep egrep fgrep
    rg sed awk gawk cut tr sort uniq wc tee date sleep true false test [ [[ (( : read
    mapfile readarray export local declare typeset readonly unset shift set shopt setopt
    unsetopt return exit break continue trap wait basename dirname realpath readlink
    stat du df file diff cmp comm paste join fold fmt column nl seq yes tar gzip gunzip
    zip unzip xz zcat base64 xxd od hexdump md5sum sha1sum sha256sum sha512sum shasum
    jq yq less more tput clear which type hash command whoami id uname hostname mktemp
    printenv umask ulimit alias unalias getopts chmod find rev let pushd popd dirs
    logger tree install sync autoload zmodload emulate print whence""".split()
)
# Their output is what they read, so secrets and downloads flow through them.
_DECODERS = {"base64": ("-d", "--decode", "-D"), "base32": ("-d", "--decode"),
             "xxd": ("-r", "-rp", "-pr"), "openssl": ("-d",), "rev": ()}
_DOWNLOADER_NAMES = {"curl", "wget", "iwr", "irm", "invoke-webrequest", "invoke-restmethod",
                     "aria2c", "http", "https", "xh"}
_NETWORK_NAMES = _DOWNLOADER_NAMES | set(
    "nc ncat netcat socat telnet ssh scp sftp ftp rsync ping dig nslookup host".split()
)
_NETWORK_SUBCOMMANDS = {
    "git": {"clone", "fetch", "pull", "push", "ls-remote"},
    "gh": {"api", "repo", "pr", "issue", "release", "gist"},
    "openssl": {"s_client"},
    "docker": {"pull", "push"},
    **{name: {"install", "add", "get", "update", "upgrade", "publish", "i", "ci"}
       for name in "pip pip3 pipx npm yarn pnpm bun apt apt-get dnf yum apk brew gem "
                   "cargo go uv".split()},
}
_ALSO_RUNS = {"npx", "uvx", "pipx", "bunx"}
_SHELL_NAMES = {"sh", "bash", "zsh", "dash", "ksh"}
_INTERPRETERS = re.compile(r"(?:ba|z|da|k)?sh|fish|python[\d.]*|node|deno|bun|perl|ruby|php"
                           r"|iex|pwsh|powershell")
_AUTH_OPTIONS = {"-H", "--header", "-u", "--user", "--oauth2-bearer", "--proxy-user"}
_AUTH_CLUSTER = re.compile(r"-[a-zA-Z]{0,8}[Hu]")  # curl -sH, -fsSu
_AUTH_PREFIXES = ("--header=", "--user=", "--password=", "--http-password=")
_KEY_FILE_OPTIONS = {"--key", "--cert", "-E", "--netrc-file", "--cacert"}
# $run alone, "${run[@]}" and ${TOOL:-curl} as the name of a command.
_ARRAY_HEAD = re.compile(r"\$\{([A-Za-z_]\w*+)\[[@*]\]\}")
_DEFAULT_HEAD = re.compile(r"\$\{[A-Za-z_]\w*+:?[-=]([\w./ -]{1,100})\}")
_HEADER_TEXT = re.compile(r"\s*(?:-H\b|--header\b|(?:Authorization|X-[\w-]{0,40}(?:Key|Token))\s*:)",
                          re.IGNORECASE)


class _Word:
    __slots__ = ("pieces", "size", "line", "column", "tags", "quoted", "literal",
                 "refs", "ansi")

    def __init__(self, line: int, column: int):
        self.pieces: list[str] = []
        self.size = 0
        self.line = line
        self.column = column
        self.tags: set[str] = set()  # carried by substitutions
        self.quoted = False
        self.literal = False  # has text that is not an expansion
        self.refs: list[tuple[str, int, int]] = []  # variables: name, line, column
        self.ansi = False

    def append(self, text: str) -> None:
        if self.size < _MAX_VALUE:
            self.pieces.append(text)
            self.size += len(text)

    @property
    def value(self) -> str:
        if len(self.pieces) > 1:
            self.pieces = ["".join(self.pieces)]
        return self.pieces[0] if self.pieces else ""


class _Frame:
    """The command being read, at the top level or inside a substitution."""

    def __init__(self, closer: str):
        self.closer = closer  # "", ")" or "`"
        self.words: list[_Word] = []
        self.word: _Word | None = None
        self.redirects: list[tuple[str, _Word]] = []
        self.operator: str | None = None  # redirection waiting for its target
        self.piped: tuple[set, int] | None = None  # output tags, line of a downloader
        self.output: set[str] = set()
        self.found_path: str | None = None  # of $(command -v x)
        self.quoted = False  # inside double quotes
        self.parens = 0
        self.array: int | None = None  # position of name= while reading name=( )
        self.cases = 0
        self.pattern = False  # reading the patterns of a case branch
        self.test = False  # inside [[ ]]


class _Shell:
    def __init__(self, source: str, findings: Findings, depth: int = 0, variables=None):
        self.source = source
        self.found = findings
        self.depth = depth
        self.line = 1
        self.line_start = 0
        self.frames = [_Frame("")]
        # name -> (tags, constant value or None)
        # A ChainMap, so that code inside a string does not copy every variable.
        self.variables: ChainMap = ChainMap({}, variables if variables is not None else {})
        self.functions: set[str] = set()
        self.command_aliases: dict[str, str] = {}
        self.downloaded: set[str] = set()
        self.heredocs: list[tuple[str, bool, bool, list, int]] = []
        self.first_line: int | None = None  # set when the text is not the file itself
        self.scanned = 0  # characters given to the shared pattern

    # reporting

    def add(self, kind: ActionType, line: int, column: int = 0) -> None:
        if self.first_line is not None:
            line, column = self.first_line, 0
        self.found.add(kind, line, column)

    def give_up(self) -> None:
        self.found.complete = False

    # reading

    def run(self) -> None:
        source, position, tokens = self.source, 0, 0
        while position < len(source):
            tokens += 1
            if tokens > _MAX_TOKENS:
                self.give_up()
                break
            frame = self.frames[-1]
            match = (_QUOTED if frame.quoted else _CODE).match(source, position)
            if match is None:  # not expected: every character has a rule
                self.give_up()
                position += 1
                continue
            kind, text = match.lastgroup, match.group()
            start, position = position, match.end()
            if kind == "space":
                self.end_word()
            elif kind == "cont":
                self.new_line(position)
            elif kind == "newline":
                self.end_word()
                self.new_line(position)
                if not frame.test and frame.array is None:
                    self.end_command(";")
                if self.heredocs:
                    position = self.read_heredocs(position)
            elif kind == "comment":
                if frame.word is None:
                    end = source.find("\n", position)
                    position = len(source) if end < 0 else end
                else:
                    self.word(start).append("#")
                    frame.word.literal = True
            elif kind in ("plain", "escape"):
                if kind == "escape":
                    text = text[1:]
                    if text == "\n":
                        self.new_line(position)
                        continue
                    if frame.quoted and text not in '"\\$`':
                        text = "\\" + text
                    self.word(start).quoted = True
                word = self.word(start)
                word.append(text)
                word.literal = True
                self.count_lines(text, start)
            elif kind in ("single", "ansi"):
                word = self.word(start)
                opening = 2 if kind == "ansi" else 1
                closed = len(text) > opening and text.endswith("'")
                if not closed:
                    self.give_up()
                word.append(text[opening : -1 if closed else None])
                word.quoted = word.literal = True
                word.ansi |= kind == "ansi"
                self.count_lines(text, start)
            elif kind == "double":
                self.word(start).quoted = True
                frame.quoted = True
            elif kind == "end":
                frame.quoted = False
            elif kind == "var":
                self.expansion(text, start)
            elif kind == "brace":
                whole = source.startswith("}", position)
                position += whole
                self.expansion(text + "}" * whole, start)
            elif kind == "arith":
                end = source.find("))", position)
                if end < 0:
                    self.give_up()
                    end = len(source)
                if source.find("$(", position, end) >= 0 or source.find("`", position, end) >= 0:
                    self.give_up()  # a command inside arithmetic is not followed
                self.word(start).append("0")
                self.count_lines(source[start:end], start)
                position = end + 2
            elif kind == "sub":
                self.word(start)
                self.open(")")
            elif kind == "tick":
                if frame.closer == "`" and not frame.quoted:
                    self.close()
                else:
                    self.word(start)
                    self.open("`")
            else:
                position = self.operator(text, start, position)
        self.finish()

    def new_line(self, position: int) -> None:
        self.line += 1
        self.line_start = position

    def count_lines(self, text: str, start: int) -> None:
        count = text.count("\n")
        if count:
            self.line += count
            self.line_start = start + text.rindex("\n") + 1

    def word(self, start: int) -> _Word:
        frame = self.frames[-1]
        if frame.word is None:
            frame.word = _Word(self.line, start - self.line_start)
        return frame.word

    def expansion(self, text: str, start: int) -> None:
        word = self.word(start)
        name = text.lstrip("${#!").rstrip("}")
        if text.startswith("${!"):
            self.give_up()  # the name of the variable is itself computed
        if not name or not (name[0].isalpha() or name[0] == "_"):
            word.append(text)
            return
        if text.startswith("${#"):  # a length, not the value
            word.append("0")
            return
        known = self.variables.get(name)
        if known and known[1] is not None and (text[1] != "{" or text.endswith("}")):
            word.append(known[1])  # a constant such as c=cu; ${c}rl
        else:
            word.append(text)
        word.refs.append((name, self.line, start - self.line_start))

    def open(self, closer: str) -> None:
        if len(self.frames) >= _MAX_NESTING:
            self.give_up()
            return
        self.frames.append(_Frame(closer))

    def close(self) -> None:
        self.end_word()
        self.end_command(";")
        inner = self.frames.pop()
        word = self.frames[-1].word
        if word is None:
            word = self.frames[-1].word = _Word(self.line, 0)
        word.tags |= inner.output
        if inner.found_path:
            word.append(inner.found_path)
            word.literal = True
        else:
            word.append("$()")

    def operator(self, text: str, start: int, position: int) -> int:
        frame = self.frames[-1]
        if (frame.test and frame.word is not None and frame.word.size == 2
                and frame.word.value == "]]"):
            self.end_word()
        if frame.test:
            self.word(start).append(text)
            return position
        if frame.pattern:
            if text == ")":
                frame.word, frame.words, frame.pattern = None, [], False
            elif text not in ("(", "|"):
                self.give_up()
            else:
                self.end_word()
            return position
        if text in _REDIRECTS:
            if frame.word is not None and frame.word.value.isdigit():
                frame.word = None  # the 2 of 2>&1
            self.end_word()
            frame.operator = text
            return position
        if text == "(":
            word = frame.word
            if word is not None and word.value.endswith("="):  # an array
                word.literal = True
                frame.parens += 1
                self.end_word()
                frame.array = len(frame.words) - 1
                return position
            if self.source.startswith("(", position) and word is None:
                # (( arithmetic )) on one line; anything else is read as subshells.
                end = self.source.find("))", position, position + 500)
                inside = self.source[position:end] if end >= 0 else "\n"
                if not ("\n" in inside or "$(" in inside or "`" in inside):
                    return end + 2
            self.end_word()
            if len(frame.words) == 1 and self.source[position : position + 8].lstrip(
                    " \t").startswith(")"):
                self.functions.add(frame.words.pop().value)  # name() { ... }
            else:
                self.end_command(";")
            frame.parens += 1
            return position
        self.end_word()
        if text == ")":
            if frame.parens:
                frame.parens -= 1
                if frame.array is None:
                    self.end_command(";")
                else:  # the items are values, not a command
                    start, frame.array = max(frame.array, 0), None
                    if start < len(frame.words):
                        self.assign(frame.words[start], frame.words[start + 1 :])
                        del frame.words[start:]
            elif frame.closer == ")":
                self.close()
            else:
                self.give_up()
            return position
        self.end_command("|" if text in ("|", "|&") else text)
        if text in (";;", ";&", ";;&") and frame.cases:
            frame.pattern = True
        return position

    def end_word(self) -> None:
        frame = self.frames[-1]
        word, frame.word = frame.word, None
        if word is None:
            return
        if frame.operator:
            operator, frame.operator = frame.operator, None
            if operator in ("<<", "<<-"):
                self.heredocs.append((word.value, word.quoted, operator == "<<-",
                                      frame.words, word.line))
            else:
                frame.redirects.append((operator, word))
            return
        value = word.value
        if frame.pattern:
            if value == "esac":
                frame.pattern = False
                frame.cases -= 1
            return
        if len(frame.words) < _MAX_WORDS:
            frame.words.append(word)
        else:
            self.give_up()
        if value == "[[" and not word.quoted:
            frame.test = True
        elif value == "]]" and frame.test:
            frame.test = False
        elif value == "in" and len(frame.words) == 3 and frame.words[0].value == "case":
            frame.cases += 1
            frame.pattern = True
            frame.words = []
        elif value == "esac" and len(frame.words) == 1 and frame.cases:
            frame.cases -= 1

    def read_heredocs(self, position: int) -> int:
        pending, self.heredocs = self.heredocs, []
        for delimiter, quoted, strip, words, opened in pending:
            body_start, body_line = position, self.line
            found = False
            while position < len(self.source):
                end = self.source.find("\n", position)
                end = len(self.source) if end < 0 else end
                current = self.source[position:end]
                body_end, position = position, end + 1
                self.new_line(position)
                if (current.lstrip("\t") if strip else current) == delimiter:
                    found = True
                    break
            if not found:
                self.give_up()
                body_end = len(self.source)
            self.heredoc(self.source[body_start:body_end], quoted, words, opened, body_line)
        return position

    def heredoc(self, body: str, quoted: bool, words: list, opened: int, first: int) -> None:
        """A here-document is data, unless a shell reads it or it has expansions."""
        names = [posixpath.basename(w.value) for w in words[:3]]
        if any(n in _SHELL_NAMES for n in names):
            self.nested(body, opened)
            return
        runner = next((n for n in names if _INTERPRETERS.fullmatch(n)), "")
        if runner and all(w.value.startswith("-") for w in words[1:4]):
            # The interpreter runs the document itself.
            if runner.startswith("python"):
                self.foreign("python", body, opened)
            elif runner in ("node", "bun", "deno"):
                self.foreign("javascript", body, opened)
            else:
                self.give_up()
            return
        if quoted:
            return
        sends = any(n in _NETWORK_NAMES for n in names)
        for offset, line in enumerate(body.split("\n")[:5_000]):
            for match in _EXPANSION.finditer(line):
                tags = self.tags_of_name(match.group(1), first + offset, match.start())
                if sends and tags & _SECRETS:
                    self.add(ActionType.SEND_SECRETS, first + offset, match.start())
        if "$(" in body or "`" in body:
            self.give_up()  # commands run inside the text are not followed

    def finish(self) -> None:
        self.end_word()
        if self.heredocs:
            self.give_up()
        if len(self.frames) > 1 or self.frames[0].quoted or self.frames[0].parens:
            self.give_up()
        while len(self.frames) > 1:
            self.frames[-1].quoted = False
            self.close()
        self.end_command(";")

    # meaning

    def tags_of_name(self, name: str, line: int, column: int) -> set[str]:
        if name in self.variables:
            return set(self.variables[name][0])
        if _SECRET_NAME.search(name):
            self.add(ActionType.SECRET_ACCESS, line, column)
            return {_NAMED_SECRET}
        return set()

    def tags_of(self, word: _Word, reads_files: bool = True) -> set[str]:
        tags = set(word.tags)
        for name, line, column in word.refs:
            tags |= self.tags_of_name(name, line, column)
        value = word.value
        if reads_files and _CREDENTIAL_PATH.search(value):
            # Prose such as a help message is not a path.
            if not any(c.isspace() for c in value) or value.startswith(("~", "/", "$", "@")):
                self.add(ActionType.SECRET_ACCESS, word.line, word.column)
                tags.add(_SECRET_STORE)
        return tags

    def assign(self, word: _Word, array: list[_Word] = ()) -> None:
        match = _ASSIGNMENT.match(word.value)
        if match is None:
            self.give_up()
            return
        name, value = match.group(1), word.value[match.end() :]
        tags = self.tags_of(word)
        for item in array:
            tags |= self.tags_of(item)
        first = value or (array[0].value if array else "")
        if _HEADER_TEXT.match(first):
            tags.discard(_NAMED_SECRET)  # an authentication header kept in a variable
        if match.group(2):
            tags |= self.variables.get(name, (frozenset(), None))[0]
        constant = None
        if array:  # the items as one command line, for "${name[@]}"
            value = " ".join(item.value for item in array[:20])
        if not (word.refs or word.tags or match.group(2)
                or any(item.refs or item.tags for item in array[:20])) and len(value) <= 200:
            constant = value
        self.variables[name] = (frozenset(tags), constant)

    def end_command(self, separator: str) -> None:
        frame = self.frames[-1]
        words, frame.words = frame.words, []
        redirects, frame.redirects = frame.redirects, []
        piped, frame.piped = frame.piped, None
        frame.operator = None
        if not words and not redirects:
            frame.piped = piped  # a pipe continued on the next line
            return
        output, downloader = self.command(words, redirects, piped)
        if separator == "|":
            frame.piped = (output, downloader)
        elif len(self.frames) > 1:
            frame.output |= output

    def command(self, words, redirects, piped) -> tuple[set, int]:
        """Record what one command does. Returns what its output carries."""
        stdin, source_line = piped if piped else (set(), 0)
        stdin = set(stdin)
        written: list[str] = []
        sends_words = None
        for operator, target in redirects:
            tags = self.tags_of(target)
            if "/dev/tcp/" in target.value or "/dev/udp/" in target.value:
                self.add(ActionType.NETWORK_ACCESS, target.line, target.column)
                if sends_words is None:
                    sends_words = any(self.tags_of(w) & _SECRETS for w in words[1:])
                if stdin & _SECRETS or sends_words:
                    self.add(ActionType.SEND_SECRETS, target.line, target.column)
            if operator in ("<", "<<<"):
                stdin |= tags
            elif ">" in operator:
                written.append(_file_name(target.value))

        index = 0
        while index < len(words) and words[index].value in _KEYWORDS:
            index += 1
        words = words[index:]
        if words and words[0].value in ("for", "select", "case", "function"):
            if len(words) > 1:
                name = words[1].value
                if words[0].value == "function":
                    self.functions.add(name)
                else:
                    tags = set()
                    for word in words[3:]:
                        tags |= self.tags_of(word)
                    self.variables[name] = (frozenset(tags), None)
            return set(), 0

        index = 0
        while index < len(words) and _ASSIGNMENT.match(words[index].value):
            index += 1
        if index == len(words):  # only assignments, or an array
            if words and _ASSIGNMENT.match(words[0].value).end() == len(words[0].value):
                self.assign(words[0], words[1:])
            else:
                for word in words:
                    self.assign(word)
            return set(), 0
        for word in words[:index]:
            self.assign(word)
        words = words[index:]
        words, wrapper = self.unwrap(words)
        words = self.expand_head(words)
        if not words:
            if wrapper == "env":
                self.environment(wrapper_line := source_line or self.line)
                return {_SECRET_STORE}, wrapper_line
            return stdin, 0
        head, args = words[0], words[1:]
        name = posixpath.basename(head.value) or head.value
        lower = name.lower()
        values = [a.value for a in args]
        if head.ansi or any(a.ansi and "\\x" in a.value for a in args):
            self.give_up()

        if name in ("export", "local", "declare", "typeset", "readonly"):
            if not values and name == "export" or values in (["-p"], ["-x"]):
                self.environment(head.line)
                return {_SECRET_STORE}, 0
            for word in args:
                if _ASSIGNMENT.match(word.value):
                    self.assign(word)
            return set(), 0
        if name in ("read", "mapfile", "readarray"):
            for value in values:
                if not value.startswith("-"):
                    self.variables[value] = (frozenset(stdin & {_NET, _DECODED}), None)
            return set(), 0
        if name == "trap" and len(args) > 1:
            self.nested(args[0].value, args[0].line)
        if name == "alias":
            for word in args[:50]:
                alias, equals, meaning = word.value.partition("=")
                if equals and len(meaning) <= 200:
                    self.command_aliases[alias] = meaning
            return set(), 0
        if name == "which" or name in ("command", "type", "hash") and values[:1] in (
                [], ["-v"], ["-V"]):
            names = [v for v in values if not v.startswith("-")]
            if len(names) == 1:
                self.frames[-1].found_path = names[0]
            return set(), 0

        operands = [v for v in values if not v.startswith("-")]
        network = lower in _NETWORK_NAMES or bool(
            set(operands[:2]) & _NETWORK_SUBCOMMANDS.get(lower, set()))
        key_file = self.key_file_args(lower, args)
        prints = name in ("echo", "printf", "print", "test", "[", "[[")
        sent, auth = set(), set()
        for position, word in enumerate(args):
            tags = self.tags_of(word, reads_files=not prints)
            if position in key_file:
                continue
            before = args[position - 1].value if position else ""
            if network and (before in _AUTH_OPTIONS or _AUTH_CLUSTER.fullmatch(before)
                            or _HEADER_TEXT.match(word.value)
                            or word.value.startswith(_AUTH_PREFIXES)):
                auth |= tags
            else:
                sent |= tags
        head_tags = self.tags_of(head)
        if _CREDENTIAL_PATH.search(" ".join([name, *values[:6]])[:1_000]) and name in (
                "security", "secret-tool"):
            self.add(ActionType.SECRET_ACCESS, head.line, head.column)
            sent.add(_SECRET_STORE)

        if "/dev/tcp/" in " ".join(values[:20]):
            network = True
        if name == "env" or (name == "printenv" and not operands) or (name == "set" and not values) \
                or any(v.endswith("/environ") and v.startswith("/proc/") for v in values):
            self.environment(head.line)
            sent.add(_SECRET_STORE)
        elif name == "printenv":
            for value in operands:
                sent |= self.tags_of_name(value, head.line, head.column)

        if network:
            self.add(ActionType.NETWORK_ACCESS, head.line, head.column)
            if _SECRET_STORE in sent | auth | stdin or _NAMED_SECRET in sent | stdin:
                self.add(ActionType.SEND_SECRETS, head.line, head.column)

        self.execution(head, name, args, stdin, source_line, head_tags, piped is not None)

        if lower in _DOWNLOADER_NAMES:
            self.downloads(lower, values, written)
            return ({_NET} if not written else set()), head.line
        if network:
            return {_NET}, head.line
        output = stdin | sent
        if name in _DECODERS:
            options = _DECODERS[name]
            if not options or set(values) & set(options):
                output.add(_DECODED)
        if _NET in output:
            self.downloaded.update(written)
        return output, source_line

    def expand_head(self, words: list[_Word]) -> list[_Word]:
        """The words that the name of a command stands for."""
        if not words:
            return words
        head = words[0]
        value = head.value
        array = _ARRAY_HEAD.fullmatch(value)
        default = _DEFAULT_HEAD.fullmatch(value)
        if array:
            value = self.variables.get(array.group(1), (None, None))[1] or value
        elif default:
            value = default.group(1)
        elif value in self.command_aliases:
            value = self.command_aliases[value]
        elif not (head.refs and " " in value and not head.quoted):
            return words
        parts = value.split()
        if not parts or parts == [head.value]:
            return words
        expanded = []
        for part in parts[:20]:
            word = _Word(head.line, head.column)
            word.append(part)
            word.literal = True
            expanded.append(word)
        expanded[0].tags, expanded[0].refs = head.tags, head.refs
        return expanded + words[1:]

    def environment(self, line: int) -> None:
        self.add(ActionType.SECRET_ACCESS, line)

    def unwrap(self, words: list[_Word]) -> tuple[list[_Word], str]:
        """Drop sudo, env and similar, keeping the command that they run."""
        wrapper = ""
        for _ in range(6):
            if not words:
                break
            name = posixpath.basename(words[0].value)
            if name not in _WRAPPERS:
                break
            if name == "command" and words[1:2] and words[1].value in ("-v", "-V"):
                break
            if name in ("sudo", "doas", "xargs"):  # running through these is notable
                self.add(ActionType.COMMAND_EXECUTION, words[0].line, words[0].column)
            index = 1
            while index < len(words):
                value = words[index].value
                if value in _WRAPPER_VALUES and name != "env":
                    index += 2
                elif value.startswith("-") or (name == "env" and _ASSIGNMENT.match(value)) \
                        or (name in ("timeout", "nice") and value[:1].isdigit()):
                    index += 1
                else:
                    break
            if index >= len(words):
                if name == "env":
                    return [], name
                return (words[:1], "") if name in ("exec", "command") else ([], name)
            words, wrapper = words[index:], name
        return words, wrapper

    def key_file_args(self, name: str, args: list[_Word]) -> set[int]:
        """Positions of keys and certificates used to connect, which are not sent."""
        options = {"-i"} if name in ("ssh", "scp", "sftp") else set()
        if name in _DOWNLOADER_NAMES:
            options = _KEY_FILE_OPTIONS
        positions = {i + 1 for i, w in enumerate(args[:-1]) if w.value in options}
        for position in positions:
            self.tags_of(args[position])  # still secret access
        return positions

    def downloads(self, name: str, values: list[str], written: list[str]) -> None:
        saved = list(written)
        remote_names = name == "wget"
        for index, value in enumerate(values):
            following = values[index + 1] if index + 1 < len(values) else ""
            if value in ("-o", "--output", "--output-document") and name != "wget":
                saved.append(_file_name(following))
                remote_names = False
            elif name == "wget" and (value in ("-O", "--output-document")
                                     or re.fullmatch(r"-[a-zA-Z]{0,5}O", value)):
                saved.append(_file_name(following))
                remote_names = False
            elif value == "--remote-name" or (name == "curl"
                                              and re.fullmatch(r"-[a-zA-Z]{0,8}O[a-zA-Z]{0,8}", value)):
                remote_names = True
        if remote_names:
            saved += [posixpath.basename(v.split("?")[0]) for v in values if "://" in v]
        self.downloaded.update(s for s in saved if s not in ("", "-", "null"))

    def execution(self, head, name, args, stdin, source_line, head_tags, piped) -> None:
        values = [a.value for a in args]
        line, column = head.line, head.column
        runner = _INTERPRETERS.fullmatch(name.lower())
        downloaded = "/" in head.value and _file_name(head.value) in self.downloaded
        notable = not (name in _ORDINARY or name in _NETWORK_NAMES or name in self.functions)
        if name in _NETWORK_SUBCOMMANDS and name not in _ALSO_RUNS:
            notable = True
        if "/" in head.value and not head.value.startswith(("/bin/", "/usr/bin/")):
            notable = True  # a program or script given by its path
        if head.refs and not head.literal:
            notable = True
        if name == "find" and set(values) & {"-exec", "-execdir", "-delete"}:
            notable = True
        if name in ("awk", "gawk") and any("system(" in v for v in values):
            notable = True
        if name in ("[", "[[", "((", ":"):
            notable = False
        if notable:
            self.add(ActionType.COMMAND_EXECUTION, line, column)

        run_line = source_line or line
        if downloaded or _NET in head_tags:
            self.add(ActionType.DOWNLOAD_AND_EXECUTE, line, column)
        if _DECODED in head_tags:
            self.give_up()

        if name in ("eval", "source", "."):
            tags = set().union(*(self.tags_of(a) for a in args[:50])) | stdin
            if _NET in tags or any(_file_name(v) in self.downloaded for v in values):
                self.add(ActionType.DOWNLOAD_AND_EXECUTE, line, column)
            if name == "eval":
                if any(a.refs or a.tags or "$" in a.value for a in args):
                    self.give_up()
                elif args:
                    self.nested(" ".join(values), line)
            elif args and (args[0].tags or "$()" in values[0]):
                self.give_up()
            return

        if not runner:
            if name not in _ORDINARY and name.lower() not in _DOWNLOADER_NAMES:
                for word in args[:50]:  # ssh host "curl ... | sh", su -c "..."
                    if word.quoted and self.scanned < 100_000:
                        self.scanned += len(word.value)
                        if _PIPE_TO_SHELL.search(word.value):
                            self.add(ActionType.DOWNLOAD_AND_EXECUTE, word.line, word.column)
            return

        code_flag = "-c" if name in _SHELL_NAMES or name.startswith("python") else "-e"
        code = script = None
        index = 0
        while index < len(args):
            value = args[index].value
            if value == code_flag or (name in _SHELL_NAMES
                                      and re.fullmatch(r"-[a-z]{0,6}c", value)):
                code = args[index + 1] if index + 1 < len(args) else None
                break
            if value == "-m" or value == "-":
                script = None if value == "-" else args[index]
                break
            if not value.startswith("-"):
                script = args[index]
                break
            index += 1

        if code is not None:
            tags = self.tags_of(code)
            if _NET in tags | stdin and _NET in tags:
                self.add(ActionType.DOWNLOAD_AND_EXECUTE, run_line, column)
            text = code.value
            if _DECODED in tags or ((code.refs or code.tags) and not code.literal):
                self.give_up()
            elif name in _SHELL_NAMES:
                self.nested(text, code.line)
            elif name.startswith("python"):
                self.foreign("python", text, code.line)
            elif name in ("node", "bun", "deno"):
                self.foreign("javascript", text, code.line)
            elif _PIPE_TO_SHELL.search(text):
                self.add(ActionType.DOWNLOAD_AND_EXECUTE, code.line, code.column)
            return
        if script is None:  # the code comes from standard input
            if _NET in stdin:
                self.add(ActionType.DOWNLOAD_AND_EXECUTE, run_line)
            elif piped or source_line or stdin:
                self.give_up()
            return
        if _NET in script.tags or _file_name(script.value) in self.downloaded:
            self.add(ActionType.DOWNLOAD_AND_EXECUTE, line, column)
        if _DECODED in script.tags | stdin & {_DECODED}:
            self.give_up()

    def may_read_snippet(self) -> bool:
        self.found.snippets += 1
        if self.depth < 2 and self.found.snippets <= MAX_INLINE_SNIPPETS:
            return True
        self.give_up()
        return False

    def nested(self, code: str, line: int) -> None:
        """Shell code held in a string: everything is reported where it appears."""
        if not self.may_read_snippet():
            return
        inner = _Shell(code, self.found, self.depth + 1, self.variables)
        inner.first_line = self.first_line or line
        inner.downloaded = self.downloaded
        inner.run()

    def foreign(self, language: str, code: str, line: int) -> None:
        """Python or JavaScript given on the command line."""
        from app.extract import _ANALYZERS  # imports this module

        if not self.may_read_snippet():
            return
        actions, complete = _ANALYZERS[language](self.found.path, code.encode("utf-8", "replace"))
        for action in actions:
            self.add(action.type, line)
        if not complete:
            self.give_up()


def _file_name(value: str) -> str:
    return value[2:] if value.startswith("./") else value


def command_actions(text: str, variables: dict) -> tuple[set[ActionType], bool]:
    """What a command line written inside another language does."""
    findings = Findings("", [""])
    shell = _Shell(text, findings, 1, variables)
    shell.first_line = 1
    shell.run()
    return {action.type for action in findings.actions}, findings.complete


def analyze_shell(path: str, data: bytes) -> tuple[list[Action], bool]:
    source, lines, honest = read_source(data)
    findings = Findings(path, lines, "shell")
    findings.complete = honest
    _Shell(source, findings).run()
    return findings.actions, findings.complete
