"""Getting programs onto the machine: release downloads, builds from git,
package managers, PATH, and the single elevated (admin) batch on Windows.

Test mode: when DOTFILES_HOME is set, installs go inside that folder, and
system-wide changes (package managers, registry, admin steps) are only
printed, never run.
"""

import codecs
import collections
import json
import os
import queue
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import pathlinks
from .tui import DIM, GREEN, RED, RESET, enable_vt, fit, keep_title

WINDOWS = os.name == "nt"
EXE = ".exe" if WINDOWS else ""
USER_AGENT = "dotfiles-setup"


def _is_wsl() -> bool:
    try:
        return "microsoft" in Path("/proc/version").read_text().lower()
    except OSError:
        return False


WSL = not WINDOWS and _is_wsl()


def add_user_bin_to_path(ctx) -> None:
    """Linux: ~/.local/bin is only on PATH in interactive shells (.bashrc), so
    programs installed there (oh-my-posh, claude, ours) would look missing."""
    if WINDOWS:
        return
    # First, as .bashrc puts it: our copies win over system packages
    parts = os.environ.get("PATH", "").split(os.pathsep)
    if WSL:  # Windows' PATH (/mnt/c/...) would offer Windows' npm, dotnet, ... as Linux ones
        parts = [p for p in parts if not p.startswith("/mnt/")]
    for d in (str(Path.home() / ".local" / "bin"), str(ctx.linkdir)):
        if d not in parts:
            parts.insert(0, d)
    os.environ["PATH"] = os.pathsep.join(parts)


class SetupError(Exception):
    pass


def rmtree(path: Path) -> None:
    """Deletes a folder, read-only files included (git's packs on Windows,
    which shutil.rmtree can't delete)."""
    def retry(func, p, _):
        os.chmod(p, stat.S_IWRITE)
        func(p)
    if not os.path.lexists(path):
        return
    try:
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=retry)
        else:
            shutil.rmtree(path, onerror=retry)
    except OSError:
        pass


def _windows_ps_module_path() -> str | None:
    """PSModulePath as a new Windows process gets it. PowerShell 7 adds its own
    module folders, and Windows PowerShell started under it then can't load
    some core commands (Get-FileHash, which the GHCup installer uses)."""
    import winreg
    parts = []
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(root, key) as k:
                parts.append(os.path.expandvars(winreg.QueryValueEx(k, "PSModulePath")[0]))
        except OSError:
            pass
    return ";".join(p for p in parts if p) or None


# ─── Running tools: one live line, full output in a log ─────────────────────

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(\x07|\x1b\\)")


def _took(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 60}m {s % 60:02d}s" if s >= 60 else f"{s}s"


def resolve(cmd):
    """cmd with its program's full path on Windows: starting a bare name only
    finds .exe files there, so npm (npm.cmd) and gradle (gradle.bat) wouldn't
    start ("file not found")."""
    if WINDOWS and not isinstance(cmd, str) and cmd and not os.path.isabs(cmd[0]):
        found = shutil.which(cmd[0])
        if found:
            return [found, *cmd[1:]]
    return cmd


def stream(ctx, cmd, label: str, ok_if: str | None = None, **kwargs) -> None:
    """Runs cmd showing one line that follows its output, then a result line.
    The full output goes to the run's log; on failure its last lines and the
    log's path are printed. (Prompts still show: the line includes the
    unfinished last line, and input comes from the terminal.)
    ok_if: regex for output that makes a non-zero exit count as done."""
    shown = cmd if isinstance(cmd, str) else " ".join(cmd)
    if not isinstance(cmd, str) and cmd[0] == "sudo" and subprocess.run(["sudo", "-v"]).returncode != 0:
        raise SetupError("sudo failed")  # (asks for the password up front, on its own line)
    log = ctx.open_log()
    log.write(f"\n── {label}\n$ {shown}\n")
    tty = sys.stdout.isatty()
    if tty:
        enable_vt()
    width = shutil.get_terminal_size((100, 30)).columns - 1
    tail: collections.deque = collections.deque(maxlen=30)
    start = time.monotonic()

    def show(text: str) -> None:
        if tty:
            sys.stdout.write("\r\x1b[K" + fit(f"  {label} … {_took(time.monotonic() - start)}  "
                                              f"{DIM}{text}{RESET}", width))
            sys.stdout.flush()

    show("")
    try:
        proc = subprocess.Popen(resolve(cmd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kwargs)
    except OSError as e:
        if tty:
            sys.stdout.write("\r\x1b[K")
        raise SetupError(f"can't run {shown.split()[0]}: {e}")
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    partial, last = "", ""
    # A thread reads, so the line redraws every second even while the tool
    # is silent (opam building a compiler prints nothing for many minutes)
    chunks: queue.Queue = queue.Queue()

    def reader() -> None:
        while chunk := proc.stdout.read1(65536):
            chunks.put(chunk)
        chunks.put(b"")

    threading.Thread(target=reader, daemon=True).start()
    try:
        while True:
            try:
                chunk = chunks.get(timeout=1)
            except queue.Empty:
                show(_ANSI.sub("", partial).strip() or last)
                continue
            if not chunk:
                break
            partial += decoder.decode(chunk)
            *done, partial = re.split(r"\r\n|\r|\n", partial)
            for line in done:
                line = _ANSI.sub("", line).rstrip()
                if line.strip():
                    log.write(line + "\n")
                    tail.append(line)
                    last = line.strip()
            show(_ANSI.sub("", partial).strip() or last)
        rc = proc.wait()
        keep_title()
    except BaseException:  # Ctrl+C reaches the tool too; let it stop
        try:
            proc.wait(timeout=10)
        except BaseException:
            proc.kill()
        raise
    finally:
        if tty:
            sys.stdout.write("\r\x1b[K")
            sys.stdout.flush()
    rest = _ANSI.sub("", partial + decoder.decode(b"", final=True)).rstrip()
    if rest.strip():
        log.write(rest + "\n")
        tail.append(rest)
    took = time.monotonic() - start
    ok, bad, bar = (f"{GREEN}✓{RESET}", f"{RED}✗{RESET}", f"{DIM}│{RESET}") if tty else ("✓", "✗", "│")
    matched = next((l.strip() for l in tail if ok_if and re.search(ok_if, l)), None) if rc else None

    def result(suffix: str) -> str:  # (a long label is cut, never the mark after it)
        return fit(f"  {label}", max(width - len(_ANSI.sub("", suffix)), 20)) + suffix

    if rc == 0 or matched:
        extra = f": {matched}" if matched else (f" {_took(took)}" if took >= 5 else "")
        print(result(f" {ok}{extra}"), flush=True)
        return
    log.write(f"(exit code {rc})\n")
    print(result(f" {bad} exit code {rc}"))
    for line in tail:
        print(f"  {bar} {line}")
    print(f"  Full output: {ctx.log_path}", flush=True)
    # (build steps run through cmd or sh: name the tool from the step instead)
    tool = label.split()[1] if label.startswith("$ ") and len(label.split()) > 1 else \
        Path(shown.split()[0] if isinstance(cmd, str) else cmd[0]).stem
    err = SetupError(f"{tool} exited with code {rc}")
    err.returncode = rc
    raise err


# ─── Context ────────────────────────────────────────────────────────────────

class Context:
    """Where things go on this machine, plus work queued for later."""

    def __init__(self, values: dict, os_key: str):
        self.os = os_key
        self.values = values
        self.test_mode = bool(os.environ.get("DOTFILES_HOME"))
        self.home = Path(values["HOME"])
        if WINDOWS:
            local = Path(values["LOCALAPPDATA"])
            self.root = local / "Programs" / "dotfiles"
            self.cache = local / "dotfiles-build"
        else:
            self.root = self.home / ".local" / "opt" / "dotfiles"
            cache_base = (self.home / ".cache" if self.test_mode
                          else Path(os.environ.get("XDG_CACHE_HOME") or self.home / ".cache"))
            self.cache = cache_base / "dotfiles-build"
            self.linkdir = self.home / ".local" / "bin"
        self.admin_lines: list[tuple[str, str, bool]] = []  # (description, PowerShell, last)
        self.token = os.environ.get("GITHUB_TOKEN") or _gh_token()
        self.lists: dict = {}       # package-manager listings, read once per run
        self.apt_updated = False
        self.removed_dirs: set[str] = set()  # folders old copies were removed from
        self.programs: list = []             # (program, spec) offered here, for PATH checks
        self.assume_yes = False              # --yes: package managers don't ask either
        self.log_path: Path | None = None    # the tools' full output, this run
        self._log = None
        self.admin_failed: list[str] = []    # admin steps that failed
        if WINDOWS:
            # Real folders, as the stored PATH is read (see pathlinks)
            os.environ["PATH"] = pathlinks.real(os.environ.get("PATH", ""))
            ps = _windows_ps_module_path()
            if ps:
                os.environ["PSModulePath"] = ps
            else:
                os.environ.pop("PSModulePath", None)

    def open_log(self):
        """The log file tools write to this run (made on first use; the 20
        newest are kept)."""
        if self._log is None:
            logs = self.cache / "logs"
            logs.mkdir(parents=True, exist_ok=True)
            for old in sorted(logs.glob("*.log"))[:-19]:
                old.unlink(missing_ok=True)
            self.log_path = logs / time.strftime("%Y-%m-%d-%H%M%S.log")
            self._log = open(self.log_path, "a", encoding="utf-8", buffering=1)
        return self._log

    def queue_admin(self, description: str, powershell: str, last: bool = False) -> None:
        """last: run after every other admin step (removing the PowerShell
        that may be running this)."""
        # (same step twice: Lua and LuaRocks are one winget package)
        if not any(d == description or p == powershell for d, p, _ in self.admin_lines):
            self.admin_lines.append((description, powershell, last))

    def system(self, cmd: list[str], description: str, interactive: bool = False,
               ok_if: str | None = None, **kwargs) -> None:
        """Runs a command that changes the system (skipped in test mode).
        interactive: the command asks questions, so it gets the terminal."""
        if self.test_mode:
            print(f"  (test mode) would run: {' '.join(cmd)}")
            return
        if not interactive:
            stream(self, cmd, description, ok_if=ok_if, **kwargs)
            return
        print(f"  {description}: {' '.join(cmd)}", flush=True)
        result = subprocess.run(resolve(cmd), **kwargs)
        keep_title()
        if result.returncode != 0:
            raise SetupError(f"{cmd[0]} exited with code {result.returncode}")


def _gh_token() -> str | None:
    # A GitHub login (gh) avoids the API's 60-requests-an-hour limit
    if not shutil.which("gh"):
        return None
    try:
        out = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10)
        return out.stdout.strip() or None
    except Exception:
        return None


# ─── Versions ───────────────────────────────────────────────────────────────

def version_tuple(text: str | None) -> tuple | None:
    if not text:
        return None
    # git-describe style (v0.0-4080-gc1271a0): the commit count is the real version
    m = re.search(r"(\d+(?:\.\d+)+)-(\d+)-g[0-9a-f]{6,}", text)
    if m:
        return tuple(int(x) for x in m.group(1).split(".")) + (int(m.group(2)),)
    m = re.search(r"\d+(?:\.\d+)+", text) or re.search(r"\d+", text)
    return tuple(int(x) for x in m.group(0).split(".")) if m else None


def version_text(v: tuple | None) -> str:
    return ".".join(str(x) for x in v) if v else "?"


def program_version(prog: dict, text: str | None) -> tuple | None:
    """The version in a program's --version output; `version_pattern` picks
    it when the first number isn't it (ctags: "6.2.0(p6.2.20261011.0)")."""
    pattern = prog.get("version_pattern")
    m = re.search(pattern, text or "") if pattern else None
    return version_tuple(m.group(1) if m else text)


def older(v: tuple | None, latest: tuple | None) -> bool:
    """v < latest, with missing parts as 0 (0.76 is 0.76.0)."""
    if not v or not latest:
        return False
    n = max(len(v), len(latest))
    return tuple(v) + (0,) * (n - len(v)) < tuple(latest) + (0,) * (n - len(latest))


def run_quiet(cmd: list[str], timeout: int = 20) -> str:
    try:
        out = subprocess.run(resolve(cmd), capture_output=True, text=True, timeout=timeout,
                             stdin=subprocess.DEVNULL, errors="replace")
        return (out.stdout or "") + (out.stderr or "")
    except Exception:
        return ""
    finally:
        keep_title()


def installed_version(prog: dict, path: str) -> tuple | None:
    if prog.get("version_from") == "install":
        return recorded_version(path)
    return program_version(prog, run_quiet([path, *prog.get("version_args", ["--version"])]))


# Release installs record their tag here, for programs with no version flag
VERSION_FILE = ".dotfiles-version"


def recorded_version(path: str) -> tuple | None:
    """The release tag setup recorded in the install folder holding path
    (the program's folder or one above it), if any."""
    p = Path(path)
    try:
        p = p.resolve()
    except OSError:
        pass
    for folder in list(p.parents)[:4]:
        f = folder / VERSION_FILE
        if f.is_file():
            return version_tuple(f.read_text(encoding="utf-8").strip())
    return None


def vswhere(prop: str) -> str:
    exe = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / \
        "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    if not exe.exists():
        return ""
    return run_quiet([str(exe), "-latest", "-products", "*", "-requires",
                      "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", prop]).strip()


def vcvars() -> str:
    install = vswhere("installationPath")
    path = Path(install) / "VC" / "Auxiliary" / "Build" / "vcvars64.bat" if install else None
    if not path or not path.exists():
        raise SetupError("VS Build Tools with the C++ workload aren't installed")
    return str(path)


def appx_version(name: str) -> tuple | None:
    out = run_quiet(["powershell", "-NoProfile", "-Command",
                     f"(Get-AppxPackage {name} | Select-Object -First 1).Version"])
    return version_tuple(out.strip())


# ─── Web ────────────────────────────────────────────────────────────────────

def http_json(url: str, token: str | None = None):
    headers = {"User-Agent": USER_AGENT}
    if token and "api.github.com" in url:
        headers["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
        return json.load(r)


def github_releases(repo: str, token: str | None, tag_pattern: str | None = None) -> list:
    """Stable releases, highest version first (GitHub lists them by date, and
    projects publish patches for older versions after newer ones).
    With tag_pattern, keeps only matching tags, prereleases included (for
    projects like ctags-win32 that mark every build as a prerelease)."""
    releases = http_json(f"https://api.github.com/repos/{repo}/releases?per_page=100", token)
    if tag_pattern:
        keep = [r for r in releases if not r.get("draft") and re.search(tag_pattern, r["tag_name"])]
    else:
        keep = [r for r in releases if not r.get("draft") and not r.get("prerelease")]
    return sorted(keep, key=lambda r: version_tuple(r["tag_name"]) or (), reverse=True)


def github_asset(releases: list, pattern: str):
    """Newest release with a file matching pattern: (tag, name, url) or None."""
    for r in releases:
        for a in r.get("assets", []):
            if re.search(pattern, a["name"]):
                return r["tag_name"], a["name"], a["browser_download_url"]
    return None


def special_release(source: str, os_key: str):
    """Latest version from non-GitHub sources: (version text, file name, url),
    with name/url None for sources installed by a script."""
    if source == "go":
        for entry in http_json("https://go.dev/dl/?mode=json"):
            if not entry.get("stable"):
                continue
            for f in entry["files"]:
                if f["os"] == os_key and f["arch"] == "amd64" and f["kind"] == "archive":
                    return entry["version"], f["filename"], "https://go.dev/dl/" + f["filename"]
    if source == "node":
        for entry in http_json("https://nodejs.org/dist/index.json"):
            if entry.get("lts"):
                v = entry["version"]
                name = f"node-{v}-win-x64.zip" if os_key == "windows" else f"node-{v}-linux-x64.tar.xz"
                return v, name, f"https://nodejs.org/dist/{v}/{name}"
    if source == "dotnet":
        index = http_json("https://dotnetcli.blob.core.windows.net/dotnet/release-metadata/releases-index.json")
        active = [e for e in index["releases-index"] if e.get("support-phase") == "active"]
        best = max(active, key=lambda e: version_tuple(e["channel-version"]))
        return best["latest-sdk"], best["channel-version"], None
    if source == "gradle":
        current = http_json("https://services.gradle.org/versions/current")
        return current["version"], f"gradle-{current['version']}-bin.zip", current["downloadUrl"]
    if source == "jdtls":
        # Eclipse publishes the newest build under a fixed name, with no version API
        return None, "jdt-language-server-latest.tar.gz", \
            "https://download.eclipse.org/jdtls/snapshots/jdt-language-server-latest.tar.gz"
    if source in ("rustup", "claude", "ghcup", "yay"):
        return None, None, None  # these install and update themselves
    raise SetupError(f"unknown release source {source!r}")


def download(ctx: Context, url: str, name: str) -> Path:
    folder = ctx.cache / "downloads"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    if path.exists() and path.stat().st_size > 0:
        print(f"  using downloaded {name}")
        return path
    part = path.with_name(name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while chunk := r.read(1 << 20):
            f.write(chunk)
            done += len(chunk)
            if total:
                print(f"\r  downloading {name}  {done * 100 // total:3d}% of {total >> 20} MB",
                      end="", flush=True)
    print()
    part.replace(path)
    return path


# ─── Unpacking and placing ──────────────────────────────────────────────────

def unpack(archive: Path, target: Path, command: str) -> None:
    target.mkdir(parents=True, exist_ok=True)
    name = archive.name.lower()
    if name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            z.extractall(target)
            for info in z.infolist():  # keep Unix execute bits
                mode = (info.external_attr >> 16) & 0o777
                if mode and not WINDOWS:
                    os.chmod(target / info.filename, mode)
    elif re.search(r"\.(tar\.gz|tgz|tar\.xz|tar\.bz2)$", name):
        print(f"  unpacking {archive.name} ...", flush=True)
        with tarfile.open(archive) as t:
            t.extractall(target, filter="tar")
    elif name.endswith(".7z.exe"):  # self-extracting archive (PortableGit)
        subprocess.run([str(archive), f"-o{target}", "-y"], check=True,
                       stdout=subprocess.DEVNULL)
    elif name.endswith(".gz"):  # one gzipped program (scala-cli, cs on Linux)
        import gzip
        dest = target / (command + EXE)
        with gzip.open(archive, "rb") as src, open(dest, "wb") as out:
            shutil.copyfileobj(src, out)
        os.chmod(dest, 0o755)
    else:  # a single program file
        dest = target / (command + EXE)
        shutil.copyfile(archive, dest)
        os.chmod(dest, 0o755)


def place(ctx: Context, prog_id: str, staging: Path) -> Path:
    """Moves a finished install from staging to its final folder."""
    final = ctx.root / prog_id
    old = ctx.root / f".{prog_id}.old"
    rmtree(old)
    if final.exists():
        try:
            final.rename(old)
        except OSError as e:
            raise SetupError(f"can't replace {final} (is the program running?): {e}")
    staging.rename(final)
    rmtree(old)
    return final


def staging_dir(ctx: Context, prog_id: str) -> Path:
    path = ctx.root / f".{prog_id}.new"
    rmtree(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def find_bin(dest: Path, command: str, bin_glob: str | None) -> Path:
    if bin_glob:
        matches = sorted(dest.glob(bin_glob))
        if matches:
            return matches[0]
    hits = sorted(dest.rglob(command + EXE), key=lambda p: len(p.parts))
    if not hits:
        raise SetupError(f"installed, but {command + EXE} wasn't found in {dest}")
    return hits[0].parent


# ─── PATH ───────────────────────────────────────────────────────────────────

def expose(ctx: Context, bin_dir: Path, dest: Path, command: str) -> None:
    """Makes the program runnable: user PATH on Windows, ~/.local/bin links on Linux."""
    os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
    if WINDOWS:
        # An update can change the folder (cmake-4.5.1-... -> cmake-4.5.2-...):
        # the old version's entry goes
        remove_user_path(ctx, dest, missing_only=True)
        add_user_path(ctx, str(bin_dir), command)
        return
    ctx.linkdir.mkdir(parents=True, exist_ok=True)
    os.environ["PATH"] = str(ctx.linkdir) + os.pathsep + os.environ["PATH"]
    # Link every program in a bin folder; only the command itself when the
    # bin folder is the install root (full of libraries)
    files = ([bin_dir / command] if bin_dir == dest else
             [p for p in bin_dir.iterdir() if p.is_file() and os.access(p, os.X_OK)])
    for f in files:
        link = ctx.linkdir / f.name
        if link.is_symlink() or not link.exists():
            if link.is_symlink():
                link.unlink()
            link.symlink_to(f)
        else:
            print(f"  {link} isn't a link; left alone")


def add_user_path(ctx: Context, folder: str, command: str | None = None) -> None:
    """Adds folder to the user PATH; with command, ahead of any other user
    PATH folder that has that command (Program Files\\dotnet, say), so the new
    copy is the one that runs."""
    if ctx.test_mode:
        with open(ctx.home / "dotfiles-path.txt", "a", encoding="utf-8") as f:
            f.write(folder + "\n")
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0,
                        winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")
            value = pathlinks.real(value)
        except FileNotFoundError:
            value, kind = "", winreg.REG_EXPAND_SZ
        parts, rival = path_with(value, folder, command)
        if parts is None:
            return
        winreg.SetValueEx(key, "Path", 0, kind, pathlinks.short(";".join(parts)))
    broadcast_environment_change()
    print(f"  added to your PATH{', ahead of ' + rival if rival else ''}: {folder}")


def path_with(value: str, folder: str, command: str | None) -> tuple[list | None, str | None]:
    """A PATH value's entries with folder added (None: already right), and the
    entry it went ahead of: the first other folder holding command."""
    same = lambda p: p.rstrip("\\").lower() == folder.rstrip("\\").lower()
    parts = [p for p in value.split(";") if p]
    rival = next((p for p in parts if command and not same(p)
                  and (Path(os.path.expandvars(p)) / (command + EXE)).is_file()), None)
    at = next((i for i, p in enumerate(parts) if same(p)), None)
    if at is not None and (rival is None or at < parts.index(rival)):
        return None, None
    # (an entry of ours behind the rival moves ahead of it)
    parts = [p for p in parts if not same(p)]
    if rival is None:
        parts.append(folder)
    else:
        parts.insert(parts.index(rival), folder)
    return parts, rival


def set_user_env(ctx: Context, name: str, value: str) -> None:
    if ctx.test_mode or not WINDOWS:
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_WRITE) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
    os.environ[name] = value
    broadcast_environment_change()


def broadcast_environment_change() -> None:
    # Tells Explorer (and new terminals it starts) that the environment changed
    import ctypes
    result = ctypes.c_ulong()
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000,
                                             ctypes.byref(result))


# Profile / .bashrc command that reloads PATH in an open terminal (a program
# can't change the PATH of the shell that started it)
RELOAD_PATH = "Update-Path" if WINDOWS else "update-path"


def registry_path() -> tuple[str, str]:
    """(system PATH, user PATH) as stored, to tell whether a run changed them
    (Windows; open terminals keep their old PATH)."""
    if not WINDOWS:
        return ("", "")
    import winreg
    out = []
    for root, sub in ((winreg.HKEY_LOCAL_MACHINE,
                       r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(root, sub) as key:
                out.append(pathlinks.real(winreg.QueryValueEx(key, "Path")[0]))
        except OSError:
            out.append("")
    return out[0], out[1]


def check_on_path(ctx: Context, prog: dict, spec: dict) -> None:
    """After a package-manager install: the command must run. Some installers
    don't add themselves to PATH when silent (Icarus Verilog); `pkg_bin` names
    their folder, which is then added to the user PATH."""
    # (the saved PATH: this terminal's may still have a folder an uninstaller took off it)
    found = shutil.which(prog["command"], path=registry_path_list())
    if ctx.test_mode or (found and "\\windowsapps\\" not in found.lower()):  # (Store stubs)
        return
    folders = spec.get("pkg_bin", [])
    for folder in [folders] if isinstance(folders, str) else folders:
        folder = Path(os.path.expandvars(folder))
        if (folder / (prog["command"] + EXE)).exists():
            add_user_path(ctx, str(folder))
            os.environ["PATH"] = str(folder) + os.pathsep + os.environ.get("PATH", "")
            return
    raise SetupError(f"installed, but {prog['command']} isn't on PATH")


def registry_path_list() -> str:
    """The PATH a new terminal gets: system PATH, then user PATH (Windows)."""
    return ";".join(os.path.expandvars(p) for p in registry_path() if p)


def our_copy(ctx: Context, prog: dict) -> tuple[Path, tuple | None] | None:
    """(program, version) of the copy in the dotfiles folder, if there is one."""
    dest = ctx.root / prog["id"]
    if not dest.is_dir():
        return None
    for depth in range(4):
        for ext in ([EXE, ".cmd", ".bat"] if WINDOWS else [""]):
            hits = sorted(dest.glob("*/" * depth + prog["command"] + ext))
            if hits:
                return hits[0], installed_version(prog, str(hits[0]))
    return None


def take_over(ctx: Context, prog: dict, spec: dict, exe: Path) -> None:
    """The dotfiles copy is current but another runs first: put ours ahead on
    PATH and remove the other the way a fresh install would."""
    dest = ctx.root / prog["id"]
    expose(ctx, exe.parent, dest, prog["command"])
    remove_old_copies(ctx, prog, spec)
    after_move(ctx, prog, dest)


def runs_first(command: str) -> str | None:
    """Which copy of command a new terminal would run."""
    return shutil.which(command, path=registry_path_list()) if WINDOWS else shutil.which(command)


def ours_runs(ctx: Context, prog: dict) -> str | None:
    """None if a new terminal runs the dotfiles copy; else what runs instead."""
    path = runs_first(prog["command"])
    if not path or ctx.test_mode:
        return None
    try:
        if ctx.root in Path(path).resolve().parents:
            return None
    except OSError:
        return None
    return f"installed, but {Path(path).parent} still comes first on PATH"


# ─── Other programs' folders ahead on PATH ──────────────────────────────────
# Some installers put a whole toolbox on the system PATH, which comes before
# the user PATH: Free Pascal's folder has its own make 3.82, gcc, ld, ...

def _same_folder(a: str, b: str) -> bool:
    return os.path.expandvars(a).rstrip("\\").lower() == os.path.expandvars(b).rstrip("\\").lower()


def path_copies(command: str) -> list[Path]:
    """Every copy of command a new terminal could run, first one first (Windows)."""
    out, seen = [], set()
    for folder in registry_path_list().split(";"):
        key = folder.rstrip("\\").lower()
        if not folder or key in seen:
            continue
        seen.add(key)
        for ext in (EXE, ".cmd", ".bat"):
            p = Path(folder) / (command + ext)
            if p.is_file():
                out.append(p)
                break
    return out


def _own_copy_test(spec: dict) -> Callable[[Path], bool]:
    """Whether a copy is the one this program's package installed, told by its
    path: winget's package folder, Chocolatey's lib folder, `pkg_bin`."""
    pkg = spec.get("pkg") or {}
    parts = []
    if pkg.get("winget"):
        parts.append(f"\\winget\\packages\\{pkg['winget'].lower()}_")
    if pkg.get("choco"):
        parts.append(f"\\chocolatey\\lib\\{pkg['choco'].lower()}\\")
    folders = spec.get("pkg_bin", [])
    folders = [folders] if isinstance(folders, str) else folders
    return lambda p: (any(s in str(p).lower() for s in parts)
                      or any(_same_folder(str(p.parent), f) for f in folders))


def _is_system_folder(folder: Path) -> bool:
    windir = os.environ.get("SystemRoot", r"C:\Windows").rstrip("\\").lower()
    f = str(folder).rstrip("\\").lower()
    return f == windir or f.startswith(windir + "\\")


def shadowing(ctx: Context, spec: dict, command: str) -> tuple[Path, Path] | None:
    """(folder whose copy runs first, this program's own copy behind it), when
    another folder's copy of command wins; None when the program's own copy
    runs, or can't be told by its path. Windows' own folders are never moved."""
    if not WINDOWS or ctx.test_mode:
        return None
    copies = path_copies(command)
    mine = _own_copy_test(spec)
    if len(copies) < 2 or mine(copies[0]):
        return None
    own = next((c for c in copies[1:] if mine(c)), None)
    first = copies[0].parent
    if own is None or _is_system_folder(first):
        return None
    try:
        if ctx.root in first.resolve().parents or first.resolve() == ctx.root:
            return None
    except OSError:
        return None
    return first, own


def shadowed_commands(folder: Path) -> list[str]:
    """Commands in folder that a later PATH folder also has: what moving
    folder to the end of PATH changes."""
    later, after = [], False
    for f in registry_path_list().split(";"):
        if f and _same_folder(f, str(folder)):
            after = True
        elif f and after:
            later.append(Path(f))
    try:
        names = sorted(p.stem for p in folder.iterdir()
                       if p.suffix.lower() in (EXE, ".cmd", ".bat") and p.is_file())
    except OSError:
        return []
    return [n for n in names
            if any((d / (n + ext)).is_file() for d in later for ext in (EXE, ".cmd", ".bat"))]


def folder_owner(ctx: Context, folder: Path) -> str | None:
    """The offered program the folder belongs to, to name it: one whose only
    copy on PATH is there (Free Pascal for FPC's bin, not the make and grep
    it also holds)."""
    for prog, _ in ctx.programs:
        if not any((folder / (prog["command"] + ext)).is_file() for ext in (EXE, ".cmd", ".bat")):
            continue
        copies = path_copies(prog["command"])
        if len(copies) == 1 and _same_folder(str(copies[0].parent), str(folder)):
            return prog["name"]
    return None


def demote_folder(ctx: Context, folder: Path) -> None:
    """Moves folder to the end of PATH, so other copies of its programs run
    first: last on the user PATH (its own programs still run from there), and
    off the system PATH (an admin step)."""
    f = str(folder)
    if ctx.test_mode:
        print(f"  (test mode) would move to the end of PATH: {f}")
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0,
                        winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")
            value = pathlinks.real(value)
        except FileNotFoundError:
            value, kind = "", winreg.REG_EXPAND_SZ
        parts = [p for p in value.split(";") if p]
        if not (parts and _same_folder(parts[-1], f)):
            parts = [p for p in parts if not _same_folder(p, f)] + [f]
            winreg.SetValueEx(key, "Path", 0, kind, pathlinks.short(";".join(parts)))
            broadcast_environment_change()
            print(f"  moved to the end of your PATH: {f}")
    if any(_same_folder(p, f) for p in machine_path_entries()):
        # (user PATH first: its programs stay on PATH even if this step fails)
        ctx.queue_admin(f"Remove {f} from the system PATH (now last on the user PATH)",
                        _remove_machine_path_ps(f))


def demote_new_shadows(ctx: Context, before: str) -> None:
    """After installs: a folder this run put on PATH (system or user) that now
    hides other programs' own copies goes to the end of PATH."""
    if not WINDOWS or ctx.test_mode:
        return
    old = {p.rstrip("\\").lower() for p in before.split(";") if p}
    done = set()
    for prog, spec in ctx.programs:
        hit = shadowing(ctx, spec, prog["command"])
        if not hit or str(hit[0]).rstrip("\\").lower() in old | done:
            continue
        first, own = hit
        owner = folder_owner(ctx, first)
        print(f"\n── PATH: {first}{f' ({owner})' if owner else ''} hides {prog['name']} ({own.parent})")
        demote_folder(ctx, first)
        done.add(str(first).rstrip("\\").lower())


def refresh_path_from_registry() -> None:
    """After a package manager install, pick up the PATH it set."""
    if not WINDOWS:
        return
    import winreg
    parts = []
    for root, sub in ((winreg.HKEY_LOCAL_MACHINE,
                       r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(root, sub) as key:
                parts.append(os.path.expandvars(pathlinks.real(winreg.QueryValueEx(key, "Path")[0])))
        except FileNotFoundError:
            pass
    current = os.environ.get("PATH", "")
    known = {p.lower() for p in current.split(";")}
    extra = [p for p in ";".join(parts).split(";") if p and p.lower() not in known]
    os.environ["PATH"] = current + (";" + ";".join(extra) if extra else "")


def other_copies(ctx: Context, command: str) -> list[Path]:
    """Copies of command on PATH that aren't ours (our ~/.local/bin entries
    are links into ctx.root, so they don't count)."""
    found, seen = [], set()
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if not folder:
            continue
        p = Path(folder) / (command + EXE)
        try:
            key = str(p.resolve()).lower()
            if p.exists() and ctx.root not in p.resolve().parents and key not in seen:
                seen.add(key)
                found.append(p)
        except OSError:
            pass
    return found


# ─── Where an installed copy came from ──────────────────────────────────────

@dataclass
class Origin:
    kind: str        # dotfiles | choco | winget | nvm | pacman | apt | file | other
    ident: str = ""  # package id, or the file / folder

    def text(self) -> str:
        return {"dotfiles": "dotfiles", "nvm": "nvm", "choco": f"Chocolatey {self.ident}",
                "winget": f"winget {self.ident}", "pacman": f"pacman {self.ident}",
                "apt": f"apt {self.ident}"}.get(self.kind, self.ident)


_LIST_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_LOCK = threading.Lock()


def _listing(ctx: Context, name: str, read) -> dict:
    """read() once per run, even when several checks ask at the same time."""
    with _LOCKS_LOCK:
        lock = _LIST_LOCKS.setdefault(name, threading.Lock())
    with lock:
        if name not in ctx.lists:
            try:
                ctx.lists[name] = read()
            except Exception:
                ctx.lists[name] = {}
    return ctx.lists[name]


def winget_installed(ctx: Context) -> dict:
    """lower-case id -> id, for every package winget knows is installed."""
    def read():
        if not WINDOWS or not shutil.which("winget"):
            return {}
        ctx.cache.mkdir(parents=True, exist_ok=True)
        out = ctx.cache / "winget-export.json"
        run_quiet(["winget", "export", "-o", str(out), "--accept-source-agreements",
                   "--disable-interactivity"], timeout=180)
        data = json.loads(out.read_text(encoding="utf-8-sig"))
        return {p["PackageIdentifier"].lower(): p["PackageIdentifier"]
                for s in data.get("Sources", []) for p in s.get("Packages", [])}
    return _listing(ctx, "winget", read)


def winget_upgrades(ctx: Context) -> dict:
    """lower-case id -> (installed, available) for what winget can upgrade."""
    def read():
        if not WINDOWS or not shutil.which("winget"):
            return {}
        text = run_quiet(["winget", "upgrade", "--accept-source-agreements", "--disable-interactivity"],
                         timeout=180)
        lines = text.splitlines()
        head = next((i for i, l in enumerate(lines) if re.search(r"\bId\b.*\bVersion\b.*\bAvailable\b", l)), None)
        if head is None:
            return {}
        h = lines[head]
        cols = [h.index(c) for c in ("Id", "Version", "Available")] + [h.find("Source")]
        found = {}
        for l in lines[head + 2:]:
            if not l.strip() or "upgrades available" in l:
                break
            pid = l[cols[0]:cols[1]].strip()
            found[pid.lower()] = (l[cols[1]:cols[2]].strip(), l[cols[2]:cols[3] if cols[3] > 0 else None].strip())
        return found
    return _listing(ctx, "winget-upgrades", read)


def choco_installed(ctx: Context) -> dict:
    def read():
        if not WINDOWS or not shutil.which("choco"):
            return {}
        rows = [l.split("|") for l in run_quiet(["choco", "list", "-r"], 120).splitlines() if "|" in l]
        return {r[0].lower(): r[0] for r in rows}
    return _listing(ctx, "choco", read)


def choco_upgrades(ctx: Context) -> dict:
    def read():
        if not WINDOWS or not shutil.which("choco"):
            return {}
        rows = [l.split("|") for l in run_quiet(["choco", "outdated", "-r"], 180).splitlines()
                if l.count("|") >= 2]
        return {r[0].lower(): (r[1], r[2]) for r in rows}
    return _listing(ctx, "choco-upgrades", read)


def _candidates(spec: dict, manager: str) -> list[str]:
    """Package ids a program may be installed under: `replaces` and `pkg`
    (an id ending in * matches every id starting with the rest)."""
    out = []
    for table in (spec.get("replaces") or {}, spec.get("pkg") or {}):
        if table.get(manager):
            out.append(table[manager])
    return out


def _match(ids: list[str], installed: dict) -> list[str]:
    hits = []
    for i in ids:
        if i.endswith("*"):
            hits += [v for k, v in installed.items() if k.startswith(i[:-1].lower())]
        elif i.lower() in installed:
            hits.append(installed[i.lower()])
    return list(dict.fromkeys(hits))


def winget_match(ctx: Context, spec: dict) -> list[str]:
    """winget ids this program is installed under. `winget export` leaves some
    packages out (oh-my-posh), so exact ids it misses are asked about one by one."""
    ids = _candidates(spec, "winget")
    hits = _match(ids, winget_installed(ctx))
    if hits or not WINDOWS or not shutil.which("winget"):
        return hits
    for i in ids:
        if i.endswith("*"):
            continue
        key = f"winget-list:{i.lower()}"
        if key not in ctx.lists:
            out = run_quiet(["winget", "list", "--id", i, "-e", "--accept-source-agreements",
                             "--disable-interactivity"], 120)
            ctx.lists[key] = i.lower() in out.lower()
        if ctx.lists[key]:
            hits.append(i)
    return hits


def _rc(cmd: list[str]) -> tuple[int, str]:
    try:
        r = subprocess.run(resolve(cmd), capture_output=True, text=True, timeout=30, errors="replace")
        return r.returncode, r.stdout.strip()
    except Exception:
        return 1, ""


def detect_origin(ctx: Context, spec: dict, path: str | None) -> Origin:
    if not path or not os.path.isabs(path):
        return Origin("other", path or "")
    p = Path(path)
    try:
        real = p.resolve()
    except OSError:
        real = p
    if real == ctx.root or ctx.root in real.parents:
        return Origin("dotfiles")
    user_bin = Path.home() / ".local" / "bin"
    is_file = p.parent == user_bin and p.is_file() and not p.is_symlink()
    if WINDOWS:
        nvm = os.environ.get("NVM_SYMLINK", "").rstrip("\\").lower()
        if (nvm and str(p).lower().startswith(nvm)) or "\\nvm" in str(real).lower():
            return Origin("nvm")
        # Git for Windows brings its own less, sed, ...: those copies are part of Git
        git = shutil.which("git")
        git_root = next((d for d in Path(git).resolve().parents
                         if (d / "usr" / "bin").is_dir() and (d / "cmd").is_dir()), None) if git else None
        if git_root and Path(git).name.lower() != p.name.lower() and git_root in real.parents:
            return Origin("other", f"Git's folder, {p.parent}")
        hits = _match(_candidates(spec, "choco"), choco_installed(ctx))
        # (a Chocolatey shim, or a package that ran an installer, like golang's MSI)
        if hits and ("chocolatey" in str(p).lower() or not winget_match(ctx, spec)):
            return Origin("choco", hits[0])
        hits = winget_match(ctx, spec)
        if hits:
            return Origin("winget", hits[0])
        return Origin("file", str(p)) if is_file else Origin("other", str(p.parent))
    if shutil.which("pacman"):
        rc, owner = _rc(["pacman", "-Qqo", str(real)])
        if rc == 0 and owner:
            return Origin("pacman", owner.splitlines()[0])
    elif shutil.which("dpkg"):
        for q in (str(p), str(real)):
            rc, out = _rc(["dpkg", "-S", q])
            if rc == 0 and ":" in out:
                return Origin("apt", out.split(":", 1)[0].strip())
    return Origin("file", str(p)) if is_file else Origin("other", str(p.parent))


def arp_entries(pattern: str) -> list[tuple[str, str, str]]:
    """(name, version, PowerShell that removes it) of Programs and Features
    entries whose name matches pattern (Windows): MSI installs first, then
    setup .exe packages (PowerShell's .exe registers itself and its MSI
    separately; with the MSI gone first, the .exe only unregisters itself)."""
    if not WINDOWS:
        return []
    import winreg
    msis, exes = [], []
    for root, sub in ((winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
                      (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                      (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall")):
        try:
            key = winreg.OpenKey(root, sub)
        except OSError:
            continue
        with key:
            for i in range(winreg.QueryInfoKey(key)[0]):
                try:
                    with winreg.OpenKey(key, winreg.EnumKey(key, i)) as entry:
                        values = {}
                        for name in ("DisplayName", "DisplayVersion", "UninstallString",
                                     "QuietUninstallString"):
                            try:
                                values[name] = str(winreg.QueryValueEx(entry, name)[0])
                            except OSError:
                                values[name] = ""
                except OSError:
                    continue
                if not re.search(pattern, values["DisplayName"]):
                    continue
                found = (values["DisplayName"], values["DisplayVersion"])
                code = re.search(r"msiexec(?:\.exe)?\s+/[xi]\s*(\{[0-9A-Fa-f-]{36}\})", values["UninstallString"], re.I)
                exe = re.fullmatch(r'\s*"([^"]+)"\s*(.*)', values["QuietUninstallString"])
                if code:
                    msis.append((*found, _msi_uninstall_ps(code.group(1))))
                elif exe:
                    exes.append((*found, _uninstall_ps(exe.group(1), exe.group(2) + " /norestart")))
    return msis + exes


def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _uninstall_ps(exe: str, args: str) -> str:
    # 3010: done, but files in use go at the next restart
    return (f"$p = Start-Process -FilePath {_ps_quote(exe)} -ArgumentList {_ps_quote(args)} -Wait -PassThru; "
            "$global:LASTEXITCODE = $p.ExitCode; "
            "if ($p.ExitCode -eq 3010) { Write-Host '  done; some files go at the next restart'; "
            "$global:LASTEXITCODE = 0 }")


def _msi_uninstall_ps(code: str) -> str:
    # MSIRESTARTMANAGERCONTROL=Disable: Windows Installer would otherwise close
    # programs using the files, which closed the terminal running setup (setup
    # took that for Ctrl+C and said "Cancelled"). Files in use go at the next
    # restart instead.
    return _uninstall_ps("msiexec.exe", f"/x {code} /qn /norestart MSIRESTARTMANAGERCONTROL=Disable")


def winget_user_scope(path: str | Path) -> bool:
    """A winget package installed for this user only (portable and zip
    packages, under %LOCALAPPDATA%\\Microsoft\\WinGet): winget refuses to
    remove those from an administrator prompt."""
    base = (Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet").resolve()
    p = Path(path)
    return any(base == q or base in q.parents for q in (p, p.resolve()))


def queue_package_removal(ctx: Context, spec: dict, name: str, ident: str, last: bool, older: bool,
                          path: str | Path | None = None) -> None:
    """Removes a winget package: user-scope ones right away (no admin);
    others in the admin batch, through their Programs and Features entries
    when spec's `arp` names them (winget run elevated doesn't always find
    packages it lists otherwise, like PowerShell's), else winget."""
    what = f"the older {name}" if older else name
    ids = winget_match(ctx, spec) or [ident]
    if path and winget_user_scope(path):
        for pid in ids:
            ctx.system(["winget", "uninstall", "--id", pid, "-e", "--scope", "user", "--silent",
                        "--accept-source-agreements", "--disable-interactivity"],
                       f"removing {what} (winget {pid})")
        return
    entries = arp_entries(spec["arp"]) if spec.get("arp") else []
    for display, version, ps in entries:
        ctx.queue_admin(f"Remove {what} ({display} {version})", ps, last)
    if entries:
        return
    for pid in ids:
        ctx.queue_admin(f"Remove {what} (winget {pid})",
                        f"winget uninstall --id {pid} -e --silent --accept-source-agreements "
                        "--disable-interactivity", last)


def remove_old_copies(ctx: Context, prog: dict, spec: dict) -> None:
    """After a new copy is in place: removes every older copy on PATH that a
    package manager or a plain file put there, so it can't come first.
    System packages (pacman, apt) are only noted; a copy of unknown origin
    on the system PATH has its folder moved to the end of PATH."""
    name, last = prog["name"], prog["id"] == "pwsh"  # (pwsh: may be running this)
    for path in other_copies(ctx, prog["command"]):
        o = detect_origin(ctx, spec, str(path))
        if o.kind in ("choco", "winget", "file"):
            ctx.removed_dirs.add(str(path.parent).rstrip("\\").lower())
        if o.kind == "choco":
            ctx.queue_admin(f"Remove the older {name} (Chocolatey {o.ident})",
                            f"choco uninstall {o.ident} -y --no-progress", last)
        elif o.kind == "winget":
            queue_package_removal(ctx, spec, name, o.ident, last, older=True, path=path)
        elif o.kind == "file":
            files = [path] + [path.with_name(c + EXE) for c in prog.get("companions", [])]
            for f in files:
                if not f.exists():
                    continue
                if ctx.test_mode:
                    print(f"  (test mode) would delete the older {f}")
                else:
                    f.unlink()
                    print(f"  deleted the older {f}")
        elif o.kind in ("other",):
            print(f"  another {prog['command']} remains in {o.ident}")
            # On the system PATH it still runs first (the user PATH comes
            # after): its folder moves to the end instead
            folder = path.parent
            if (WINDOWS and not o.ident.startswith("Git's folder") and not _is_system_folder(folder)
                    and any(_same_folder(p, str(folder)) for p in machine_path_entries())):
                demote_folder(ctx, folder)


def prune_user_path(ctx: Context) -> None:
    """Drops user PATH entries for folders an old copy was removed from, once
    they're gone (uninstallers clean the system PATH, not the user one)."""
    if not WINDOWS or ctx.test_mode or not ctx.removed_dirs:
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0,
                        winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")
            value = pathlinks.real(value)
        except FileNotFoundError:
            return
        parts = [p for p in value.split(";") if p]
        keep = [p for p in parts if not (os.path.expandvars(p).rstrip("\\").lower() in ctx.removed_dirs
                                         and not os.path.exists(os.path.expandvars(p)))]
        if len(keep) == len(parts):
            return
        winreg.SetValueEx(key, "Path", 0, kind, pathlinks.short(";".join(keep)))
    broadcast_environment_change()
    for p in parts:
        if p not in keep:
            print(f"  removed from your PATH (folder is gone): {p}")


def shorten_user_path(ctx: Context) -> None:
    """Stores the user PATH in its short form (see pathlinks), covering
    entries package managers added themselves."""
    if not WINDOWS or ctx.test_mode:
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0,
                        winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            return
        new = pathlinks.short(pathlinks.drop_dead(value))
        if new != value:
            winreg.SetValueEx(key, "Path", 0, kind, new)
    pathlinks.remove_unused(new)
    if new != value:
        broadcast_environment_change()
        print(f"  shortened your PATH: {len(value)} -> {len(new)} characters")


def machine_path_entries() -> list[str]:
    if not WINDOWS:
        return []
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment") as key:
            return [os.path.expandvars(p) for p in winreg.QueryValueEx(key, "Path")[0].split(";") if p]
    except OSError:
        return []


def _remove_machine_path_ps(folder: str) -> str:
    """PowerShell that drops one folder from the system PATH, keeping the
    other entries exactly as stored (%SystemRoot% stays unexpanded)."""
    f = folder.rstrip("\\").replace("'", "''")
    return ("$k = Get-Item 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Environment'; "
            "$p = $k.GetValue('Path', '', 'DoNotExpandEnvironmentNames'); "
            f"$n = ($p -split ';' | Where-Object {{ $_ -and $_.TrimEnd('\\') -ne '{f}' }}) -join ';'; "
            "Set-ItemProperty -Path $k.PSPath -Name Path -Value $n -Type ExpandString")


def after_move(ctx: Context, prog: dict, dest: Path) -> None:
    """Fix-ups once a program that lived elsewhere now runs from dotfiles."""
    if not WINDOWS:
        return
    pid = prog["id"]
    if pid == "git":
        # Claude Code runs commands in Git Bash and needs to know where it is now
        bash = dest / "bin" / "bash.exe"
        if bash.exists() or ctx.test_mode:
            set_user_env(ctx, "CLAUDE_CODE_GIT_BASH_PATH", str(bash))
            print(f"  CLAUDE_CODE_GIT_BASH_PATH = {bash}")
        # Git for Windows' Unix tools were on PATH; keep them there
        for sub in ("usr\\bin", "mingw64\\bin"):
            if any(e.rstrip("\\").lower().endswith("\\git\\" + sub) for e in machine_path_entries()):
                add_user_path(ctx, str(dest / sub))
    elif pid == "dotnet":
        # Visual Studio keeps its own .NET in Program Files (it still finds it
        # without PATH); off PATH, so `dotnet` runs the new one
        pf = str(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "dotnet")
        if any(e.rstrip("\\").lower() == pf.lower() for e in machine_path_entries()):
            ctx.queue_admin(f"Take {pf} off the system PATH (Visual Studio keeps using it)",
                            _remove_machine_path_ps(pf))


# ─── Install methods ────────────────────────────────────────────────────────

def install_release(ctx: Context, prog: dict, spec: dict, latest) -> None:
    pid, command = prog["id"], prog["command"]
    release = spec["release"]
    source = release.get("source")

    if source == "rustup":
        if shutil.which("rustup"):
            ctx.system(["rustup", "update", "stable"], "updating Rust")
        elif WINDOWS:
            exe = download(ctx, "https://win.rustup.rs/x86_64", "rustup-init.exe")
            ctx.system([str(exe), "-y"], "installing Rust")
        else:
            # --no-modify-path: the tracked .bashrc already adds ~/.cargo/bin
            ctx.system(["sh", "-c", "curl --proto '=https' -sSf https://sh.rustup.rs | sh -s -- -y --no-modify-path"],
                       "installing Rust")
        os.environ["PATH"] = str(Path.home() / ".cargo" / "bin") + os.pathsep + os.environ["PATH"]
        return
    if source == "yay":
        # The AUR helper, built from the AUR itself (needs base-devel and git)
        src = ctx.cache / "src" / "yay-bin"
        rmtree(src)
        src.parent.mkdir(parents=True, exist_ok=True)
        ctx.system(["git", "clone", "-q", "https://aur.archlinux.org/yay-bin.git", str(src)],
                   "downloading yay's package recipe")
        # (asks before replacing an existing yay package, unless --yes)
        yes = ["--noconfirm"] if getattr(ctx, "assume_yes", False) else []
        ctx.system(["makepkg", "-si", *yes], "building and installing yay", interactive=not yes, cwd=src)
        return
    if source == "claude":
        if shutil.which("claude"):
            ctx.system(["claude", "update"], "updating Claude Code")
            return
        cmd = (["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                "irm https://claude.ai/install.ps1 | iex"] if WINDOWS else
               ["sh", "-c", "curl -fsSL https://claude.ai/install.sh | bash"])
        ctx.system(cmd, "installing Claude Code")
        os.environ["PATH"] = str(Path.home() / ".local" / "bin") + os.pathsep + os.environ["PATH"]
        return
    if source == "ghcup":
        # The official installer: ghcup, GHC and cabal (Windows also sets up MSYS2)
        if shutil.which("ghcup"):
            ctx.system(["ghcup", "install", "ghc", "recommended", "--set"], "updating GHC")
            ctx.system(["ghcup", "install", "cabal", "recommended", "--set"], "updating cabal")
        elif WINDOWS:
            script = download(ctx, "https://www.haskell.org/ghcup/sh/bootstrap-haskell.ps1",
                              "bootstrap-haskell.ps1")
            ctx.system(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                        "-DisableCurl"], "installing ghcup, GHC and cabal")
        else:
            # (leaves .bashrc alone: the tracked one already adds ~/.ghcup/bin)
            env = dict(os.environ, BOOTSTRAP_HASKELL_NONINTERACTIVE="1", BOOTSTRAP_HASKELL_ADJUST_BASHRC="")
            ctx.system(["sh", "-c", "curl --proto '=https' --tlsv1.2 -sSf https://get-ghcup.haskell.org | sh"],
                       "installing ghcup, GHC and cabal", env=env)
        expose_dir(ctx, ghcup_bin())
        return
    if source == "dotnet":
        _, channel, _ = latest["release"]
        staging = staging_dir(ctx, pid)
        if WINDOWS:
            script = download(ctx, "https://dot.net/v1/dotnet-install.ps1", "dotnet-install.ps1")
            base = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                    "-InstallDir", str(staging)]
            flag = {"channel": "-Channel", "runtime": "-Runtime"}
        else:
            script = download(ctx, "https://dot.net/v1/dotnet-install.sh", "dotnet-install.sh")
            base = ["bash", str(script), "--install-dir", str(staging)]
            flag = {"channel": "--channel", "runtime": "--runtime"}
        stream(ctx, [*base, flag["channel"], channel], f"installing the .NET {channel} SDK")
        # Projects built for older .NET versions still need their runtimes:
        # bring along every runtime the current (other) .NET has (the new
        # SDK's own channel comes with it)
        for kind, ver in other_dotnet_runtimes(ctx):
            if ver != channel:
                stream(ctx, [*base, flag["runtime"], kind, flag["channel"], ver],
                       f"adding the {kind} {ver} runtime (the old .NET had it)")
        dest = place(ctx, pid, staging)
        expose(ctx, dest, dest, command)
        # DOTNET_ROOT tells every .NET app where runtimes are; with a .NET in
        # Program Files (Visual Studio's), apps keep finding theirs there
        pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "dotnet" / "dotnet.exe"
        if not (WINDOWS and pf.exists()):
            set_user_env(ctx, "DOTNET_ROOT", str(dest))
        after_move(ctx, prog, dest)
        return

    tag, name, url = latest["release"]
    path = download(ctx, url, name)
    if name.endswith(".msixbundle"):
        # Setup usually runs inside Windows Terminal, which can't be replaced
        # while it runs: the update then applies when it next starts
        ctx.system(["powershell", "-NoProfile", "-Command",
                    f"Add-AppxPackage -Path '{path}' -DeferRegistrationWhenPackagesAreInUse"],
                   f"installing {prog['name']}")
        if prog["id"] == "terminal" and os.environ.get("WT_SESSION"):
            print(f"  {prog['name']} updates when you next start it")
        return
    staging = staging_dir(ctx, pid)
    unpack(path, staging, command)
    if release.get("file"):  # the program has another name in the archive
        hits = sorted((p for p in staging.rglob("*") if p.is_file() and re.search(release["file"], p.name)),
                      key=lambda p: len(p.parts))
        if not hits:
            raise SetupError(f"no file matching {release['file']} in {name}")
        renamed = hits[0].with_name(command + EXE)
        hits[0].rename(renamed)
        os.chmod(renamed, 0o755)
    (staging / VERSION_FILE).write_text(tag + "\n", encoding="utf-8")
    dest = place(ctx, pid, staging)
    finish(ctx, prog, spec, dest, release.get("bin"))


def other_dotnet_runtimes(ctx: Context) -> list[tuple[str, str]]:
    """(dotnet-install runtime name, channel) for each runtime the .NET
    installs already on this machine have (Program Files, PATH, ours)."""
    kinds = {"Microsoft.NETCore.App": "dotnet", "Microsoft.AspNetCore.App": "aspnetcore",
             "Microsoft.WindowsDesktop.App": "windowsdesktop"}
    muxers = {shutil.which("dotnet"), str(ctx.root / "dotnet" / ("dotnet" + EXE))}
    if WINDOWS:
        muxers.add(str(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "dotnet" / "dotnet.exe"))
    found = []
    for m in muxers:
        if not m or not Path(m).exists():
            continue
        for line in run_quiet([m, "--list-runtimes"]).splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] in kinds:
                v = parts[1].split(".")
                found.append((kinds[parts[0]], f"{v[0]}.{v[1]}"))
    return sorted(set(found))


def install_build(ctx: Context, prog: dict, spec: dict, latest) -> None:
    pid, build = prog["id"], spec["build"]
    tag = build.get("branch") or latest["tag"]
    if not tag:
        raise SetupError("couldn't find the latest release tag to build")
    staging = staging_dir(ctx, pid)
    src = staging if build.get("in_place") else ctx.cache / "src" / pid
    rmtree(src)
    if src.exists():
        raise SetupError(f"can't clear {src} (is a program using it?)")
    src.parent.mkdir(parents=True, exist_ok=True)
    clone = ["git", "-c", "advice.detachedHead=false", "clone", "-q", "--depth", "1", "--branch", tag]
    if build.get("recursive"):
        clone += ["--recursive", "--shallow-submodules"]
    stream(ctx, [*clone, f"https://github.com/{prog['repo']}.git", str(src)],
           f"cloning {prog['repo']} at {tag}")
    staging.mkdir(parents=True, exist_ok=True)

    use_vcvars = WINDOWS and "msvc" in build.get("needs", [])
    env = dict(os.environ, HOME=str(ctx.home))  # test mode installs into its own HOME
    commit = run_quiet(["git", "-C", str(src), "rev-parse", "--short", "HEAD"]).strip()
    for step in build["steps"]:
        # {version}, {commit}: for builds that stamp their own version
        cmd = step.format(dest=str(staging).replace("\\", "/"), exe=EXE,
                          version=re.sub(r"^v", "", tag), commit=commit or "unknown")
        label = f"$ {cmd}"
        if WINDOWS:
            if use_vcvars:
                cmd = f'call "{vcvars()}" >nul && {cmd}'
            stream(ctx, f'cmd /d /s /c "{cmd}"', label, cwd=src, env=env)
        else:
            stream(ctx, ["sh", "-c", cmd], label, cwd=src, env=env)
    if build.get("self_install"):
        rmtree(staging)
        print(f"  installed {prog['name']} ({tag})")
        return
    dest = place(ctx, pid, staging)
    finish(ctx, prog, spec, dest, build.get("bin"))


def pkg_manager(spec: dict) -> str | None:
    """The package manager this machine would install spec's `pkg` with:
    winget | choco | pacman | aur | apt, or None when there's no package here."""
    pkg = spec.get("pkg") or {}
    if WINDOWS:
        return "winget" if "winget" in pkg else "choco" if "choco" in pkg else None
    manager = linux_package_manager()
    if manager == "pacman":
        return "pacman" if "pacman" in pkg else "aur" if "aur" in pkg else None
    return "apt" if manager == "apt" and "apt" in pkg else None


WINGET_HASH_MISMATCH = 0x8A150011  # "Installer hash does not match"


def install_pkg(ctx: Context, prog: dict, spec: dict, upgrade: bool = False) -> None:
    """Installs with the package manager; upgrade=True updates the installed
    package in place instead (winget upgrade, choco upgrade, ...)."""
    pkg, manager = spec["pkg"], pkg_manager(spec)
    if manager is None:
        raise SetupError(f"no package for {prog['name']} with this package manager")
    name = pkg[manager]
    if manager == "winget":
        cmd = ["winget", "upgrade" if upgrade else "install", "--id", name, "-e", "--silent",
               "--accept-package-agreements", "--accept-source-agreements"]
        if "winget_override" in pkg and not upgrade:
            cmd += ["--override", pkg["winget_override"]]
        # (already there and current: winget says so and exits with 0x8A15002B)
        label = f"{'updating' if upgrade else 'installing'} {prog['name']} with winget"
        if upgrade and spec.get("winget_reinstall"):
            reinstall_winget(ctx, prog, spec, name)
            return
        try:
            ctx.system(cmd, label, ok_if=r"No available upgrade found")
        except SetupError as e:
            if getattr(e, "returncode", None) != WINGET_HASH_MISMATCH:
                raise
            # The publisher replaced the installer before winget's catalog
            # caught up (Microsoft's JDK did); a refreshed catalog may have it
            ctx.system(["winget", "source", "update"], "refreshing winget's catalog")
            try:
                ctx.system(cmd, label + " (retry)", ok_if=r"No available upgrade found")
            except SetupError:
                raise SetupError("the installer doesn't match winget's catalog (the publisher "
                                 "changed it); try again in a few hours") from None
        refresh_path_from_registry()
        try:
            check_on_path(ctx, prog, spec)
        except SetupError:
            if not spec.get("winget_reinstall"):
                raise
            # Registered as installed, but its files are gone (an upgrade that went wrong)
            print(f"  {prog['command']} is missing: reinstalling")
            reinstall_winget(ctx, prog, spec, name)
    elif manager == "choco":
        verb = "upgrade" if upgrade else "install"
        ctx.queue_admin(f"{verb.title()} {prog['name']} (Chocolatey)", f"choco {verb} {name} -y --no-progress")
    elif manager == "pacman":
        ctx.system(["sudo", "pacman", "-S", "--needed", "--noconfirm", name], f"installing {prog['name']}")
    elif manager == "aur":
        if not ctx.test_mode and (not shutil.which("yay") or _rc(["yay", "--version"])[0] != 0):
            raise SetupError("yay isn't installed or won't start (it's needed for AUR packages)")
        ctx.system(["yay", "-S", "--needed", "--noconfirm", name], f"installing {prog['name']} from the AUR")
    else:
        if not ctx.apt_updated:
            ctx.system(["sudo", "apt-get", "update"], "refreshing the package lists")
            ctx.apt_updated = True
        cmd = ["sudo", "apt-get", "install", "-y", *(["--only-upgrade"] if upgrade else []), name]
        ctx.system(cmd, f"{'updating' if upgrade else 'installing'} {prog['name']}")


def reinstall_winget(ctx: Context, prog: dict, spec: dict, name: str) -> None:
    """Uninstalls, waits until the files are gone, then installs. winget's own
    upgrade starts the new installer while the old uninstaller still runs in
    the background (NSIS restarts itself from a temp folder and returns), and
    it then deletes some of the new files."""
    ctx.system(["winget", "uninstall", "--id", name, "-e", "--silent", "--accept-source-agreements",
                "--disable-interactivity"], f"removing the old {prog['name']}")
    folders = spec.get("pkg_bin", [])
    folders = [Path(os.path.expandvars(f)) for f in ([folders] if isinstance(folders, str) else folders)]
    if not ctx.test_mode:
        wait_until_gone(folders)
    ctx.system(["winget", "install", "--id", name, "-e", "--silent", "--accept-package-agreements",
                "--accept-source-agreements"], f"installing {prog['name']} with winget")
    refresh_path_from_registry()
    check_on_path(ctx, prog, spec)


def wait_until_gone(folders: list[Path], timeout: float = 60) -> None:
    end = time.monotonic() + timeout
    while left := [f for f in folders if f.exists()]:
        if time.monotonic() > end:
            raise SetupError(f"the old copy is still in {left[0]}: close programs that use it, "
                             "delete the folder, then try again")
        time.sleep(0.5)
    time.sleep(2)  # (the uninstaller's last steps: registry, shortcuts)


def nvm_present() -> bool:
    """nvm-windows manages Node here (then setup and update use it for Node)."""
    return WINDOWS and bool(os.environ.get("NVM_HOME") or shutil.which("nvm"))


def update_with_nvm(ctx: Context, prog: dict, spec: dict) -> None:
    """Node under nvm-windows: the newest LTS through nvm, then removes other
    Node installs (winget's, say, or one dotfiles made) that nvm doesn't manage."""
    ctx.system(["nvm", "install", "lts"], "installing the newest Node LTS with nvm")
    ctx.system(["nvm", "use", "lts"], "switching to it (nvm may ask for admin)")
    refresh_path_from_registry()
    remove_old_copies(ctx, prog, spec)
    ours = ctx.root / prog["id"]
    if ours.exists():
        remove_user_path(ctx, ours)
        _delete(ctx, ours)


# Tool used by `via` -> the program id that provides it
VIA_HOST = {"npm": "node", "uv": "uv", "dotnet": "dotnet", "go": "go", "rustup": "rust",
            "ghcup": "haskell", "opam": "opam", "cs": "coursier", "luarocks": "luarocks"}


def ghcup_bin() -> Path:
    return Path("C:/ghcup/bin") if WINDOWS else Path.home() / ".ghcup" / "bin"


def via_bin(tool: str) -> Path | None:
    """Where each tool puts the programs it installs (None: already on PATH)."""
    home = Path.home()
    if tool == "npm":
        return None if WINDOWS else home / ".local" / "bin"
    if tool == "uv":
        out = run_quiet(["uv", "tool", "dir", "--bin"]).strip().splitlines()
        return Path(out[-1]) if out else home / ".local" / "bin"
    if tool == "dotnet":
        return home / ".dotnet" / "tools"
    if tool == "go":
        gobin = run_quiet(["go", "env", "GOBIN"]).strip()
        return Path(gobin) if gobin else Path(run_quiet(["go", "env", "GOPATH"]).strip() or home / "go") / "bin"
    if tool == "rustup":
        return home / ".cargo" / "bin"
    if tool == "ghcup":
        return ghcup_bin()
    if tool == "opam":
        out = run_quiet(["opam", "var", "bin"]).strip().splitlines()
        return Path(out[-1]) if out and os.path.isabs(out[-1]) else None
    if tool == "cs":
        return (Path(os.environ.get("LOCALAPPDATA", "")) / "Coursier" / "data" / "bin" if WINDOWS
                else home / ".local" / "share" / "coursier" / "bin")
    if tool == "luarocks":
        return (Path(os.environ.get("APPDATA", "")) / "luarocks" / "bin" if WINDOWS
                else home / ".luarocks" / "bin")
    return None


def expose_dir(ctx: Context, folder: Path | None) -> None:
    """Puts a tool's own bin folder on PATH (this process, and the user PATH on
    Windows; .bashrc lists these folders on Linux)."""
    if not folder:
        return
    if str(folder) not in os.environ.get("PATH", "").split(os.pathsep):
        os.environ["PATH"] = str(folder) + os.pathsep + os.environ.get("PATH", "")
    if WINDOWS:
        add_user_path(ctx, str(folder))


def opam_pin_below(ctx: Context, pkg: str, below: str) -> list[str] | None:
    """The `opam pin` command holding pkg at its newest version below `below`
    (None if it's pinned already)."""
    rc, pins = _rc(["opam", "pin", "list", "--short"])
    if rc == 0 and pkg in pins.split():
        return None
    rc, out = _rc(["opam", "show", pkg, "--field=all-versions"])
    limit = version_tuple(below)
    # (plain releases only: no 3.24.0~alpha1)
    versions = [v for v in re.split(r"[\s,]+", out.strip().strip('"'))
                if re.fullmatch(r"\d+(?:\.\d+)+", v) and older(version_tuple(v), limit)]
    if rc != 0 or not versions:
        raise SetupError(f"no {pkg} release below {below} in opam")
    best = max(versions, key=version_tuple)
    print(f"  holding {pkg} at {best} (below {below}; `opam pin remove {pkg}` lifts it)")
    return ["opam", "pin", "add", "--yes", "--no-action", pkg, best]


def install_via(ctx: Context, prog: dict, spec: dict) -> None:
    (tool, packages), = spec["via"].items()
    packages = packages.split()
    if not shutil.which(tool):
        raise SetupError(f"{tool} isn't installed ({VIA_HOST.get(tool, tool)} is needed first)")
    if tool == "npm":
        prefix = [] if WINDOWS else ["--prefix", str(ctx.home / ".local")]
        cmds = [["npm", "install", "-g", *prefix, *packages]]
    elif tool == "uv":
        cmds = [["uv", "tool", "install", "--upgrade", p] for p in packages]
    elif tool == "dotnet":
        cmds = [["dotnet", "tool", "update", "--global", p] for p in packages]
    elif tool == "go":
        cmds = [["go", "install", p] for p in packages]
    elif tool == "rustup":
        cmds = [["rustup", "component", "add", *packages]]
    elif tool == "ghcup":
        cmds = [["ghcup", "install", p, "recommended", "--set"] for p in packages]
    elif tool == "opam":
        stray = Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "cygwin1.dll"
        if WINDOWS and stray.exists():
            raise SetupError(f"{stray} breaks opam's Cygwin: rename or remove it, then retry")
        cmds = []
        rc, switches = _rc(["opam", "switch", "list", "--short"])
        if rc != 0:  # not initialised yet
            # --no-setup: .bashrc (tracked in dotfiles) already runs `opam env`
            cmds.append(["opam", "init", "--yes", "--no-setup", "--bare"])
        if "default" not in switches.split():  # (also after an init whose switch failed)
            cmds.append(["opam", "switch", "create", "default", "ocaml>=4.05.0", "--yes"])
        for cmd in cmds:
            ctx.system(cmd, f"installing with {tool}")
        cmds = []
        # opam_below = { pkg = "version" }: pinned to its newest release below
        # that, for packages that broke something (stdune 3.25 and ocaml-lsp-server)
        for pkg, below in spec.get("opam_below", {}).items():
            pin = opam_pin_below(ctx, pkg, below)
            if pin:
                cmds.append(pin)
        cmds.append(["opam", "install", "--yes", *packages])
    elif tool == "cs":
        cmds = [["cs", "install", *packages]]
    elif tool == "luarocks":
        cmds = [["luarocks", "install", "--local", p] for p in packages]
        # Windows' luarocks.exe, with no config, takes itself for the Lua
        # interpreter: its `-e` checks then fail and installed scripts get no
        # .bat launcher. lua_dir in the user config points it at the real Lua.
        lua = shutil.which("lua")
        if WINDOWS and lua and run_quiet(["luarocks", "config", "lua_interpreter"]).strip() != "lua.exe":
            cmds.insert(0, ["luarocks", "config", "--scope", "user", "lua_dir",
                            str(Path(lua).parent.parent)])
    else:
        raise SetupError(f"unknown install tool {tool!r}")
    for cmd in cmds:
        ctx.system(cmd, f"installing with {tool}")
    expose_dir(ctx, via_bin(tool))
    path = shutil.which(prog["command"])
    if path:
        print(f"  installed {prog['name']} {version_text(installed_version(prog, path))}")
    elif not ctx.test_mode:
        print(f"  {prog['command']} isn't on PATH yet: run {RELOAD_PATH}")


# ─── Removing ───────────────────────────────────────────────────────────────

def _delete(ctx: Context, path: Path) -> None:
    if ctx.test_mode:
        print(f"  (test mode) would delete {path}")
        return
    if path.is_dir() and not path.is_symlink():
        # Renamed first, so a program in use fails here and nothing is half-deleted
        trash = path.with_name(f".{path.name}.removing")
        rmtree(trash)
        try:
            path.rename(trash)
        except OSError as e:
            raise SetupError(f"can't remove {path} (is it running?): {e}")
        rmtree(trash)
    else:
        path.unlink()
    print(f"  deleted {path}")


def remove_user_path(ctx: Context, under: Path, missing_only: bool = False) -> None:
    """Drops user PATH entries inside a folder; with missing_only, just the
    ones whose folder is gone (Windows)."""
    if not WINDOWS or ctx.test_mode:
        return
    import winreg
    root = str(under).rstrip("\\").lower()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0,
                        winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")
            value = pathlinks.real(value)
        except FileNotFoundError:
            return
        parts = [p for p in value.split(";") if p]
        def inside(p: str) -> bool:
            p = os.path.expandvars(p).rstrip("\\")
            low = p.lower()
            return ((low == root or low.startswith(root + "\\"))
                    and not (missing_only and Path(p).is_dir()))
        keep = [p for p in parts if not inside(p)]
        if len(keep) == len(parts):
            return
        winreg.SetValueEx(key, "Path", 0, kind, pathlinks.short(";".join(keep)))
    broadcast_environment_change()
    for p in parts:
        if p not in keep:
            print(f"  removed from your PATH: {p}")


def _package_name(tool: str, spec_name: str) -> str:
    """The name to uninstall by: no version or extras (ruff==0.5, pkg@1.2, x[cli])."""
    if tool == "npm" and spec_name.rfind("@") > 0:
        return spec_name[:spec_name.rfind("@")]
    return re.split(r"[\[=<>~!@ ]", spec_name)[0]


def uninstall_via(ctx: Context, prog: dict, spec: dict, path: Path, version) -> None:
    (tool, packages), = spec["via"].items()
    names = [_package_name(tool, p) for p in packages.split()]
    if tool == "go":  # no uninstall: `go install` only wrote the binary
        _delete(ctx, path)
        return
    # (removed in the same run with ghcup or opam's root, which held it)
    gone = {"ghcup": lambda: not ghcup_bin().exists(),
            "opam": lambda: not path.exists()}
    if tool in gone and gone[tool]():
        print(f"  already removed with {tool}")
        return
    if not shutil.which(tool):
        raise SetupError(f"{tool} isn't on PATH; it's needed to remove {prog['name']}")
    if tool == "npm":
        prefix = [] if WINDOWS else ["--prefix", str(ctx.home / ".local")]
        cmds = [["npm", "uninstall", "-g", *prefix, *names]]
    elif tool == "uv":
        cmds = [["uv", "tool", "uninstall", *names]]
    elif tool == "dotnet":
        cmds = [["dotnet", "tool", "uninstall", "--global", n] for n in names]
    elif tool == "rustup":
        cmds = [["rustup", "component", "remove", *names]]
    elif tool == "ghcup":
        cmds = [["ghcup", "rm", n, version_text(version)] for n in names]
    elif tool == "opam":
        cmds = [["opam", "remove", "--yes", *names]]
    elif tool == "cs":
        cmds = [["cs", "uninstall", *names]]
    elif tool == "luarocks":
        cmds = [["luarocks", "remove", "--local", n] for n in names]
    else:
        raise SetupError(f"unknown install tool {tool!r}")
    for cmd in cmds:
        ctx.system(cmd, f"removing with {tool}")


def uninstall_program(ctx: Context, prog: dict, spec: dict, path: str, version=None) -> None:
    """Removes the copy of a program that runs now, through what installed it."""
    p = Path(path)
    if spec.get("release", {}).get("source") == "ghcup":
        uninstall_ghcup(ctx)
        return
    if prog["id"] == "opam":
        # opam's root holds the compilers and every package it built
        root = run_quiet(["opam", "var", "root"]).strip().splitlines()
        root = Path(root[-1]) if root and os.path.isabs(root[-1]) else (
            Path(os.environ.get("LOCALAPPDATA", "")) / "opam" if WINDOWS else Path.home() / ".opam")
        if root.exists():
            _delete(ctx, root)
    o = detect_origin(ctx, spec, path)
    name = prog["name"]
    last = prog["id"] == "pwsh"  # (may be running this)
    if o.kind == "dotfiles":
        dest = ctx.root / prog["id"]
        if not WINDOWS and ctx.linkdir.exists():
            for link in ctx.linkdir.iterdir():
                try:
                    if link.is_symlink() and dest in Path(os.path.realpath(link)).parents:
                        _delete(ctx, link)
                except OSError:
                    pass
        remove_user_path(ctx, dest)
        _delete(ctx, dest)
    elif o.kind == "winget":
        queue_package_removal(ctx, spec, name, o.ident, last, older=False, path=p)
        ctx.removed_dirs.add(str(p.parent).rstrip("\\").lower())
    elif o.kind == "choco":
        ctx.queue_admin(f"Remove {name} (Chocolatey {o.ident})",
                        f"choco uninstall {o.ident} -y --no-progress", last)
        ctx.removed_dirs.add(str(p.parent).rstrip("\\").lower())
    elif o.kind == "pacman":
        # (an AUR package shows as pacman's too; pacman removes both)
        yes = ["--noconfirm"] if ctx.assume_yes else []
        ctx.system(["sudo", "pacman", "-Rs", *yes, o.ident], f"removing {name}", interactive=not yes)
    elif o.kind == "apt":
        yes = ["-y"] if ctx.assume_yes else []
        ctx.system(["sudo", "apt-get", "remove", *yes, o.ident], f"removing {name}", interactive=not yes)
    elif o.kind == "nvm":
        if not version:
            raise SetupError("its version is unknown; remove it with `nvm uninstall <version>`")
        # (the version in use: switch to the newest other one first, if any)
        others = [v for v in re.findall(r"(\d+\.\d+\.\d+)", run_quiet(["nvm", "list"]))
                  if version_tuple(v) != tuple(version)]
        if others:
            ctx.system(["nvm", "use", max(others, key=version_tuple)], "switching Node")
        ctx.system(["nvm", "uninstall", version_text(version)], f"removing Node {version_text(version)}")
        # (nvm-windows exits 0 even when it couldn't: a running node.exe stays)
        home = os.environ.get("NVM_HOME") or str(Path(os.environ.get("LOCALAPPDATA", "")) / "nvm")
        left = Path(home) / f"v{version_text(version)}"
        if not ctx.test_mode and left.exists():
            raise SetupError(f"Node {version_text(version)} is still running: close what runs it, "
                             f"then delete {left}")
    elif "via" in spec:
        uninstall_via(ctx, prog, spec, p, version)
    elif o.kind == "file":
        for f in [p] + [p.with_name(c + EXE) for c in prog.get("companions", [])]:
            if f.exists():
                _delete(ctx, f)
    elif o.ident.startswith("Git's folder"):
        raise SetupError("it's part of Git for Windows")
    else:
        raise SetupError(f"can't tell what installed it ({o.ident or path}); remove it yourself")


def uninstall_ghcup(ctx: Context) -> None:
    """ghcup nuke, plus what its installer set up around it (the steps of
    the "Uninstall Haskell.ps1" it puts on the Windows desktop, which waits
    for a key)."""
    if shutil.which("ghcup") or (ghcup_bin() / ("ghcup" + EXE)).exists():
        ctx.system([shutil.which("ghcup") or str(ghcup_bin() / ("ghcup" + EXE)), "nuke"], "removing ghcup, GHC and cabal")
    if not WINDOWS:
        return
    import winreg
    cabal = None
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0,
                        winreg.KEY_READ | winreg.KEY_WRITE) as key:
        for var in ("GHCUP_INSTALL_BASE_PREFIX", "GHCUP_MSYS2", "CABAL_DIR"):
            try:
                value = winreg.QueryValueEx(key, var)[0]
            except FileNotFoundError:
                continue
            cabal = value if var == "CABAL_DIR" else cabal
            if ctx.test_mode:
                print(f"  (test mode) would unset {var}")
            else:
                winreg.DeleteValue(key, var)
            os.environ.pop(var, None)
    remove_user_path(ctx, ghcup_bin())
    desktop = Path.home() / "Desktop"
    leftovers = [ghcup_bin().parent, Path(cabal) if cabal else None] + [
        desktop / f for f in ("Uninstall Haskell.ps1", "Mingw haskell shell.lnk",
                              "Install GHC dev dependencies.lnk", "Mingw package management docs.url")]
    for f in leftovers:
        if f and f.exists():
            _delete(ctx, f)
    broadcast_environment_change()


def linux_package_manager() -> str | None:
    for m in ("pacman", "apt"):
        if shutil.which(m if m == "pacman" else "apt-get"):
            return m
    return None


def finish(ctx: Context, prog: dict, spec: dict, dest: Path, bin_glob: str | None) -> None:
    command = prog["command"]
    bin_dir = find_bin(dest, command, bin_glob)
    if prog.get("post") == "coreutils-links":
        coreutils_links(bin_dir)
    # (old copies first: a plain file in ~/.local/bin would block our link there)
    remove_old_copies(ctx, prog, spec)
    expose(ctx, bin_dir, dest, command)
    # (which: a .cmd or .bat launcher counts too, like Gradle's)
    exe = shutil.which(command, path=str(bin_dir))
    v = installed_version(prog, exe) if exe else None
    print(f"  installed {prog['name']} {version_text(v)} in {dest}")
    after_move(ctx, prog, dest)


def coreutils_links(bin_dir: Path) -> None:
    """uutils ships one coreutils.exe; this adds ls.exe, cat.exe, ... as hard links."""
    exe = bin_dir / f"coreutils{EXE}"
    names = run_quiet([str(exe), "--list"]).split()
    made = 0
    for n in names:
        if not re.fullmatch(r"[a-z0-9_]+", n) or n == "coreutils":
            continue
        link = bin_dir / (n + EXE)
        if not link.exists():
            os.link(exe, link)
            made += 1
    print(f"  added {made} commands (ls, cat, cp, ...) for coreutils")


# ─── Admin batch (Windows) ──────────────────────────────────────────────────

def run_admin_batch(ctx: Context) -> bool:
    """Runs every queued admin step in one elevated PowerShell (one UAC prompt)."""
    if not ctx.admin_lines:
        return True
    lines = ["$ErrorActionPreference = 'Continue'"]
    steps = sorted(ctx.admin_lines, key=lambda s: s[2])  # (stable: `last` ones go last)
    if any("choco install" in ps for _, ps, _ in steps) and not shutil.which("choco"):
        lines += [
            "Write-Host '> Install Chocolatey'",
            "Set-ExecutionPolicy Bypass -Scope Process -Force",
            "[Net.ServicePointManager]::SecurityProtocol = 3072",
            "iex ((New-Object Net.WebClient).DownloadString('https://community.chocolatey.org/install.ps1'))",
            "$env:Path += ';' + \"$env:ProgramData\\chocolatey\\bin\"",
        ]
    ctx.cache.mkdir(parents=True, exist_ok=True)
    script, log = ctx.cache / "admin-steps.ps1", ctx.cache / "admin-steps.log"
    failed_file = ctx.cache / "admin-steps.failed"
    for description, ps, _ in steps:
        quoted = description.replace("'", "''")
        # Each step's exit code (or exception) is checked; failures are listed
        # in a file this process reads afterwards
        lines += [f"Write-Host '> {quoted}'", "$global:LASTEXITCODE = 0",
                  "try {", ps, "} catch { Write-Host \"  $_\"; $global:LASTEXITCODE = 1 }",
                  f"if ($LASTEXITCODE) {{ Write-Host \"  failed: exit code $LASTEXITCODE\"; "
                  f"Add-Content -LiteralPath '{failed_file}' -Value '{quoted}' }}"]
    print("\nAdmin steps (one administrator prompt):")
    for description, _, _ in steps:
        print(f"  - {description}")
    if ctx.test_mode:
        print("  (test mode) not run. Script:\n    " + "\n    ".join(lines))
        return True
    log.unlink(missing_ok=True)
    failed_file.unlink(missing_ok=True)
    script.write_text("\n".join([f"Start-Transcript -Path '{log}' | Out-Null", *lines,
                                 "Stop-Transcript | Out-Null"]), encoding="utf-8")
    args = f"-NoProfile -ExecutionPolicy Bypass -File \"{script}\""
    result = subprocess.run(["powershell", "-NoProfile", "-Command",
                             f"Start-Process powershell -Verb RunAs -Wait -ArgumentList '{args}'"])
    if log.exists():
        text = log.read_text(encoding="utf-8", errors="replace")
        body = text.split("**********************", 2)[-1] if "****" in text else text
        print("\n".join("  " + l for l in body.strip().splitlines()[:200]))
    if result.returncode != 0:
        print("  admin prompt declined or failed: skipped")
        return False
    refresh_path_from_registry()
    if failed_file.exists():
        ctx.admin_failed = [l for l in failed_file.read_text(encoding="utf-8-sig").splitlines() if l]
        return False
    return True
