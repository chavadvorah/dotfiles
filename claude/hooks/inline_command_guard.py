"""PreToolUse guard for Bash/PowerShell: deny heredocs and long or quote-heavy
inline commands, on every OS. Their quoting breaks easily (on Linux too);
write a script file instead.

Reads the hook payload from stdin. Prints a deny decision as JSON when a rule
hits; prints nothing (allow) otherwise. Any internal error fails open.
"""

import json
import re
import sys

MAX_LINES = 3
MAX_LENGTH = 300
MAX_INLINE_CODE = 80
MAX_ESCAPED_QUOTES = 80
MAX_MIXED_QUOTES = 150

# << followed by an optional - or ~, optional quote, then a word; not <<< here-strings.
HEREDOC = re.compile(r"(?<!<)<<(?!<)[-~]?\s*['\"]?[A-Za-z_]")
HERESTRING = re.compile(r"@['\"]\s*(\r?\n|$)")
INLINE_INTERP = re.compile(
    r"(?i)(^|[\s;&|(])"
    r"(python[0-9.]*|py|node|deno|bun|perl|ruby|php|pwsh|powershell|bash|sh|zsh|cmd)"
    r"(\.exe)?\s+(?:-\S+\s+)*?"
    r"(-c|-e|-r|--eval|-command|-encodedcommand|/c|/k)\b"
)
ESCAPED_QUOTE = re.compile(r"\\[\"']|`[\"']")


def check(cmd):
    """Return a list of rule violations for one command string."""
    problems = []
    length = len(cmd)
    lines = cmd.count("\n") + 1

    if HEREDOC.search(cmd):
        problems.append("uses a heredoc (<<WORD)")
    if HERESTRING.search(cmd):
        problems.append("uses a PowerShell here-string (@' or @\")")
    if lines > MAX_LINES:
        problems.append(f"spans {lines} lines (max {MAX_LINES})")
    if length > MAX_LENGTH:
        problems.append(f"is {length} characters long (max {MAX_LENGTH})")
    if INLINE_INTERP.search(cmd):
        if length > MAX_INLINE_CODE:
            problems.append(
                f"passes inline code to an interpreter/shell and is over {MAX_INLINE_CODE} characters"
            )
        elif "'" in cmd and '"' in cmd:
            problems.append("passes inline code with nested quotes to an interpreter/shell")
    if ESCAPED_QUOTE.search(cmd) and length > MAX_ESCAPED_QUOTES:
        problems.append(f"contains escaped quotes and is over {MAX_ESCAPED_QUOTES} characters")
    if "'" in cmd and '"' in cmd and length > MAX_MIXED_QUOTES:
        problems.append(f"mixes single and double quotes and is over {MAX_MIXED_QUOTES} characters")
    return problems


def main():
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
        cmd = (payload.get("tool_input") or {}).get("command") or ""
        if not isinstance(cmd, str):
            return 0
        problems = check(cmd)
    except Exception:
        return 0  # fail open: never break the shell tools because of this guard

    if not problems:
        return 0

    reason = (
        "Blocked by inline_command_guard: this command "
        + "; ".join(problems)
        + ". The user requires that heredocs and long or nested-quote inline commands are "
        "never used, on Windows or Linux. Instead: write the code to a script file with "
        "the Write tool (in the session scratchpad, or the project if it belongs there), then "
        "run it with a short command such as `python C:/path/script.py args` or "
        "`pwsh -File C:/path/script.ps1`. To create or change files, use Write/Edit directly. "
        "For a git commit message, Write it to a file and use `git commit -F <file>`."
    )
    out = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }
    sys.stdout.write(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
