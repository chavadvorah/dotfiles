"""Tests for shell_guard.py: run `python test_shell_guard.py`.
Prints each blocked case and its reason; ends with FAILURES: 0 when all pass."""

import json
import subprocess
import sys
from pathlib import Path

HOOK = str(Path(__file__).with_name("shell_guard.py"))

ALLOW = [
    "ls",
    "git status",
    'git commit -m "Fix thing"',
    "python C:/tmp/script.py --flag value",
    "pwsh -File C:/x/y.ps1",
    "grep -rn 'foo' src | head -20",
    'python -c "print(1)"',
    "echo $((1<<4))",
    "echo $((a<<b))",
    "cat <<< \"$x\"",
    "git log --oneline -n 20 --format=\"%h %s\"",
    "cd C:/foo && npm test",
    "cat <<'EOF' > f.txt\nhello $HOME\nEOF",
    "cat <<-\"EOF\" > f.txt\n\tpython -c 'a\nb'\nEOF",
    "git commit -F - <<'EOF'\nmsg with `ticks`\nEOF",
    "$s = @'\nline\n'@",
    "echo 'ünïcödé ✓'",
]

BLOCK = [
    "cat <<EOF > f.txt\nhello $HOME\nEOF",
    "cat <<-EOF\nx\nEOF",
    'python -c "import json,sys\nprint(json.load(sys.stdin))"',
    'python -c "' + "x=1;" * 40 + '"',
    'pwsh -NoProfile -Command "Get-ChildItem C:/Users | Where-Object { $_.Name -like \'*foo*\' } | Select-Object Name, Length, LastWriteTime | Sort-Object Length -Descending | Format-Table -AutoSize"',
    'node -e "const fs=require(\'fs\');\nconsole.log(1)"',
    "bash -c 'a\nb'",
    "perl -e 'print 1;\nprint 2'",
]

WAITS_ALLOW = [  # foreground
    "sleep 5 && curl localhost:8080",
    "sleep 29",
    "Start-Sleep -Milliseconds 500",
    "Start-Sleep 10; Get-Process",
    'git commit -m "drop sleep 60 from the loop"',
    "for f in *.log; do grep -c ERROR $f; done",
    "grep -n sleep run.sh",
    "bash scripts/stoptest.sh",
]

WAITS_BLOCK = [  # foreground
    "sleep 118; tail -20 run.log",
    "sleep 2m",
    "cd x && sleep 30",
    "Start-Sleep -Seconds 90",
    "Start-Sleep 45",
    "Start-Sleep -Milliseconds 60000",
    "timeout /t 60",
    "until grep -q Done run.log; do sleep 1; done",
    "while ! test -f out.txt; do sleep 5; done; cat out.txt",
    "for i in $(seq 1 50); do tail -1 log; sleep 2; done",
    "while (-not (Test-Path out.txt)) { Start-Sleep 1 }",
]

TIMEOUTS = [  # (tool_input extras, should block)
    ({"timeout": 600000}, True),
    ({"timeout": 600000, "run_in_background": True}, False),
    ({"timeout": 120000}, False),
]


def run(tool_input, mode="pre", tool="Bash", response=None):
    payload = {"tool_name": tool, "tool_input": tool_input}
    if response is not None:
        payload["tool_response"] = response
    r = subprocess.run([sys.executable, HOOK, mode], input=json.dumps(payload).encode(),
                       capture_output=True)
    return r.returncode, r.stdout.decode(), r.stderr.decode("utf-8", "replace")


fails = 0
for c in ALLOW:
    code, _, err = run({"command": c})
    if code != 0:
        fails += 1
        print("WRONGLY BLOCKED:", repr(c), err)
for c in BLOCK:
    code, _, err = run({"command": c}, tool="PowerShell")
    if code != 2:
        fails += 1
        print("NOT BLOCKED:", repr(c))
    else:
        print("blocked:", repr(c[:50]), "->", err)
for c in WAITS_ALLOW:
    code, _, err = run({"command": c})
    if code != 0:
        fails += 1
        print("WRONGLY BLOCKED:", repr(c), err)
for c in WAITS_BLOCK:
    code, _, err = run({"command": c})
    if code != 2:
        fails += 1
        print("NOT BLOCKED:", repr(c))
    else:
        print("blocked:", repr(c[:50]), "->", err[:60])
    code, _, _ = run({"command": c, "run_in_background": True})
    if code != 0:
        fails += 1
        print("BLOCKED IN BACKGROUND:", repr(c))
# a loop that sleeps inside a quoted heredoc is script content, not a wait
code, _, err = run({"command": "cat <<'EOF' > w.sh\nwhile :; do sleep 60; done\nEOF"})
if code != 0:
    fails += 1
    print("WRONGLY BLOCKED: heredoc body", err)
for extra, should in TIMEOUTS:
    code, _, err = run({"command": "make test", **extra})
    if (code == 2) != should:
        fails += 1
        print("TIMEOUT WRONG:", extra)

# post: a quoting error adds a reminder; a plain failure doesn't
_, out, _ = run({"command": "bash -c 'echo \"x'"}, "post",
                response={"stderr": "unexpected EOF while looking for matching `\"'"})
if "additionalContext" not in out:
    fails += 1
    print("post: no reminder after a parse error")
_, out, _ = run({"command": "ls 'x'"}, "post", response={"stderr": "No such file"})
if out.strip():
    fails += 1
    print("post: reminder without a parse error")

# malformed input must fail open
r = subprocess.run([sys.executable, HOOK, "pre"], input=b"not json", capture_output=True)
if r.returncode != 0:
    fails += 1
    print("malformed input did not fail open")

print("FAILURES:", fails)
