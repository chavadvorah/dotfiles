"""Claude Code hooks for Bash and PowerShell commands, on every OS.

pre  (PreToolUse): exit 2 (block) on
     - a foreground command with a timeout over 2 minutes;
     - foreground waiting: a sleep of 30 s or more, or a loop that sleeps
       (Monitor, background tasks and their exit notifications replace polling);
     - multi-line or long inline code passed via powershell -Command, pwsh -c,
       bash -c, sh -c, python -c, node -e and the like (quoting breaks between layers);
     - an unquoted heredoc (<<EOF expands $ and backticks; <<'EOF' is allowed);
     - an in-place rewrite that truncates a file the same code read: Python
       open(p, "w") / Path.write_text after reading p, Set-Content / Out-File /
       > / tee onto a file read earlier. Checked in the command, inline -c code,
       heredoc and here-string bodies, and scripts in the temp dir that the
       command runs. Writes to other files (temp file + os.replace) pass.
post (PostToolUse): on a parse/quoting error, add a reminder. Never blocks.

Internal errors allow the command. Tests: test_shell_guard.py.
"""
import ast
import json
import os
import re
import sys
import tempfile
import warnings
from pathlib import Path

LIMIT_MS = 120_000   # shell tools' default timeout
INLINE_MAX = 150     # max inline payload length
SLEEP_MAX_S = 30     # longest foreground sleep allowed

# Sleep at command position only, so text like `-m "drop sleep 60"` doesn't match.
_CMD_POS = r"(?:^|[;&|({\n]|\b(?:do|then|else)\b)\s*"
SLEEP = re.compile(
    _CMD_POS + r"""
    (?:
        sleep\s+(?P<sh>\d+(?:\.\d+)?)(?P<unit>[smhd]?)\b
      | start-sleep(?:\s+-s(?:econds)?)?\s+(?P<ps>\d+(?:\.\d+)?)\b
      | start-sleep\s+-m(?:illiseconds)?\s+(?P<ms>\d+)\b
      | timeout(?:\.exe)?\s+/t\s+(?P<cmd>\d+)\b
    )""",
    re.I | re.X,
)
SLEEP_ANY = re.compile(_CMD_POS + r"(?:sleep|start-sleep|timeout(?:\.exe)?\s+/t)\b", re.I)
LOOP = re.compile(r"(?:^|[;&|(\n])\s*(?:while|until|for|foreach|do)\b", re.I)
UNIT_S = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}

# Quoted heredoc and here-string bodies are literal content; excluded from matching.
HEREDOC = re.compile(r"<<-?\s*(['\"])(\w+)\1.*?^\s*\2\s*$", re.S | re.M)
HERESTRING = re.compile(r"@'\r?\n.*?^'@|@\"\r?\n.*?^\"@", re.S | re.M)
# << then an unquoted word, at a word start; not <<< here-strings or $((a<<b)) shifts.
UNQUOTED_HEREDOC = re.compile(r"(?:^|[\s;&|(])<<(?!<)-?\s*[A-Za-z_]")

INLINE = re.compile(
    r"""(?ix)
    (?:^|[\s;&|(`'"])
    (?:
        (?:powershell|pwsh)(?:\.exe)?(?:\s+-\w+(?:\s+(?!-)\S+)?)*?\s+-c(?:ommand)?
      | (?:bash|sh|zsh)(?:\.exe)?\s+(?:-\w+\s+)*-c
      | (?:python[0-9.]*|py)(?:\.exe)?\s+(?:-\w+\s+)*-c
      | (?:node|perl|ruby)(?:\.exe)?\s+(?:-\w+\s+)*-e
    )
    \s+(?P<payload>[\s\S]*)
    """
)

PARSE_ERRORS = re.compile(
    r"unexpected EOF while looking for matching"
    r"|syntax error near unexpected token"
    r"|here-document at line \d+ delimited by end-of-file"
    r"|ParserError"
    r"|positional parameter cannot be found that accepts argument"
    r"|The string is missing the terminator"
    r"|Missing closing '\}'"
    r"|unterminated string literal"
    r"|SyntaxError: (?:unexpected character after line continuation|EOL while scanning)"
)


def inline_arg(rest):
    """Inline code at the start of `rest`: the full quoted string, else the first line."""
    if rest[:1] in ("'", '"'):
        q = rest[0]
        m = re.match(q + r"((?:\\.|(?!" + q + r").)*)" + q, rest, re.S)
        return m.group(1) if m else rest[1:]  # unterminated: everything after
    return rest.split("\n", 1)[0]


WAIT_HINT = (
    "Don't wait in the foreground: run it with run_in_background: true (you are notified "
    "when it exits), and to follow progress arm Monitor on its log with a filter for "
    "milestones, success, failures and stalls. Meanwhile do other ready work, or end the "
    "turn (CLAUDE.md)."
)


def sleep_seconds(m):
    if m.group("sh"):
        return float(m.group("sh")) * UNIT_S[m.group("unit").lower()]
    if m.group("ps"):
        return float(m.group("ps"))
    if m.group("ms"):
        return int(m.group("ms")) / 1000
    return float(m.group("cmd"))


# ─── In-place rewrites ──────────────────────────────────────────────────────
# open(p, "w") empties p before it checks its other arguments or writes a byte:
# a bad newline= or encoding= then leaves a file that the code had read empty.

REWRITE_HINT = (
    "the file is emptied before the write, so any error leaves it empty or partial. "
    "Write to a temp file in the same folder, then replace the original with it "
    "(Python: write p + '.tmp', then os.replace(p + '.tmp', p); PowerShell: "
    "Set-Content $tmp, then Move-Item -Force $tmp $p), or use Edit (CLAUDE.md)."
)
NULL_FILES = {"$null", "/dev/null", "nul", "null"}
PY_MODE = re.compile(r"[rwxabtU+]+")
PATH_WRAPPERS = {"Path", "PurePath", "WindowsPath", "PosixPath", "str"}

_TOK = r"""(?:"[^"\n]*"|'[^'\n]*'|[^\s;&|<>(),'"]+)"""
TOKEN = re.compile(_TOK)
STATEMENT = re.compile(r"\n|;|&&|\|\|")
ARITHMETIC = re.compile(r"\(\((?:[^()\n]|\([^()\n]*\))*\)\)")
# > and 1> truncate; >>, 2>, >&, =>, -> and >= are something else.
REDIRECT = re.compile(r"(?<![<>&=\-\d])[1*]?>(?![>&|=])\s*(" + _TOK + ")")
WRITE_CMD = re.compile(r"(?<![\w-])(?:Set-Content|Out-File|Tee-Object|tee)\b([^|;\n]*)", re.I)
GET_CONTENT = re.compile(r"(?<![\w-])(?:Get-Content|gc)\b([^|;\n)]*)", re.I)
ASSIGNED_READ = re.compile(r"=\s*\(?\s*(?:cat|type)\s+([^|;\n)]*)", re.I)
READ_ALL = re.compile(r"ReadAll(?:Text|Lines|Bytes)\(\s*(" + _TOK + ")", re.I)
WRITE_ALL = re.compile(r"WriteAll(?:Text|Lines|Bytes)\(\s*(" + _TOK + ")", re.I)
PATH_FLAGS = {"-path", "-filepath", "-literalpath", "-pspath"}
VALUE_FLAGS = {"-value", "-encoding", "-width", "-stream", "-delimiter", "-inputobject",
               "-variable", "-filter", "-include", "-exclude", "-credential"}
APPEND_FLAGS = {"-a", "--append", "-append"}

# Quoted heredocs with the line that starts them (to tell shell scripts from other text).
HEREDOC_PARTS = re.compile(
    r"^(?P<intro>[^\n]*?)<<-?\s*(['\"])(?P<tag>\w+)\2(?P<rest>[^\n]*)\n(?P<body>.*?)^\s*(?P=tag)\s*$",
    re.S | re.M,
)
HERESTRING_BODY = re.compile(r"@(['\"])\r?\n(.*?)^\1@", re.S | re.M)
SHELL_INTRO = re.compile(r"\b(?:bash|sh|zsh|pwsh|powershell)\b|\.(?:sh|bash|ps1)\b", re.I)
SCRIPT_RUN = re.compile(
    r"""(?ix)(?:^|[\s;&|(])(?:python[0-9.]*|py|pwsh|powershell|bash|sh|&|\.)(?:\.exe)?\s+(?:[^\s;&|]+\s+)*?
    (?P<path>"[^"\n]+\.(?:py|ps1|sh)"|'[^'\n]+\.(?:py|ps1|sh)'|[^\s;&|"']+\.(?:py|ps1|sh))(?=$|[\s;&|)])"""
)
SCRIPT_MAX = 1_000_000


def norm(path):
    """Comparable form of a path or variable token."""
    p = path.strip().strip("'\"").replace("\\", "/").lower()
    m = re.match(r"/([a-z])/", p)  # Git Bash /c/...
    return f"{m.group(1)}:/{p[3:]}" if m else p


def _temp_roots():
    dirs = {tempfile.gettempdir(), os.environ.get("TEMP", ""), os.environ.get("TMP", "")}
    return tuple({norm(d).rstrip("/") + "/" for d in dirs if d} | {"/tmp/"})


TEMP_ROOTS = _temp_roots()


def is_temp(path):
    return norm(path).startswith(TEMP_ROOTS)


def _call_name(func):
    if isinstance(func, ast.Name):
        return func.id
    return func.attr if isinstance(func, ast.Attribute) else None


def _open_mode(call, pos):
    """Literal mode of an open() call (mode at args[pos]), or None when unknown."""
    if len(call.args) > pos:
        m = call.args[pos]
    else:
        m = next((k.value for k in call.keywords if k.arg == "mode"), None)
        if m is None:
            return "r"
    if isinstance(m, ast.Constant) and isinstance(m.value, str) and PY_MODE.fullmatch(m.value):
        return m.value
    return None


def _path_key(node):
    """Key for a path expression; Path(x) and str(x) count as x."""
    while (isinstance(node, ast.Call) and len(node.args) == 1 and not node.keywords
           and _call_name(node.func) in PATH_WRAPPERS):
        node = node.args[0]
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return "str:" + norm(node.value), node.value
    return ast.dump(node), None


def py_rewrite(code):
    """A path the Python code reads and later reopens with a truncating write, else None."""
    try:
        with warnings.catch_warnings():  # e.g. invalid escape sequences
            warnings.simplefilter("ignore")
            tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return None
    reads, writes = {}, []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f, name = node.func, _call_name(node.func)
        if name == "open":
            if isinstance(f, ast.Attribute) and not (
                    isinstance(f.value, ast.Name) and f.value.id in ("io", "codecs")):
                target, mode = f.value, _open_mode(node, 0)  # Path.open(mode)
            elif node.args:
                target, mode = node.args[0], _open_mode(node, 1)
            else:
                continue
            if mode is None:
                continue
            kind = "w" if "w" in mode else "r" if ("r" in mode or "+" in mode) else None
        elif name in ("read_text", "read_bytes") and isinstance(f, ast.Attribute):
            target, kind = f.value, "r"
        elif name in ("write_text", "write_bytes") and isinstance(f, ast.Attribute):
            target, kind = f.value, "w"
        else:
            continue
        key, literal = _path_key(target)
        pos = (node.lineno, node.col_offset)
        if kind == "r":
            reads[key] = min(reads.get(key, pos), pos)
        elif kind == "w" and not (literal and is_temp(literal)):
            writes.append((key, pos, target))
    for key, pos, target in writes:
        if key in reads and reads[key] < pos:
            return ast.unparse(target)
    return None


def _args(text):
    return [t for t in TOKEN.findall(text) if not t.startswith("-")]


def _mask(text):
    """Text with quoted strings, comments and (( )) arithmetic blanked, same length,
    so a > or tee inside a sed pattern or a comparison isn't taken for a write.
    Quotes may span lines (commit messages, python -c "...")."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c in "'\"":
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if c == '"' and text[j] == "\\" else 1
            j = min(j, n - 1)
            out.append(c + "x" * (j - i - 1) + (text[j] if j > i else ""))
            i = j + 1
        elif c == "#" and (i == 0 or text[i - 1] in " \t\n;"):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        else:
            out.append(c)
            i += 1
    return ARITHMETIC.sub(lambda m: "(" + "x" * (len(m.group(0)) - 2) + ")", "".join(out))


def _write_targets(stmt, masked):
    """(position, target) of each truncating write in one shell statement."""
    for rx in (REDIRECT, WRITE_ALL):
        for m in rx.finditer(masked):
            yield m.start(), stmt[m.start(1):m.end(1)]
    for m in WRITE_CMD.finditer(masked):
        toks = TOKEN.findall(stmt[m.start(1):m.end(1)])
        low = [t.lower() for t in toks]
        if APPEND_FLAGS & set(low):
            continue
        target, skip = None, False
        for i, t in enumerate(low):
            if t in PATH_FLAGS and i + 1 < len(toks):
                target = toks[i + 1]
                break
            if skip:
                skip = False
            elif t in VALUE_FLAGS:
                skip = True
            elif not t.startswith("-") and target is None:
                target = toks[i]
        if target:
            yield m.start(), target


def shell_rewrite(text):
    """A file the shell text reads and then truncates with a write, else None."""
    masked = _mask(text)
    reads = set()  # read into a variable by earlier statements (PowerShell)
    bounds = [0] + [i for m in STATEMENT.finditer(masked) for i in m.span()] + [len(text)]
    for a, b in zip(bounds[::2], bounds[1::2]):
        stmt, mstmt = text[a:b], masked[a:b]
        for pos, target in _write_targets(stmt, mstmt):
            t = norm(target)
            if not re.search(r"\w", t) or t in NULL_FILES or t.startswith("&") or is_temp(t):
                continue
            earlier = {norm(x) for x in TOKEN.findall(stmt[:pos])}
            if t in reads or t in earlier:
                return target.strip("'\"")
        for rx in (GET_CONTENT, ASSIGNED_READ):
            for m in rx.finditer(mstmt):
                reads |= {norm(x) for x in _args(stmt[m.start(1):m.end(1)])}
        reads |= {norm(stmt[m.start(1):m.end(1)]) for m in READ_ALL.finditer(mstmt)}
    return None


def _script_path(token, cwd):
    p = token.strip("'\"").replace("\\", "/")
    m = re.match(r"/([a-zA-Z])/", p)
    if m:
        p = f"{m.group(1)}:/{p[3:]}"
    elif p.startswith("/tmp/") and os.name == "nt":
        p = tempfile.gettempdir() + p[4:]
    path = Path(p)
    if not path.is_absolute() and cwd:
        path = Path(cwd) / path
    return path


def _texts(label, cmd, cwd, depth=0):
    """(label, code, is_shell) for a shell command or script and the code inside it:
    heredoc and here-string bodies, inline -c code, temp-dir scripts it runs."""
    stripped = HERESTRING.sub("", HEREDOC.sub("", cmd))
    yield label, stripped, True
    for m in HEREDOC_PARTS.finditer(cmd):
        shell = bool(SHELL_INTRO.search(m.group("intro") + m.group("rest")))
        yield f"{label} (heredoc)", m.group("body"), shell
    for m in HERESTRING_BODY.finditer(cmd):
        yield f"{label} (here-string)", m.group(2), False
    for m in INLINE.finditer(stripped):
        payload = inline_arg(m.group("payload"))
        yield f"{label} (inline code)", payload, False
        yield f"{label} (inline code)", payload.replace('\\"', '"'), False
    if depth:
        return
    for m in SCRIPT_RUN.finditer(stripped):
        path = _script_path(m.group("path"), cwd)
        try:
            if is_temp(str(path)) and path.is_file() and path.stat().st_size < SCRIPT_MAX:
                body = path.read_text(encoding="utf-8", errors="replace")
                if path.suffix.lower() == ".py":
                    yield path.name, body, False
                else:
                    yield from _texts(path.name, body, cwd, depth + 1)
        except OSError:
            pass


def rewrite_check(cmd, cwd):
    """Block message for an in-place truncating rewrite, else None."""
    for label, text, is_shell in _texts("this command", cmd, cwd):
        target = py_rewrite(text) or (shell_rewrite(text) if is_shell else None)
        if target:
            return (f"Blocked: {label} reads {target} and then reopens it with a "
                    "truncating write; " + REWRITE_HINT)
    return None


def pre(data):
    ti = data.get("tool_input") or {}
    cmd = ti.get("command") or ""
    background = ti.get("run_in_background") is True

    timeout = ti.get("timeout")
    if not background and isinstance(timeout, (int, float)) and timeout > LIMIT_MS:
        block(f"Blocked: {int(timeout) // 1000}s timeout in the foreground. " + WAIT_HINT)

    stripped = HERESTRING.sub("", HEREDOC.sub("", cmd))

    if not background:
        if any(sleep_seconds(m) >= SLEEP_MAX_S for m in SLEEP.finditer(stripped)):
            block(f"Blocked: foreground sleep of {SLEEP_MAX_S} s or more. " + WAIT_HINT)
        if SLEEP_ANY.search(stripped) and LOOP.search(stripped):
            block("Blocked: foreground polling loop. " + WAIT_HINT)

    if UNQUOTED_HEREDOC.search(stripped):
        block(
            "Blocked: unquoted heredoc expands $ and backticks. "
            "Quote the delimiter (<<'EOF') or use Write (CLAUDE.md)."
        )
    for m in INLINE.finditer(stripped):
        payload = inline_arg(m.group("payload"))
        if "\n" in payload.strip() or len(payload) > INLINE_MAX:
            block(
                "Blocked: long or multi-line inline code via -Command/-c/-e. "
                "Write it to a script file and run that (CLAUDE.md)."
            )

    reason = rewrite_check(cmd, data.get("cwd"))
    if reason:
        block(reason)


def post(data):
    ti = data.get("tool_input") or {}
    cmd = ti.get("command") or ""
    # Only commands with quoting or inline code.
    if not re.search(r"['\"`]|<<|\s-c\b|\s-e\b|-Command", cmd):
        return
    resp = json.dumps(data.get("tool_response") or "")
    if PARSE_ERRORS.search(resp):
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PostToolUse",
                "additionalContext": (
                    "Likely a quoting/parse error. Don't retry with adjusted quoting; "
                    "use a script file or Write/Edit (CLAUDE.md)."
                ),
            }
        }))


def block(reason):
    sys.stderr.write(reason)
    sys.exit(2)


if __name__ == "__main__":
    try:
        mode = sys.argv[1] if len(sys.argv) > 1 else "pre"
        # Bytes, not text: Windows would decode piped stdin with the ANSI code page.
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
        (post if mode == "post" else pre)(data)
    except SystemExit:
        raise
    except Exception:
        pass
    sys.exit(0)
