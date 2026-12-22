#!/usr/bin/env python3
"""dotfiles: keep the config files listed in manifest.toml in sync with this repo.

The real files (where each program reads them) are the source of truth:
edit them as usual, then run `save` to copy them into this repo and commit.

  status   show which config files differ and which programs are installed
  diff     show the differences line by line
  save     copy the real files into this repo and commit them
  install conf  copy this repo's files to their real locations; anything
           it would replace is backed up first
  install prog  checklist: install or update programs (release or build from
           git), packages, plugins, toolchains, fonts, accounts (git, SSH,
           GitHub, Claude) and Windows settings
  install  both (new machine)
  update   pull this repo from GitHub and rebuild the binary if it changed
  git-identity  set the git name and email for this machine
  build    build the standalone binary for this OS into bin/ (needs Python)
  release  upload bin/'s binaries to a new GitHub Release
  bootstrap  new machine: install git, clone the repo, then install

Runs as `python dotfiles.py <command>` or, without Python installed, as
bin/dotfiles-windows-x64.exe / bin/dotfiles-linux-x64 <command>. A binary
downloaded on its own (not inside a clone) runs bootstrap when started
with no command.
"""

import argparse
import datetime
import difflib
import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path


# ─── Locations ──────────────────────────────────────────────────────────────

FROZEN = getattr(sys, "frozen", False)
# (test mode: inside the DOTFILES_HOME sandbox, like everything else)
DEFAULT_CLONE = Path(os.environ.get("DOTFILES_HOME") or Path.home()) / "dotfiles"


def repo_root() -> Path | None:
    """The repo this runs from: the script's folder, or for a binary, the repo
    whose bin/ holds it. None when the binary was downloaded on its own."""
    here = Path(sys.executable).resolve().parent.parent if FROZEN else Path(__file__).resolve().parent
    return here if (here / "manifest.toml").exists() else None


def bundled(name: str) -> Path:
    """A file packed into the binary (or next to the script)."""
    base = Path(getattr(sys, "_MEIPASS", "")) if FROZEN else Path(__file__).resolve().parent
    return base / name


def built_repo_url() -> str:
    """The repo URL stored in the binary by `build` (empty if none)."""
    try:
        from dotfiles_setup._build_info import REPO_URL
        return REPO_URL
    except ImportError:
        return ""


def built_commit() -> str:
    """The commit the binary was built from (empty if unknown)."""
    try:
        from dotfiles_setup._build_info import BUILD_COMMIT
        return BUILD_COMMIT
    except ImportError:
        return ""


def binary_name() -> str:
    """bin/'s binary for this machine, without .exe: dotfiles-windows-x64 ..."""
    arch = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(
        platform.machine().lower(), platform.machine().lower())
    return f"dotfiles-{os_key()}-{arch}"


EXE = ".exe" if sys.platform == "win32" else ""


def load_catalog(path: Path) -> dict:
    """programs.toml, with per-OS `command` overrides applied."""
    with open(path, "rb") as f:
        catalog = tomllib.load(f)
    for prog in catalog.get("program", []):
        command = prog.get(os_key(), {}).get("command")
        if command:
            prog["command"] = command
    return catalog


def os_key() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform == "darwin":
        return "macos"
    return sys.platform


def windows_documents() -> Path:
    """The Documents folder as Windows reports it (follows OneDrive redirection)."""
    import ctypes
    import uuid

    folder_id = uuid.UUID("{FDD39AD0-238F-46AF-ADB4-6C85480369C7}")  # FOLDERID_Documents
    guid = (ctypes.c_byte * 16).from_buffer_copy(folder_id.bytes_le)
    buf = ctypes.c_void_p()
    hr = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(buf))
    try:
        if hr == 0 and buf.value:
            return Path(ctypes.wstring_at(buf.value))
    finally:
        ctypes.windll.ole32.CoTaskMemFree(buf)
    return Path.home() / "Documents"


def placeholders() -> dict[str, str]:
    """Values for the {NAME} placeholders in manifest.toml, for this machine.

    Any of them can be overridden with an environment variable DOTFILES_<NAME>,
    e.g. DOTFILES_HOME, to install into a test folder.
    """
    home = Path.home()
    values = {
        "HOME": str(home),
        "XDG_CONFIG_HOME": os.environ.get("XDG_CONFIG_HOME") or str(home / ".config"),
    }
    if os_key() == "windows":
        values["APPDATA"] = os.environ.get("APPDATA", str(home / "AppData" / "Roaming"))
        values["LOCALAPPDATA"] = os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local"))
        values["DOCUMENTS"] = str(windows_documents())
    for name in list(values):
        override = os.environ.get("DOTFILES_" + name)
        if override:
            values[name] = override
    # An overridden HOME also moves the locations derived from it
    if os.environ.get("DOTFILES_HOME"):
        new_home = Path(values["HOME"])
        for name, sub in (("XDG_CONFIG_HOME", ".config"), ("APPDATA", "AppData/Roaming"),
                          ("LOCALAPPDATA", "AppData/Local"), ("DOCUMENTS", "Documents")):
            if name in values and not os.environ.get("DOTFILES_" + name):
                values[name] = str(new_home / sub)
    return values


# ─── Manifest ───────────────────────────────────────────────────────────────

class Entry:
    def __init__(self, repo_path: Path, real_path: Path, label: str, executable: bool = False):
        self.repo = repo_path
        self.real = real_path
        self.label = label  # path inside the repo, for display
        self.executable = executable  # chmod +x when installed (Linux)


def load_manifest(root: Path):
    """Returns (files, clones) that apply to this OS, with paths resolved."""
    with open(root / "manifest.toml", "rb") as f:
        manifest = tomllib.load(f)
    key, values = os_key(), placeholders()

    def resolve(template: str, what: str) -> Path:
        try:
            return Path(os.path.expanduser(template.format(**values)))
        except KeyError as e:
            sys.exit(f"manifest.toml: {what} uses unknown placeholder {e} on {key}")

    files = [
        Entry(root / item["repo"], resolve(item[key], item["repo"]), item["repo"],
              item.get("executable", False))
        for item in manifest.get("file", []) if key in item
    ]
    clones = [
        (item["url"], resolve(item[key], item["url"]))
        for item in manifest.get("clone", []) if key in item
    ]
    return files, clones


# ─── Helpers ────────────────────────────────────────────────────────────────

def same_content(a: Path, b: Path) -> bool:
    """Equal bytes, ignoring CRLF vs LF line endings."""
    return a.read_bytes().replace(b"\r\n", b"\n") == b.read_bytes().replace(b"\r\n", b"\n")


def state(entry: Entry) -> str:
    if not entry.real.exists() and not entry.repo.exists():
        return "missing"
    if not entry.real.exists():
        return "not installed"
    if not entry.repo.exists():
        return "not saved"
    return "ok" if same_content(entry.repo, entry.real) else "differs"


def git(root: Path, *args: str, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess:
    if not shutil.which("git"):
        sys.exit("git is not installed or not on PATH")
    return subprocess.run(["git", "-C", str(root), *args], check=check,
                          capture_output=capture, text=capture)


def timestamp() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d-%H%M%S")


def copy_into_repo(real: Path, repo: Path) -> None:
    """Copies a real file into the repo, storing text with LF line endings
    (as git does), so git doesn't warn about CRLF on every save."""
    data = real.read_bytes()
    if b"\0" not in data:  # text, not binary
        data = data.replace(b"\r\n", b"\n")
    repo.parent.mkdir(parents=True, exist_ok=True)
    repo.write_bytes(data)


def git_identity_file() -> Path:
    # Git reads this file along with ~/.gitconfig on Windows and Linux alike
    return Path(placeholders()["XDG_CONFIG_HOME"]) / "git" / "config"


def github_noreply_email() -> str:
    """GitHub's private commit address for the account gh is signed in to, or ''."""
    if not shutil.which("gh"):
        return ""
    out = subprocess.run(
        ["gh", "api", "user", "--jq", '(.id|tostring) + "+" + .login + "@users.noreply.github.com"'],
        capture_output=True, text=True)
    return out.stdout.strip() if out.returncode == 0 else ""


def keep_identity_from(gitconfig: Path, dry_run: bool) -> None:
    """Before install replaces ~/.gitconfig, moves the name and email it holds
    into this machine's identity file (unless that already has them)."""
    if not gitconfig.exists() or not shutil.which("git"):
        return
    path = git_identity_file()

    def get(where: Path, key: str) -> str:
        if not where.exists():
            return ""
        return subprocess.run(["git", "config", "--file", str(where), "--get", key],
                              capture_output=True, text=True).stdout.strip()

    for key in ("user.name", "user.email"):
        old = get(gitconfig, key)
        if old and not get(path, key):
            print(f"  {'(dry run) ' if dry_run else ''}keep      {key} = {old} -> {path}")
            if not dry_run:
                path.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run(["git", "config", "--file", str(path), key, old], check=True)


def setup_git_identity(dry_run: bool) -> None:
    """Asks for the git name and email and stores them in this machine's
    ~/.config/git/config, which isn't tracked, so the repo holds no identity."""
    path = git_identity_file()
    if dry_run:
        print(f"  (dry run) ask       git name and email -> {path}")
        return
    if not shutil.which("git"):
        print("  skipped   git name and email (git is not installed)")
        return

    def current(key: str) -> str:
        # This machine's identity file, then ~/.gitconfig, then system-wide
        # (git config --global skips the identity file, so it's read directly)
        for where in (["--file", str(path)], ["--global"], ["--system"]):
            if where[0] == "--file" and not path.exists():
                continue
            out = subprocess.run(["git", "config", *where, "--get", key],
                                 capture_output=True, text=True).stdout.strip()
            if out:
                return out
        return ""

    print(f"Git identity for this machine ({path}); Enter keeps [the current value]")
    for key, label in (("user.name", "Name"), ("user.email", "Email")):
        cur = current(key)
        if key == "user.email":
            # Prefer GitHub's private address: links commits to the account
            # without putting the real email in public history
            noreply = github_noreply_email()
            if noreply and cur != noreply:
                print(f"  GitHub noreply address suggested"
                      f"{f' (current: {cur})' if cur else ''}")
                cur = noreply
        try:
            answer = input(f"  {label} [{cur}]: " if cur else f"  {label}: ").strip()
        except EOFError:  # not run from a terminal: keep what's there
            print()
            answer = ""
        value = answer or cur
        if not value:
            print(f"  {label.lower()} left unset")
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "config", "--file", str(path), key, value], check=True)


# ─── Commands ───────────────────────────────────────────────────────────────

# ─── The `dotfiles` command and keeping it current ──────────────────────────

def install_command(root: Path) -> None:
    """Puts bin/'s binary on PATH as `dotfiles`: bin\\dotfiles.exe plus bin\\
    on the user PATH (Windows), a ~/.local/bin/dotfiles link (Linux). Run from
    the script (a plain clone), builds the binary first if bin/ has none."""
    from dotfiles_setup import installers as inst
    binary = root / "bin" / (binary_name() + EXE)
    if not binary.exists() and not FROZEN:
        _say(f"command   building bin/{binary.name} (not built yet) …", end_line=False)
        r = subprocess.run([sys.executable, str(root / "dotfiles.py"), "build"],
                           capture_output=True, text=True)
        if r.returncode != 0 or not binary.exists():
            _say("command   build failed; not on PATH", "error")
            print("\n".join((r.stdout + r.stderr).strip().splitlines()[-8:]))
            return
        _say(f"command   built bin/{binary.name}", "ok")
    if not binary.exists():
        print(f"  command   no binary in bin/ yet: python dotfiles.py build")
        return
    ctx = inst.Context(placeholders(), os_key())
    if os_key() == "windows":
        command = root / "bin" / "dotfiles.exe"
        for old in root.glob("bin/*.old"):  # (left by replacing a running exe)
            if not _locked(old):
                old.unlink()
        if not (command.exists() and same_content(binary, command)):
            if command.exists():
                if _locked(command):  # running: Windows lets it be renamed
                    command.replace(command.with_name(command.name + f".{os.getpid()}.old"))
                else:
                    command.unlink()
            shutil.copy2(binary, command)
            print(f"  command   dotfiles -> {command}")
        inst.add_user_path(ctx, str(command.parent))
        inst.refresh_path_from_registry()
    else:
        link = Path(placeholders()["HOME"]) / ".local" / "bin" / "dotfiles"
        if not (link.is_symlink() and link.resolve() == binary.resolve()):
            link.parent.mkdir(parents=True, exist_ok=True)
            if link.is_symlink() or link.exists():
                link.unlink()
            link.symlink_to(binary)
            print(f"  command   dotfiles -> {binary}")


def _locked(path: Path) -> bool:
    """True if Windows won't let the file be deleted (a running exe)."""
    try:
        with open(path, "ab"):
            return False
    except PermissionError:
        return True


def _say(text: str, tone: str | None = None, end_line: bool = True) -> None:
    """One status line; a "…" line is replaced by the next one (terminal)."""
    from dotfiles_setup.progress import MARKS
    tty = sys.stdout.isatty()
    line = f"  {text}" + (f" {MARKS[tone]}" if tone else "")
    if tty:
        sys.stdout.write("\r\x1b[K" + line + ("\n" if end_line else ""))
    elif end_line:
        sys.stdout.write(line + "\n")
    sys.stdout.flush()


def find_python() -> str | None:
    """A Python 3.11+ that can build the binary (this one, if not frozen)."""
    if not FROZEN:
        return sys.executable
    # Every folder on PATH, not just the first hit: the Windows Store's
    # python.exe (opens the Store) is often first
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if not folder or "windowsapps" in folder.lower():
            continue
        for name in ("python3", "python"):
            path = Path(folder) / (name + EXE)
            if not path.is_file():
                continue
            ok = subprocess.run([str(path), "-c", "import sys; sys.exit(sys.version_info < (3, 11))"],
                                capture_output=True)
            if ok.returncode == 0:
                return str(path)
    return None


def self_update(root: Path, list_only: bool) -> int:
    """`dotfiles update`: pull main from GitHub (fast-forward only, on main with
    nothing local), then rebuild the binary if its source changed. Returns
    the exit code."""
    if not (root / ".git").exists() or not shutil.which("git"):
        print("update needs git, and a clone of the repo")
        return 1
    print("dotfiles")
    pulled = failed = 0
    _say("Checking GitHub …", end_line=False)
    fetch = subprocess.run(["git", "-C", str(root), "fetch", "-q", "origin", "main"],
                           capture_output=True, text=True, timeout=60)
    if fetch.returncode != 0:
        _say("repo: GitHub unreachable, not checked", "missing")
        failed = 1
    else:
        def count(spec: str) -> int:
            out = git(root, "rev-list", "--count", spec, check=False, capture=True).stdout
            return int(out.strip() or 0)
        behind, ahead = count("HEAD..origin/main"), count("origin/main..HEAD")
        branch = git(root, "branch", "--show-current", capture=True).stdout.strip()
        dirty = bool(git(root, "status", "--porcelain", "--untracked-files=no",
                         capture=True).stdout.strip())
        commits = f"{behind} commit{'s' if behind != 1 else ''}"
        new = f"{commits} new on GitHub"
        if behind == 0:
            _say("repo: up to date", "ok")
        elif list_only:
            _say(f"repo: {new}", "update")
        elif branch != "main" or dirty or ahead:
            why = (f"on branch {branch}" if branch != "main" else
                   "uncommitted changes" if dirty else f"{ahead} unpushed commit(s)")
            _say(f"repo: {new}, not pulled ({why})", "update")
        elif git(root, "pull", "-q", "--ff-only", check=False).returncode == 0:
            pulled = behind
            _say(f"repo: pulled {commits}", "ok")
        else:
            _say("repo: git pull failed", "error")
            failed = 1

    # The binary: built from the source it's next to? (this one, when it's
    # the binary running; else bin/'s, which `dotfiles` runs)
    stale = running_stale(root) if FROZEN else bin_stale(root)
    rebuilt = False
    if not stale:
        _say("binary: matches the source", "ok")
    elif list_only:
        _say(f"binary: {stale}", "update")
    else:
        rebuilt = rebuild_binary(root, stale)
        failed = failed or not rebuilt
        if rebuilt and not FROZEN:
            install_command(root)
    if pulled:
        print("\n`dotfiles status` shows what differs; `dotfiles install` applies it.")
    if FROZEN and rebuilt:  # (the new binary puts itself on PATH)
        return rerun_from_new_binary(root) or int(failed)
    return int(failed)


# ─── Is the binary built from the source next to it? ────────────────────────

def source_hash(root: Path) -> str:
    """Hash of the code a binary is built from, uncommitted edits included."""
    h = hashlib.sha256()
    files = [root / "dotfiles.py", root / "programs.toml",
             *sorted((root / "dotfiles_setup").rglob("*.py"))]
    for f in files:
        if f.name == "_build_info.py" or "__pycache__" in f.parts or not f.is_file():
            continue
        # (line endings: a checkout's autocrlf shouldn't count as a change)
        h.update(f.relative_to(root).as_posix().encode() + b"\0"
                 + f.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return h.hexdigest()[:16]


def built_source() -> str:
    """The source hash this binary was built from (empty if unknown)."""
    try:
        from dotfiles_setup._build_info import SOURCE_HASH
        return SOURCE_HASH
    except ImportError:
        return ""


def running_stale(root: Path) -> str:
    """Why the running binary doesn't match the source; "" if it does."""
    built = built_source()
    if not built:
        return "built before source hashes were recorded"
    return "" if built == source_hash(root) else "older than the source"


def bin_stale(root: Path) -> str:
    """Why bin/'s binary doesn't match the source; "" if it does."""
    binary = root / "bin" / (binary_name() + EXE)
    stamp = binary.with_name(binary_name() + ".source")
    if not binary.exists():
        return "missing"
    if not stamp.exists():
        return "built before source hashes were recorded"
    return "" if stamp.read_text(encoding="utf-8").strip() == source_hash(root) else "older than the source"


def rebuild_binary(root: Path, why: str) -> bool:
    """Builds bin/'s binary (installing Python first if there's none).
    Afterwards a frozen binary must load no more code: its own file may now
    be the new build."""
    python = find_python()
    if not python:
        _say("binary: needs Python 3.11+ to rebuild; installing it", "update")
        from dotfiles_setup import Context, run_setup
        from dotfiles_setup.installers import refresh_path_from_registry
        run_setup(Context(placeholders(), os_key()), load_catalog(root / "programs.toml"),
                  git_identity_file(), setup_git_identity, assume_yes=True,
                  list_only=False, only={"python"})
        refresh_path_from_registry()
        python = find_python()
    if not python:
        _say("binary: not rebuilt (no Python 3.11+)", "error")
        return False
    _say(f"Rebuilding the binary ({why}) …", end_line=False)
    r = subprocess.run([python, str(root / "dotfiles.py"), "build"], capture_output=True, text=True)
    if r.returncode != 0:
        _say("binary: build failed", "error")
        print("\n".join((r.stdout + r.stderr).strip().splitlines()[-8:]))
        return False
    _say("binary: rebuilt", "ok")
    return True


def rerun_from_new_binary(root: Path) -> int:
    """Runs this same command with bin/'s new binary and returns its exit
    code. It puts itself on PATH as `dotfiles` first (main)."""
    env = {**os.environ, "DOTFILES_SELF_UPDATED": "1"}
    return subprocess.run([str(root / "bin" / (binary_name() + EXE)), *sys.argv[1:]],
                          env=env).returncode


def cmd_status(root: Path, args) -> int:
    if args.target != "prog":
        config_status(root)
    if args.target == "all":
        print()
    if args.target != "conf":
        args.yes, args.list = False, True
        return cmd_programs(root, args)
    return 0


def config_status(root: Path) -> None:
    files, clones = load_manifest(root)
    width = max((len(e.label) for e in files), default=0)
    for e in files:
        print(f"  {state(e):<14} {e.label:<{width}}  {e.real}")
    for url, dest in clones:
        print(f"  {'ok' if dest.exists() else 'not cloned':<14} {url}  {dest}")
    print("\ndiffers: `diff` shows it, `save` keeps the live file | not saved: `save`"
          " | not installed: `install conf`")


def cmd_diff(root: Path, args) -> int:
    files, _ = load_manifest(root)
    for e in files:
        if state(e) != "differs":
            continue
        old = e.repo.read_text(encoding="utf-8", errors="replace").splitlines()
        new = e.real.read_text(encoding="utf-8", errors="replace").splitlines()
        sys.stdout.writelines(line + "\n" for line in difflib.unified_diff(
            old, new, f"repo/{e.label}", str(e.real), lineterm=""))
    return 0


def cmd_save(root: Path, args) -> int:
    files, _ = load_manifest(root)
    for e in files:
        s = state(e)
        if s in ("differs", "not saved"):
            copy_into_repo(e.real, e.repo)
            print(f"  saved    {e.label}")
        elif s in ("not installed", "missing"):
            print(f"  skipped  {e.label} (no file at {e.real})")

    saved = [e.label for e in files if e.repo.exists()]
    if args.no_commit or not saved:
        return 0
    git(root, "add", "--", *saved)
    if git(root, "diff", "--cached", "--quiet", check=False).returncode == 0:
        print("Nothing to commit.")
        return 0
    message = args.message or f"Save dotfiles {datetime.date.today().isoformat()}"
    git(root, "commit", "-q", "-m", message)
    git(root, "log", "-1", "--stat", "--format=Committed %h: %s")
    return 0


def cmd_install(root: Path, args) -> int:
    if args.target == "prog":
        return cmd_programs(root, args)
    install_configs(root, args)
    if args.target == "conf" or args.dry_run:
        return 0
    print()
    return cmd_programs(root, args)


def install_configs(root: Path, args) -> None:
    files, clones = load_manifest(root)
    stamp = timestamp()
    dry = "(dry run) " if args.dry_run else ""
    changed = 0
    # Clones first: a tracked file inside a clone's folder would create the
    # folder, and an existing folder is never cloned into.
    for url, dest in clones:
        if dest.exists():
            continue
        print(f"  {dry}clone     {url} -> {dest}")
        if not args.dry_run:
            if not shutil.which("git"):
                print("            skipped: git is not installed")
                continue
            subprocess.run(["git", "clone", "-q", url, str(dest)], check=True)
    for e in files:
        s = state(e)
        if s in ("ok",):
            continue
        if s in ("not saved", "missing"):
            print(f"  skipped   {e.label} (not in the repo)")
            continue
        changed += 1
        if e.label == "git/.gitconfig":
            keep_identity_from(e.real, args.dry_run)
        if e.real.exists():
            backup = e.real.with_name(f"{e.real.name}.bak-{stamp}")
            print(f"  {dry}backup    {e.real} -> {backup.name}")
            if not args.dry_run:
                shutil.copy2(e.real, backup)
        print(f"  {dry}install   {e.label} -> {e.real}")
        if not args.dry_run:
            e.real.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(e.repo, e.real)
            if e.executable and os_key() != "windows":
                os.chmod(e.real, 0o755)
    print(f"{dry}Config files: {changed} installed, {len(files) - changed} unchanged")
    if not args.dry_run:
        install_command(root)


def cmd_bootstrap(root: Path | None, args) -> int:
    """New machine: install git if needed, clone the repo, put this binary in
    its bin/, then run install (configs, then the program checklist)."""
    url = args.repo or built_repo_url()
    dest = Path(args.dir).expanduser() if args.dir else DEFAULT_CLONE
    if not url:
        try:
            url = input("Dotfiles repo URL to clone: ").strip()
        except EOFError:
            url = ""
        if not url:
            print("No repo URL; pass --repo <url>.")
            return 1
    print("This will:\n"
          f"  1. install git if missing\n"
          f"  2. clone {url} into {dest} (or pull)\n"
          f"  3. install the config files (replaced files are backed up)\n"
          f"  4. open the program checklist")
    if not args.yes:
        try:
            if input("Continue? [Y/n] ").strip().lower() not in ("", "y", "yes"):
                print("Cancelled.")
                return 1
        except EOFError:
            print("\nNot a terminal: pass --yes to go ahead.")
            return 1

    # 1. git (Windows: also look for one installed since this terminal opened)
    if not shutil.which("git"):
        from dotfiles_setup.installers import refresh_path_from_registry
        refresh_path_from_registry()
    if not shutil.which("git"):
        print("\nInstalling git …")
        catalog = load_catalog(bundled("programs.toml"))
        from dotfiles_setup import Context, run_setup
        run_setup(Context(placeholders(), os_key()), catalog, git_identity_file(),
                  setup_git_identity, assume_yes=True, list_only=False,
                  only={"git"}, prefer="release")
        if not shutil.which("git"):
            print("git still isn't on PATH: install it and run this again.")
            return 1

    # 2. clone, or update an existing clone
    if (dest / "manifest.toml").exists() and (dest / ".git").exists():
        print(f"\nUpdating {dest} …")
        if subprocess.run(["git", "-C", str(dest), "pull", "--ff-only"]).returncode != 0:
            print("  git pull failed (local changes?); using it as is")
    elif dest.exists() and any(dest.iterdir()):
        print(f"{dest} exists and isn't your dotfiles repo; pass --dir <folder>.")
        return 1
    else:
        print()
        if subprocess.run(["git", "clone", url, str(dest)]).returncode != 0:
            return 1

    # This binary goes into the clone's bin/ (not tracked), for everyday use
    # (under its release name, with the commit it was built from, so
    # `update` knows when to rebuild it)
    if FROZEN:
        target = dest / "bin" / (binary_name() + EXE)
        if Path(sys.executable).resolve() != target.resolve():
            target.parent.mkdir(exist_ok=True)
            shutil.copy2(sys.executable, target)
            print(f"  copied to {target}")
        if built_commit():
            (dest / "bin" / (binary_name() + ".commit")).write_text(built_commit() + "\n",
                                                                     encoding="utf-8")
        if built_source():
            (dest / "bin" / (binary_name() + ".source")).write_text(built_source() + "\n",
                                                                     encoding="utf-8")

    # 3 + 4. configs, then the checklist
    print()
    args.target, args.dry_run, args.yes, args.list = "all", False, False, False
    code = cmd_install(dest, args)
    print("\nFrom now on: dotfiles <command> (in a new terminal)")
    return code


def cmd_programs(root: Path, args) -> int:
    from dotfiles_setup import Context, run_setup
    ctx = Context(placeholders(), os_key())
    only = {k.strip() for k in getattr(args, "only", "").split(",") if k.strip()} or None
    catalog = load_catalog(root / "programs.toml")
    return run_setup(ctx, catalog, git_identity_file(), setup_git_identity,
                     assume_yes=args.yes, list_only=args.list, only=only,
                     prefer=getattr(args, "prefer", None))


def cmd_update(root: Path, args) -> int:
    if args.yes:
        print("Program updates are now in: dotfiles install prog", file=sys.stderr)
    if os.environ.get("DOTFILES_SELF_UPDATED") == "1":
        return 0  # (rerun by the older binary, which pulled and rebuilt)
    return self_update(root, args.list)


def cmd_new(root: Path, args) -> int:
    from dotfiles_setup import Context, run_setup
    from dotfiles_setup.workspace import LANGUAGES, new_workspace
    if args.list_languages:
        for key, label, group in LANGUAGES:
            print(f"  {key:<8} {label:<24} {group}")
        return 0
    if not args.name:
        sys.exit("Give the workspace a name: dotfiles new <name> [--lang cpp,python]")
    catalog = load_catalog(root / "programs.toml")
    values = placeholders()
    ctx = Context(values, os_key())

    def run_tools(only: set, assume_yes: bool) -> int:
        return run_setup(ctx, catalog, git_identity_file(), setup_git_identity,
                         assume_yes=assume_yes, list_only=False, only=only)
    return new_workspace(root, catalog, os_key(), Path(values["HOME"]), args, run_tools)


def cmd_git_identity(root: Path, args) -> int:
    setup_git_identity(dry_run=False)
    return 0


def cmd_build(root: Path, args) -> int:
    if getattr(sys, "frozen", False):
        sys.exit("build runs from the script: python dotfiles.py build")
    name = binary_name()

    # Build files go in a cache folder outside the repo
    if os_key() == "windows":
        cache = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "dotfiles-build"
        venv_python = cache / "venv" / "Scripts" / "python.exe"
    else:
        cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "dotfiles-build"
        venv_python = cache / "venv" / "bin" / "python"

    # Use the PyInstaller installed for this Python; otherwise set one up in the cache
    has_pyinstaller = subprocess.run(
        [sys.executable, "-c", "import PyInstaller"], capture_output=True).returncode == 0
    if has_pyinstaller:
        build_python = Path(sys.executable)
    else:
        build_python = venv_python
        if not venv_python.exists():
            print(f"Installing PyInstaller in {cache} …")
            subprocess.run([sys.executable, "-m", "venv", str(cache / "venv")], check=True)
            subprocess.run([str(venv_python), "-m", "pip", "install", "-q", "pyinstaller"],
                           check=True)

    # Store the repo's URL in the binary, so on a new machine it knows what
    # to clone (https, so a public repo clones without signing in)
    url = git(root, "remote", "get-url", "origin", check=False, capture=True).stdout.strip()
    if url.startswith("git@github.com:"):
        url = "https://github.com/" + url[len("git@github.com:"):]
    if not url:
        print("Note: no `origin` remote, so the binary won't know what to clone "
              "(bootstrap will ask for the URL).")
    commit = git(root, "rev-parse", "HEAD", check=False, capture=True).stdout.strip()
    source = source_hash(root)  # (the binary compares it with its source on start)
    info = root / "dotfiles_setup" / "_build_info.py"
    text = (f'"""Written by `dotfiles.py build`; not tracked."""\n'
            f"REPO_URL = {url!r}\nBUILD_COMMIT = {commit!r}\nSOURCE_HASH = {source!r}\n")
    if not info.is_file() or info.read_text(encoding="utf-8") != text:
        info.write_text(text, encoding="utf-8")

    # The old binary is moved aside, not overwritten: it may be running (Windows
    # locks it), and comes back if the build fails
    target = root / "bin" / (name + EXE)
    old = target.with_name(target.name + f".{os.getpid()}.old")
    if target.exists():
        target.replace(old)

    result = subprocess.run([
        str(build_python), "-m", "PyInstaller", "--onefile", "--noconfirm", "--log-level", "WARN",
        "--name", name,
        "--distpath", str(root / "bin"),
        "--workpath", str(cache / "work"),
        "--specpath", str(cache),
        # bootstrap needs the program list before the repo is cloned
        "--add-data", f"{root / 'programs.toml'}{os.pathsep}.",
        "--hidden-import", "dotfiles_setup._build_info",
        str(root / "dotfiles.py"),
    ])
    if result.returncode != 0 or not target.exists():
        if old.exists() and not target.exists():
            old.replace(target)
        sys.exit("Build failed.")
    if old.exists() and not _locked(old):
        old.unlink()
    (root / "bin" / (name + ".commit")).write_text(commit + "\n", encoding="utf-8")
    (root / "bin" / (name + ".source")).write_text(source + "\n", encoding="utf-8")
    print(f"Built bin/{name}{EXE}" + (f" (clones {url})" if url else ""))
    return 0


def cmd_release(root: Path, args) -> int:
    """Uploads bin/'s binaries to a new GitHub Release, so a new machine can
    download one from .../releases/latest/download/<name>."""
    if not shutil.which("gh"):
        sys.exit("release needs the GitHub CLI (gh), signed in: dotfiles install prog --only gh,gh-login")
    binaries = sorted(p for p in (root / "bin").glob("dotfiles-*")
                      if p.is_file() and p.suffix in ("", ".exe"))
    if not binaries:
        sys.exit("No binaries in bin/: run build first (on Windows and in WSL).")
    # Warn about binaries older than the code they're built from
    # (_build_info.py is left out: each build rewrites it)
    sources = [root / "dotfiles.py", root / "programs.toml",
               *(p for p in root.glob("dotfiles_setup/*.py") if p.name != "_build_info.py")]
    newest_source = max(p.stat().st_mtime for p in sources)
    stale = [p.name for p in binaries if p.stat().st_mtime < newest_source]
    if stale:
        print(f"Older than the code (rebuild them first?): {', '.join(stale)}")
    if git(root, "status", "--porcelain", check=False, capture=True).stdout.strip():
        print("Note: there are uncommitted changes; the release is of the last pushed commit.")
    branch = git(root, "branch", "--show-current", capture=True).stdout.strip()
    base = "v" + datetime.date.today().strftime("%Y.%m.%d")
    existing = set(subprocess.run(["gh", "release", "list", "--json", "tagName", "--jq", ".[].tagName"],
                                  cwd=root, capture_output=True, text=True).stdout.split())
    tag, n = base, 2
    while tag in existing:
        tag, n = f"{base}.{n}", n + 1
    print(f"Release {tag} from {branch}: {', '.join(p.name for p in binaries)}")
    if not args.yes:
        if input("Upload? [y/N] ").strip().lower() not in ("y", "yes"):
            return 1
    subprocess.run(["gh", "release", "create", tag, *map(str, binaries), "--target", branch,
                    "--title", f"dotfiles {tag}",
                    "--notes", "Download the binary for your OS and run it on a new machine: it "
                               "installs git, clones this repo and sets everything up."],
                   cwd=root, check=True)
    return 0


class Parser(argparse.ArgumentParser):
    """Help without argparse's usage line (the option list says the same);
    wrong input prints what was wrong, then the same help as -h."""

    def format_help(self) -> str:
        f = self._get_formatter()
        f.add_text(self.description)
        for group in self._action_groups:
            f.start_section(group.title)
            f.add_text(group.description)
            f.add_arguments(group._group_actions)
            f.end_section()
        f.add_text(self.epilog)
        return f.format_help()

    def error(self, message: str):
        # The help below already lists the choices: drop argparse's copy
        message = re.sub(r" \(choose from .*\)$", "", message)
        message = re.sub(r"^argument <command>: invalid choice: (.*)", r"unknown command \1", message)
        message = re.sub(r"^argument ", "", message)
        sys.stderr.write(f"error: {message}\n\n")
        self.print_help(sys.stderr)
        self.exit(2)


class HelpFormatter(argparse.HelpFormatter):
    """Lists the commands without argparse's extra {a,b,c} line above them."""

    def _format_action(self, action):
        if isinstance(action, argparse._SubParsersAction):
            return "".join(self._format_action(a) for a in action._get_subactions())
        return super()._format_action(action)


TARGETS = {"conf": "conf", "config": "conf", "configs": "conf",
           "prog": "prog", "program": "prog", "programs": "prog", "all": "all"}


def add_target(p: argparse.ArgumentParser, conf: str, prog: str) -> None:
    p.add_argument("target", nargs="?", default="all", metavar="conf|prog|all",
                   help=f"conf: {conf}; prog: {prog}; all: both (default)")


def add_program_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("-y", "--yes", action="store_true", help="prog: run the checked items without the checklist")
    p.add_argument("--list", action="store_true", help="prog: only show the checklist's items")
    p.add_argument("--only", default="", metavar="IDS",
                   help="prog: comma-separated items to show/install, e.g. git,gh,gh-login")
    p.add_argument("--prefer", choices=["build", "release", "pkg", "via"],  # pkg: winget/pacman/aur/apt
                   metavar="METHOD",
                   help="prog: install method where a program offers it: build, release, pkg or via")


def check_target(p: argparse.ArgumentParser, args) -> None:
    """Resolves args.target, and rejects options that don't apply to it."""
    target = TARGETS.get(args.target)
    if not target:
        p.error(f"unknown target '{args.target}': use conf, prog or all"
                + (f" (for one program: install prog --only {args.target})" if args.command == "install" else ""))
    args.target = target
    if args.command != "install":
        return
    if target == "prog" and args.dry_run:
        p.error("--dry-run is for conf; prog has --list")
    if target == "conf" and args.yes:
        p.error("--yes needs prog")
    for option in ("list", "only", "prefer"):
        if target != "prog" and getattr(args, option):
            p.error(f"--{option} needs prog: dotfiles install prog --{option}")


def main() -> int:
    # Print each line as it happens, so it stays in order with git's output
    # (and don't crash on ✓ or → when output goes to a pipe on Windows)
    sys.stdout.reconfigure(line_buffering=True, errors="replace")
    sys.stderr.reconfigure(errors="replace")
    parser = Parser(
        prog="dotfiles", formatter_class=HelpFormatter,
        description="dotfiles: a git-synced bootstrap script for Linux and Windows configs and dev work")
    sub = parser.add_subparsers(dest="command", title="commands", metavar="<command>")
    p = sub.add_parser("help", help="show this help, or a command's")
    p.add_argument("topic", nargs="?", metavar="command")
    p = sub.add_parser("status", help="show which config files differ and which programs are installed")
    add_target(p, "config files", "programs")
    sub.add_parser("diff", help="show differences line by line (repo -> real file)")
    p = sub.add_parser("save", help="copy real files into the repo and commit")
    p.add_argument("-m", "--message", help="commit message")
    p.add_argument("--no-commit", action="store_true", help="copy and stop; don't commit")
    p = sub.add_parser("install", help="install config files, programs or both")
    add_target(p, "copy repo files to their real locations",
               "checklist to install or update programs, packages and accounts")
    p.add_argument("-n", "--dry-run", action="store_true", help="conf: show what would happen")
    add_program_options(p)
    p.add_argument("--no-setup", action="store_true", help=argparse.SUPPRESS)  # (old name of `install conf`)
    add_program_options(sub.add_parser("setup"))  # (old name of `install prog`; not listed)
    p = sub.add_parser("update", help="pull the dotfiles repo and rebuild the binary if it changed")
    p.add_argument("--list", action="store_true", help="only show whether there's something new")
    p.add_argument("-y", "--yes", action="store_true", help=argparse.SUPPRESS)  # (from before `install prog`)
    p = sub.add_parser("new", help="create a coding workspace (folders, Makefile, tools, git)")
    p.add_argument("name", nargs="?", help="workspace name, also its folder name")
    p.add_argument("--lang", metavar="LANGS",
                   help="comma-separated languages (skips the picker), e.g. cpp,python")
    p.add_argument("--dir", help="parent folder (default: ~/dev)")
    p.add_argument("--no-tools", action="store_true", help="don't offer to install missing tools")
    p.add_argument("--github", choices=["no", "private", "public"], metavar="VISIBILITY",
                   help="no, private or public: create a GitHub repo and push (default: ask)")
    p.add_argument("-y", "--yes", action="store_true",
                   help="install missing tools without the checklist; don't ask about GitHub")
    p.add_argument("--list-languages", action="store_true", help="list the languages and stop")
    sub.add_parser("git-identity", help="set the git name and email for this machine")
    sub.add_parser("build", help="build the standalone binary for this OS into bin/")
    p = sub.add_parser("release", help="upload bin/'s binaries to a new GitHub Release")
    p.add_argument("-y", "--yes", action="store_true", help="don't ask before uploading")
    p = sub.add_parser("bootstrap", help="new machine: install git, clone the repo, install everything")
    p.add_argument("--repo", help="repo URL to clone (default: the one built into this binary)")
    p.add_argument("--dir", help=f"where to clone it (default: {DEFAULT_CLONE})")
    p.add_argument("-y", "--yes", action="store_true", help="don't ask before starting")
    for action in sub._choices_actions:  # each command's help starts with what it does
        sub.choices[action.dest].description = f"dotfiles {action.dest}: {action.help}"
    args, extra = parser.parse_known_args()
    if extra:  # (argparse reports these from the top level; show the command's own help)
        (sub.choices.get(args.command) or parser).error(f"unrecognized arguments: {' '.join(extra)}")
    if args.command == "help":
        if args.topic and args.topic not in sub.choices:
            parser.error(f"unknown command '{args.topic}'")
        (sub.choices[args.topic] if args.topic else parser).print_help()
        return 0

    if args.command == "setup":
        print("`dotfiles setup` is now `dotfiles install prog`\n", file=sys.stderr)
        args.command, args.target, args.dry_run = "install", "prog", False
    elif args.command == "install" and args.no_setup:
        print("`dotfiles install --no-setup` is now `dotfiles install conf`\n", file=sys.stderr)
        args.target = "conf"
    if args.command in ("install", "status"):
        check_target(sub.choices[args.command], args)

    commands = {"status": cmd_status, "diff": cmd_diff, "save": cmd_save,
                "install": cmd_install, "update": cmd_update, "new": cmd_new,
                "git-identity": cmd_git_identity, "build": cmd_build,
                "release": cmd_release, "bootstrap": cmd_bootstrap}
    root = repo_root()
    command = args.command
    programs_only = getattr(args, "target", None) == "prog"
    if root is None and (command is None or command == "install" and args.target == "all"):
        # A downloaded binary, outside any clone: set the machine up
        command = "bootstrap"
        for name, value in (("repo", None), ("dir", None), ("yes", False)):
            if not hasattr(args, name):
                setattr(args, name, value)
    if root is None and command != "bootstrap" and not programs_only:
        sys.exit(f"Not inside the dotfiles repo. Run with no command to clone it to "
                 f"{DEFAULT_CLONE} and set up this machine, or run from the repo.")
    if command is None:
        parser.print_help()
        return 0
    from dotfiles_setup.tui import set_title
    set_title(f"dotfiles {command}")  # (the old tab name comes back at exit)
    if FROZEN and root is not None and command not in ("build", "release", "bootstrap"):
        if os.environ.get("DOTFILES_SELF_UPDATED") == "1":
            install_command(root)  # (rerun by an older binary: this one goes on PATH)
        elif command != "update":  # (update pulls from GitHub first, then checks)
            stale = running_stale(root)
            if stale:
                print("dotfiles")
                if rebuild_binary(root, stale):
                    print()
                    return rerun_from_new_binary(root)
                print("  carrying on with this binary\n")
    if programs_only and root is None:
        root = bundled("programs.toml").parent  # the program list packed into the binary
    code = commands[command](root, args)
    if command == "bootstrap" and FROZEN and os_key() == "windows" and sys.stdin.isatty():
        input("\nPress Enter to close.")  # double-clicked: keep the window open
    return code


def quit_now(message: str, code: int) -> None:
    """Ctrl+C or end of input: restore the cursor, say so, and exit without
    waiting for background checks (their threads would hold up the exit)."""
    try:
        if sys.stdout.isatty():
            sys.stdout.write("\x1b[?25h")
        print(f"\n{message}", flush=True)
        from dotfiles_setup.tui import restore_title  # (os._exit skips atexit)
        restore_title()
    finally:
        os._exit(code)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        quit_now("Cancelled.", 130)
    except EOFError:
        quit_now("Cancelled (end of input).", 1)
