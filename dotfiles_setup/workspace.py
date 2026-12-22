"""`dotfiles new`: a coding workspace for one or more languages.

Each language has a template folder under templates/:
  template.toml  name, tools (program ids from programs.toml), servers,
                 generate (commands run once after the files are written),
                 gitignore, layout and notes (for README.md and CLAUDE.md)
                 generate_first = true runs them before the files are copied
                 (so the files can replace what a generator wrote), and
                 remove lists generated files to delete afterwards
  make.mk        the Makefile targets (build, run, test, fmt, clean, setup)
  files/         copied as they are, with {{name}}, {{kebab}}, {{ident}},
                 {{Ident}}, {{Pascal}}, {{year}} and {{author}} replaced (in
                 file names too)

One language: its files go in the workspace folder itself. Several: each goes
in its own subfolder, and the top Makefile runs each target in all of them.
"""

import datetime
import os
import re
import shutil
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path

from . import installers as inst
from .installers import WINDOWS
from .items import Item, stdin_is_terminal
from .tui import checklist

# (key, label, group) in the order the picker shows them
LANGUAGES = [
    ("c", "C", "Everyday"),
    ("cpp", "C++", "Everyday"),
    ("html", "HTML (web app, Vite)", "Everyday"),
    ("ts", "TypeScript", "Everyday"),
    ("js", "JavaScript", "Everyday"),
    ("python", "Python", "Everyday"),
    ("xml", "XML (schema, XSLT)", "Everyday"),
    ("csharp", "C#", "Sometimes"),
    ("java", "Java", "Sometimes"),
    ("scala", "Scala", "Sometimes"),
    ("lisp", "Common Lisp", "Sometimes"),
    ("ocaml", "OCaml", "Sometimes"),
    ("prolog", "Prolog", "Sometimes"),
    ("go", "Go", "Others"),
    ("rust", "Rust", "Others"),
    ("sql", "SQL (SQLite)", "Others"),
    ("vb", "Visual Basic .NET", "Others"),
    ("fortran", "Fortran", "Others"),
    ("pascal", "Pascal (Free Pascal)", "Others"),
    ("lua", "Lua", "Others"),
    ("haskell", "Haskell", "Others"),
    ("verilog", "Verilog", "Others"),
]
LANGUAGE_KEYS = [k for k, _, _ in LANGUAGES]

TARGETS = ["build", "run", "test", "fmt", "clean", "setup"]

# Every Makefile starts with this, so the same targets work on Windows (in
# PowerShell 7) and Linux (in sh)
MAKE_HEADER = """\
# Targets: build (default), run, test, fmt, clean, setup.
# On Windows the recipes run in PowerShell 7, on Linux in sh, so they stick to
# commands that read the same in both (&& works in both).
# $(call rm_rf,paths...) deletes files and folders; $(call mkdir_p,dir) makes one.
ifeq ($(OS),Windows_NT)
  SHELL := pwsh.exe
  .SHELLFLAGS := -NoProfile -NoLogo -Command
  EXE := .exe
  rm_rf = $(foreach p,$(1),if (Test-Path $(p)) { Remove-Item -Recurse -Force $(p) };)
  mkdir_p = New-Item -ItemType Directory -Force -Path $(1) | Out-Null
else
  EXE :=
  rm_rf = rm -rf $(1)
  mkdir_p = mkdir -p $(1)
endif

.DEFAULT_GOAL := build
.PHONY: build run test fmt clean setup
"""

COMMON_GITIGNORE = """\
# Editors and OS
*.swp
*~
.DS_Store
Thumbs.db
tags
.cache/
.vscode/
.idea/
"""


@dataclass
class Template:
    key: str
    folder: Path
    meta: dict

    @property
    def name(self) -> str:
        return self.meta["name"]

    @property
    def subdir(self) -> str:
        return self.meta.get("dir", self.key)

    def tools(self, os_key: str) -> list[str]:
        return ["make", *self.meta.get("tools", []), *self.meta.get(f"tools_{os_key}", [])]

    def servers(self, os_key: str) -> list[str]:
        return [*self.meta.get("servers", []), *self.meta.get(f"servers_{os_key}", [])]


def load_template(root: Path, key: str) -> Template:
    folder = root / "templates" / key
    with open(folder / "template.toml", "rb") as f:
        return Template(key, folder, tomllib.load(f))


def templates_for(langs: set[str]) -> list[str]:
    """Which template folders a set of languages needs: C with C++ is one CMake
    project; HTML/TS/JS together are one web (or Node) project."""
    keys = []
    if "cpp" in langs:
        keys.append("cpp")
    elif "c" in langs:
        keys.append("c")
    if "html" in langs:
        keys.append("web-ts" if "ts" in langs else "web-js")
    elif "ts" in langs:
        keys.append("node-ts")
    elif "js" in langs:
        keys.append("node-js")
    keys += [k for k in LANGUAGE_KEYS if k in langs and k not in ("c", "cpp", "html", "ts", "js")]
    return keys


# ─── Names ──────────────────────────────────────────────────────────────────

def name_values(name: str, author: str) -> dict[str, str]:
    words = [w for w in re.split(r"[-_\s]+", name) if w]
    ident = "_".join(w.lower() for w in words)
    return {
        "name": name,
        "kebab": "-".join(w.lower() for w in words),
        "ident": ident,
        "Ident": ident[:1].upper() + ident[1:],  # OCaml module names
        "Pascal": "".join(w[:1].upper() + w[1:] for w in words),
        "year": str(datetime.date.today().year),
        "author": author or "",
    }


def fill(text: str, values: dict[str, str]) -> str:
    for k, v in values.items():
        text = text.replace("{{" + k + "}}", v)
    return text


# ─── Tools ──────────────────────────────────────────────────────────────────

def tool_present(prog: dict) -> bool:
    detect = prog.get("detect", "")
    if detect == "vswhere":
        return bool(inst.vswhere("installationPath"))
    if detect.startswith("file:"):
        return Path(os.path.expanduser(detect[5:])).exists()
    if detect.startswith("appx:"):
        return inst.appx_version(detect[5:]) is not None
    return shutil.which(prog["command"]) is not None


def missing_tools(ids: list[str], catalog: dict, os_key: str) -> list[str]:
    progs = {p["id"]: p for p in catalog.get("program", []) if os_key in p}
    return [i for i in dict.fromkeys(ids) if i in progs and not tool_present(progs[i])]


def tool_names(ids: list[str], catalog: dict) -> str:
    names = {p["id"]: p["command"] for p in catalog.get("program", [])}
    return ", ".join(names.get(i, i) for i in ids)


# ─── Picking languages ──────────────────────────────────────────────────────

def pick_languages(root: Path, catalog: dict, os_key: str) -> set[str] | None:
    items = []
    for key, label, group in LANGUAGES:
        t = load_template(root, templates_for({key})[0])
        ids = t.tools(os_key) + t.servers(os_key)
        missing = missing_tools(ids, catalog, os_key)
        item = Item(key=key, group=group, label=label, checked=False)
        item.status = "ready" if not missing else "needs " + tool_names(missing, catalog)
        item.tone = "ok" if not missing else "missing"
        item.note = t.meta.get("summary", t.name)
        items.append(item)
    if not checklist(items, "New workspace: pick its languages (Space), then Enter"):
        return None
    return {i.key for i in items if i.checked}


# ─── Writing the workspace ──────────────────────────────────────────────────

def copy_files(t: Template, dest: Path, values: dict[str, str]) -> None:
    src_root = t.folder / "files"
    if not src_root.exists():
        return
    for src in sorted(src_root.rglob("*")):
        if not src.is_file():
            continue
        rel = fill(src.relative_to(src_root).as_posix(), values)
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(fill(src.read_text(encoding="utf-8"), values), encoding="utf-8", newline="\n")


def makefile_for(t: Template, values: dict[str, str]) -> str:
    body = fill((t.folder / "make.mk").read_text(encoding="utf-8"), values)
    present = set(re.findall(r"^([a-z]+)\s*:", body, re.M))
    stubs = [f"{name}:\n\t@echo \"nothing to {name} for {t.name}\"\n"
             for name in TARGETS if name not in present]
    return MAKE_HEADER + "\n" + body.rstrip() + "\n" + ("\n" + "\n".join(stubs) if stubs else "")


def top_makefile(templates: list[Template]) -> str:
    dirs = " ".join(t.subdir for t in templates)
    return (MAKE_HEADER + f"\nDIRS := {dirs}\n\n"
            "# Runs the same target in each language's folder\n"
            "build run test fmt clean setup:\n"
            "\t$(foreach d,$(DIRS),$(MAKE) -C $(d) $@ && ) echo \"$@: done\"\n")


def readme(name: str, templates: list[Template], values: dict, catalog: dict, os_key: str) -> str:
    multi = len(templates) > 1
    tools = []
    for t in templates:
        tools += t.tools(os_key)
    progs = {p["id"]: p["name"] for p in catalog.get("program", [])}
    lines = [f"# {name}", "", "TODO: one or two sentences on what this is.", "",
             "## Requirements", ""]
    lines += [f"- {progs.get(i, i)}" for i in dict.fromkeys(tools)]
    lines += ["", "`dotfiles new` offers to install anything missing; `dotfiles install prog` does too.", "",
              "## Build, run, test", "", "```sh",
              "make setup   # dependencies (first time)", "make         # build",
              "make run", "make test", "make fmt     # format the code", "make clean", "```", ""]
    if multi:
        lines += ["Each target runs in every language folder in turn; `make -C <folder> <target>` "
                  "runs it in just one.", ""]
    lines += ["## Layout", ""]
    for t in templates:
        if multi:
            lines += [f"### {t.name} (`{t.subdir}/`)", ""]
        lines += [fill(t.meta.get("layout", "").strip(), values), ""]
    return "\n".join(lines).rstrip() + "\n"


def claude_md(name: str, templates: list[Template], values: dict) -> str:
    multi = len(templates) > 1
    langs = ", ".join(t.name for t in templates)
    lines = [f"# {name}", "", f"A {langs} project.", "", "## Commands", "",
             "Use the Makefile targets; they work the same in PowerShell on Windows and sh on Linux:",
             "", "- `make` builds, `make run` runs, `make test` runs the tests",
             "- `make fmt` formats the code, `make clean` deletes build output",
             "- `make setup` installs dependencies", ""]
    if multi:
        lines += ["Each target runs in every language folder; `make -C <folder> <target>` runs one.", ""]
    lines += ["Run `make test` after a change, and `make fmt` before committing.", "", "## Layout", ""]
    for t in templates:
        if multi:
            lines += [f"### `{t.subdir}/` ({t.name})", ""]
        lines += [fill(t.meta.get("layout", "").strip(), values), ""]
    for t in templates:
        notes = fill(t.meta.get("notes", "").strip(), values)
        if notes:
            lines += [f"## {t.name}", "", notes, ""]
    return "\n".join(lines).rstrip() + "\n"


def gitignore(templates: list[Template]) -> str:
    parts = [COMMON_GITIGNORE]
    for t in templates:
        parts.append(f"# {t.name}\n" + t.meta.get("gitignore", "").strip() + "\n")
    return "\n".join(parts)


def run_generate(t: Template, folder: Path, values: dict) -> list[str]:
    """Runs the template's one-time commands (npm install -D ..., dotnet new ...)."""
    problems = []
    for step in t.meta.get("generate", []):
        cmd = fill(step, values)
        exe = cmd.split()[0]
        if not shutil.which(exe):
            problems.append(f"{t.name}: skipped `{cmd}` ({exe} isn't installed)")
            continue
        print(f"  $ {cmd}", flush=True)
        shell = (["pwsh", "-NoProfile", "-NoLogo", "-Command", cmd] if WINDOWS and shutil.which("pwsh")
                 else ["powershell", "-NoProfile", "-Command", cmd] if WINDOWS else ["sh", "-c", cmd])
        if subprocess.run(shell, cwd=folder).returncode != 0:
            problems.append(f"{t.name}: `{cmd}` failed")
    return problems


def git_quiet(folder: Path, *args: str) -> bool:
    return subprocess.run(["git", *args], cwd=folder, capture_output=True).returncode == 0


def create_github(folder: Path, name: str, visibility: str) -> None:
    if not shutil.which("gh"):
        print("  gh isn't installed; skipped the GitHub repo (dotfiles install prog --only gh,gh-login)")
        return
    result = subprocess.run(["gh", "repo", "create", name, f"--{visibility}", "--source", ".",
                             "--remote", "origin"], cwd=folder)
    if result.returncode != 0:
        print("  creating the GitHub repo failed; the local repo is fine")
        return
    subprocess.run(["git", "push", "-u", "origin", "main"], cwd=folder)
    subprocess.run(["git", "push", "-u", "origin", "dev"], cwd=folder)


# ─── The command ────────────────────────────────────────────────────────────

def new_workspace(root: Path, catalog: dict, os_key: str, home: Path, args,
                  run_tools) -> int:
    """run_tools(only_ids, assume_yes) -> int runs the setup checklist."""
    name = args.name
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", name):
        print("The name must start with a letter and use only letters, digits, - and _.")
        return 2
    dest = Path(args.dir).expanduser() / name if args.dir else home / "dev" / name
    if dest.exists() and any(dest.iterdir()):
        print(f"{dest} already exists and isn't empty.")
        return 2

    inst.refresh_path_from_registry()
    if args.lang:
        langs = {l.strip().lower() for l in args.lang.split(",") if l.strip()}
        unknown = langs - set(LANGUAGE_KEYS)
        if unknown:
            print(f"Unknown language(s): {', '.join(sorted(unknown))}. "
                  f"Choose from: {', '.join(LANGUAGE_KEYS)}")
            return 2
    else:
        if not stdin_is_terminal():
            print("Pass --lang (e.g. --lang cpp,python) when not in a terminal.")
            return 2
        langs = pick_languages(root, catalog, os_key)
        if not langs:
            print("No languages picked; nothing was created.")
            return 1
    templates = [load_template(root, k) for k in templates_for(langs)]
    print(f"New workspace {dest}: {', '.join(t.name for t in templates)}")

    # Tools first, so the generate steps (npm install, dotnet new, ...) can run
    ids = []
    for t in templates:
        ids += t.tools(os_key) + t.servers(os_key)
    missing = missing_tools(ids, catalog, os_key)
    path_before = inst.registry_path()
    if missing and not args.no_tools:
        print(f"Missing: {tool_names(missing, catalog)}. Opening the setup checklist for them ...")
        run_tools(set(missing), args.yes)
        inst.refresh_path_from_registry()

    author = subprocess.run(["git", "config", "--get", "user.name"], capture_output=True,
                            text=True).stdout.strip() if shutil.which("git") else ""
    values = name_values(name, author)
    dest.mkdir(parents=True, exist_ok=True)
    multi = len(templates) > 1
    problems = []
    for t in templates:
        folder = dest / t.subdir if multi else dest
        folder.mkdir(parents=True, exist_ok=True)
        if t.meta.get("generate_first"):
            problems += run_generate(t, folder, values)
        copy_files(t, folder, values)
        for rel in t.meta.get("remove", []):
            (folder / fill(rel, values)).unlink(missing_ok=True)
        (folder / "Makefile").write_text(makefile_for(t, values), encoding="utf-8", newline="\n")
    if multi:
        (dest / "Makefile").write_text(top_makefile(templates), encoding="utf-8", newline="\n")
    (dest / "README.md").write_text(readme(name, templates, values, catalog, os_key), encoding="utf-8", newline="\n")
    (dest / "CLAUDE.md").write_text(claude_md(name, templates, values), encoding="utf-8", newline="\n")
    (dest / ".gitignore").write_text(gitignore(templates), encoding="utf-8", newline="\n")
    print("  wrote the files")
    for t in templates:
        if not t.meta.get("generate_first"):
            problems += run_generate(t, dest / t.subdir if multi else dest, values)

    # git: first commit on main, then work continues on dev
    if shutil.which("git"):
        git_quiet(dest, "init", "-b", "main")
        git_quiet(dest, "add", "-A")
        langs_text = ", ".join(t.name for t in templates)
        if git_quiet(dest, "commit", "-m", f"New {langs_text} workspace (dotfiles new)"):
            git_quiet(dest, "switch", "-c", "dev")
            print("  git: first commit on main; you're on branch dev")
        else:
            problems.append("git commit failed (is your git name and email set? dotfiles git-identity)")
        visibility = args.github
        if visibility is None and not args.yes and stdin_is_terminal() and shutil.which("gh"):
            answer = input("Create a GitHub repo for it? [N/private/public] ").strip().lower()
            visibility = {"private": "private", "public": "public", "p": "private"}.get(answer, "no")
        if visibility in ("private", "public"):
            create_github(dest, name, visibility)
    else:
        problems.append("git isn't installed, so it isn't a repo yet")

    print(f"\nCreated {dest}")
    for p in problems:
        print(f"  ! {p}")
    if inst.registry_path() != path_before:  # (this terminal still has the old PATH)
        print(f"Next: {inst.RELOAD_PATH}; cd {dest}; make test")
    else:
        print(f"Next: cd {dest} && make test")
    return 0 if not problems else 1
