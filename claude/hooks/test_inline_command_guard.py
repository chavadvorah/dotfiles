"""Tests for inline_command_guard.py: run `python test_inline_command_guard.py`.
Prints each blocked case and its reason; ends with FAILURES: 0 when all pass."""

import json
import subprocess
import sys
from pathlib import Path

HOOK = str(Path(__file__).with_name("inline_command_guard.py"))

ALLOW = [
    "ls",
    "git status",
    'git commit -m "Fix thing"',
    "python C:/tmp/script.py --flag value",
    "pwsh -File C:/x/y.ps1",
    "grep -rn 'foo' src | head -20",
    'python -c "print(1)"',
    "echo $((1<<4))",
    "cat <<< \"$x\"",
    "git log --oneline -n 20 --format=\"%h %s\"",
    "cd C:/foo && npm test",
]

BLOCK = [
    "cat <<EOF > f.txt\nhello\nEOF",
    "cat <<'EOF' > f.txt\nhello\nEOF",
    "git commit -m \"$(cat <<'EOF'\nmsg\nEOF\n)\"",
    "$s = @'\nline\n'@",
    "a\nb\nc\nd",
    "echo " + "x" * 320,
    'python -c "import json,sys; d=json.load(open(\'a.json\')); print(d[\'key\'][\'sub\'])"',
    'pwsh -Command "Get-ChildItem C:/Users | Where-Object { $_.Name -like \'*foo*\' } | Select Name"',
    'node -e "const fs=require(\\"fs\\"); console.log(fs.readFileSync(\\"x.txt\\",\\"utf8\\"))"',
    "echo \"" + "a 'b' " * 30 + "\"",
]


def run(cmd, tool="Bash"):
    payload = json.dumps({"tool_name": tool, "tool_input": {"command": cmd}})
    r = subprocess.run([sys.executable, HOOK], input=payload.encode(), capture_output=True)
    return r.returncode, r.stdout.decode()


fails = 0
for c in ALLOW:
    code, out = run(c)
    if code != 0 or out.strip():
        fails += 1
        print("WRONGLY BLOCKED:", repr(c), out)
for c in BLOCK:
    code, out = run(c, "PowerShell")
    if code != 0 or '"deny"' not in out:
        fails += 1
        print("NOT BLOCKED:", repr(c))
    else:
        reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
        print("blocked:", repr(c[:50]), "->", reason.split(". The user")[0][len("Blocked by inline_command_guard: this command "):])

# malformed input must fail open
r = subprocess.run([sys.executable, HOOK], input=b"not json", capture_output=True)
if r.returncode != 0 or r.stdout:
    fails += 1
    print("malformed input did not fail open")

print("FAILURES:", fails)
