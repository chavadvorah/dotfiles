"""Claude Code hooks for Bash and PowerShell commands, on every OS.

pre  (PreToolUse): exit 2 (block) on
     - a foreground command with a timeout over 2 minutes;
     - foreground waiting: a sleep of 30 s or more, or a loop that sleeps
       (Monitor, background tasks and their exit notifications replace polling);
     - multi-line or long inline code passed via powershell -Command, pwsh -c,
       bash -c, sh -c, python -c, node -e and the like (quoting breaks between layers);
     - an unquoted heredoc (<<EOF expands $ and backticks; <<'EOF' is allowed).
post (PostToolUse): on a parse/quoting error, add a reminder. Never blocks.

Internal errors allow the command. Tests: test_shell_guard.py.
"""
import json
import re
import sys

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
