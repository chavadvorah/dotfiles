"""Tests for shell_guard.py: run `python test_shell_guard.py`.
Prints each blocked case and its reason; ends with FAILURES: 0 when all pass."""

import json
import subprocess
import sys
import tempfile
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

# In-place rewrites that truncate a file the code read.
INCIDENT = (  # 2026-12-26: the invalid newline= raised after open() had emptied the file
    'p = "C:/proj/mod.py"\ns = open(p).read()\ns = s.replace("a", "b")\n'
    'open(p, "w", encoding="utf-8", newline="\\\\n").write(s)\n'
)
REWRITE_BLOCK = [
    "python - <<'EOF'\n" + INCIDENT + "EOF",
    "cat > fix.py <<'EOF'\n" + INCIDENT + "EOF\npython fix.py",
    "python <<'EOF'\nfrom pathlib import Path\np = Path('a.txt')\nt = p.read_text()\np.write_text(t.upper())\nEOF",
    "python <<'EOF'\nimport sys\nwith open(sys.argv[1], encoding='utf-8') as f:\n    s = f.read()\n"
    "with open(sys.argv[1], mode='w') as f:\n    f.write(s)\nEOF",
    "python <<'EOF'\nfrom pathlib import Path\nb = Path('x.bin').read_bytes()\nPath('x.bin').write_bytes(b[4:])\nEOF",
    "python <<'EOF'\nfrom pathlib import Path\nfor p in Path('.').glob('*.cs'):\n"
    "    s = p.read_text()\n    with p.open('w') as f:\n        f.write(s)\nEOF",
    "python -c \"s=open('f.txt').read(); open('f.txt','w').write(s.strip())\"",
    "$s = Get-Content -Raw C:/x/f.txt\n$s -replace 'a','b' | Set-Content C:/x/f.txt",
    "(Get-Content f.txt) -replace 'a','b' | Set-Content -Path f.txt -Encoding utf8",
    "$t = [IO.File]::ReadAllText($p); $t.Replace('a','b') | Out-File $p",
    "$t = gc $p -Raw; [IO.File]::WriteAllText($p, $t.Trim())",
    "sed 's/a/b/' config.ini > config.ini",
    "sort names.txt | uniq | tee names.txt",
    "bash <<'EOF'\njq '.a = 1' cfg.json > cfg.json\nEOF",
]
REWRITE_ALLOW = [
    # temp file in the same folder, then an atomic replace
    "python - <<'EOF'\nimport os\np = 'mod.py'\ns = open(p).read()\ntmp = p + '.tmp'\n"
    "with open(tmp, 'w', encoding='utf-8', newline='\\n') as f:\n    f.write(s)\nos.replace(tmp, p)\nEOF",
    "python <<'EOF'\nfrom pathlib import Path\np = Path('a.txt')\nt = p.with_suffix('.tmp')\n"
    "t.write_text(p.read_text().upper())\nt.replace(p)\nEOF",
    "python - <<'EOF'\nimport os\np = 'mod.py'\ns = open(p).read()\n"
    "open(p + '.tmp', 'w').write(s)\nos.replace(p + '.tmp', p)\nEOF",
    # new output that the code doesn't read
    "python <<'EOF'\nimport json\ndata = json.load(open('in.json'))\nopen('out.json', 'w').write(json.dumps(data))\nEOF",
    "python <<'EOF'\nopen('log.txt', 'w').write('x')\nprint(open('log.txt').read())\nEOF",
    "python <<'EOF'\ns = open('a.txt').read()\nopen('a.txt', 'a').write('more')\nEOF",
    "python <<'EOF'\nwith open('a.txt', 'r+') as f:\n    s = f.read()\nEOF",
    "python <<'EOF'\nimport tempfile\nt = tempfile.gettempdir() + '/x'\ns = open('/tmp/x.txt').read()\n"
    "open('/tmp/x.txt', 'w').write(s)\nEOF",
    "$s = Get-Content -Raw f.txt\n$s -replace 'a','b' | Set-Content f.tmp\nMove-Item -Force f.tmp f.txt",
    "Get-Content in.txt | Sort-Object | Set-Content out.txt",
    "Get-Content log.txt | Add-Content all.txt",
    "cat a.txt; echo done > a.txt",
    "sort names.txt | tee -a names.txt",
    "python build.py > build.log 2>&1",
    "git diff > fix.patch",
    "cmd 2> err.txt; cat err.txt",
    "grep -c x f.txt > $null",
    "echo x > /dev/null",
    "cat a.txt > /tmp/a.txt",
    "if (1 -gt 0) { 'x' }",
    # > inside quotes, comments and arithmetic is not a redirect
    "# it's done\nsed -i 's#<a>#<b>#' f.txt",
    "grep -n 'List<int> f' f.cs",
    'git commit -m "Fix a > b\n\nsort f > f no longer runs"',
    "n=$(( a > b ? a : b )); echo $n",
    "cat <<'EOF' > notes.md\nRun `sed s/a/b/ f > f` and it empties f.\nEOF",
    "cat <<'EOF' > x.cs\nvar ok = a > b && b >= c;\nEOF",
    "python <<'EOF'\nif len(s) > 0 and n > 0:\n    pass\nEOF",
]

TIMEOUTS = [  # (tool_input extras, should block)
    ({"timeout": 600000}, True),
    ({"timeout": 600000, "run_in_background": True}, False),
    ({"timeout": 120000}, False),
]


def run(tool_input, mode="pre", tool="Bash", response=None, cwd=None):
    payload = {"tool_name": tool, "tool_input": tool_input}
    if cwd:
        payload["cwd"] = cwd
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
for c in REWRITE_BLOCK:
    code, _, err = run({"command": c}, tool="PowerShell")
    if code != 2:
        fails += 1
        print("NOT BLOCKED:", repr(c))
    else:
        print("blocked:", repr(c[:50]), "->", err[:90])
for c in REWRITE_ALLOW:
    code, _, err = run({"command": c})
    if code != 0:
        fails += 1
        print("WRONGLY BLOCKED:", repr(c), err)
# scripts in the temp dir that the command runs are read and checked
with tempfile.TemporaryDirectory() as d:
    bad, good, ps = Path(d, "fix.py"), Path(d, "ok.py"), Path(d, "fix.ps1")
    bad.write_text(INCIDENT, encoding="utf-8")
    good.write_text("s = open('a').read()\nopen('b', 'w').write(s)\n", encoding="utf-8")
    ps.write_text("$s = Get-Content $f -Raw\n$s.Trim() | Set-Content $f\n", encoding="utf-8")
    for cmd, should in [
        (f'python "{bad}"', True),
        (f"cd {d} && python -X utf8 fix.py --dry", True),
        ("python fix.py", True),  # relative to cwd
        (f"python {good}", False),
        (f"pwsh -NoProfile -File {ps}", True),
        (f"cat {bad}", False),
    ]:
        code, _, err = run({"command": cmd}, cwd=d)
        if (code == 2) != should:
            fails += 1
            print("SCRIPT CHECK WRONG:", repr(cmd), err)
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
