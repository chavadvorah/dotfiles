"""Getting programs onto the machine: release downloads, builds from git,
package managers, PATH, and the single elevated (admin) batch on Windows.

Test mode: when DOTFILES_HOME is set, installs go inside that folder, and
system-wide changes (package managers, registry, admin steps) are only
printed, never run.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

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
    parts = os.environ.get("PATH", "").split(os.pathsep)
    for d in (str(ctx.linkdir), str(Path.home() / ".local" / "bin")):
        if d not in parts:
            parts.append(d)
    os.environ["PATH"] = os.pathsep.join(parts)


class SetupError(Exception):
    pass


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
        self.admin_lines: list[tuple[str, str]] = []  # (description, PowerShell)
        self.token = os.environ.get("GITHUB_TOKEN") or _gh_token()

    def queue_admin(self, description: str, powershell: str) -> None:
        self.admin_lines.append((description, powershell))

    def system(self, cmd: list[str], description: str, **kwargs) -> None:
        """Runs a command that changes the system (skipped in test mode)."""
        if self.test_mode:
            print(f"  (test mode) would run: {' '.join(cmd)}")
            return
        print(f"  {description}: {' '.join(cmd)}")
        result = subprocess.run(cmd, **kwargs)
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
    m = re.search(r"\d+(?:\.\d+)+", text) or re.search(r"\d+", text)
    return tuple(int(x) for x in m.group(0).split(".")) if m else None


def version_text(v: tuple | None) -> str:
    return ".".join(str(x) for x in v) if v else "?"


def run_quiet(cmd: list[str], timeout: int = 20) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                             stdin=subprocess.DEVNULL, errors="replace")
        return (out.stdout or "") + (out.stderr or "")
    except Exception:
        return ""


def installed_version(path: str, args: list[str]) -> tuple | None:
    return version_tuple(run_quiet([path, *args]))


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
    if source in ("rustup", "claude", "ghcup"):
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
    shutil.rmtree(old, ignore_errors=True)
    if final.exists():
        try:
            final.rename(old)
        except OSError as e:
            raise SetupError(f"can't replace {final} (is the program running?): {e}")
    staging.rename(final)
    shutil.rmtree(old, ignore_errors=True)
    return final


def staging_dir(ctx: Context, prog_id: str) -> Path:
    path = ctx.root / f".{prog_id}.new"
    shutil.rmtree(path, ignore_errors=True)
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
        add_user_path(ctx, str(bin_dir))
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
            print(f"  note: {link} exists and isn't a link; left alone")


def add_user_path(ctx: Context, folder: str) -> None:
    if ctx.test_mode:
        with open(ctx.home / "dotfiles-path.txt", "a", encoding="utf-8") as f:
            f.write(folder + "\n")
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0,
                        winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            value, kind = "", winreg.REG_EXPAND_SZ
        parts = [p for p in value.split(";") if p]
        if any(p.rstrip("\\").lower() == folder.rstrip("\\").lower() for p in parts):
            return
        parts.append(folder)
        winreg.SetValueEx(key, "Path", 0, kind, ";".join(parts))
    broadcast_environment_change()
    print(f"  added to your PATH: {folder}")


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
                parts.append(os.path.expandvars(winreg.QueryValueEx(key, "Path")[0]))
        except FileNotFoundError:
            pass
    current = os.environ.get("PATH", "")
    known = {p.lower() for p in current.split(";")}
    extra = [p for p in ";".join(parts).split(";") if p and p.lower() not in known]
    os.environ["PATH"] = current + (";" + ";".join(extra) if extra else "")


def other_copies(ctx: Context, command: str) -> list[Path]:
    """Copies of command on PATH that aren't ours."""
    found = []
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if not folder:
            continue
        p = Path(folder) / (command + EXE)
        try:
            if p.exists() and ctx.root not in p.resolve().parents and \
                    not (not WINDOWS and p.parent == ctx.linkdir):
                found.append(p)
        except OSError:
            pass
    return found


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
    if source == "claude":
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
            cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                   "-Channel", channel, "-InstallDir", str(staging)]
        else:
            script = download(ctx, "https://dot.net/v1/dotnet-install.sh", "dotnet-install.sh")
            cmd = ["bash", str(script), "--channel", channel, "--install-dir", str(staging)]
        subprocess.run(cmd, check=True)
        dest = place(ctx, pid, staging)
        expose(ctx, dest, dest, command)
        set_user_env(ctx, "DOTNET_ROOT", str(dest))
        return

    tag, name, url = latest["release"]
    path = download(ctx, url, name)
    if name.endswith(".msixbundle"):
        ctx.system(["powershell", "-NoProfile", "-Command", f"Add-AppxPackage -Path '{path}'"],
                   f"installing {prog['name']}")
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
    dest = place(ctx, pid, staging)
    finish(ctx, prog, spec, dest, release.get("bin"))


def install_build(ctx: Context, prog: dict, spec: dict, latest) -> None:
    pid, build = prog["id"], spec["build"]
    tag = build.get("branch") or latest["tag"]
    if not tag:
        raise SetupError("couldn't find the latest release tag to build")
    staging = staging_dir(ctx, pid)
    src = staging if build.get("in_place") else ctx.cache / "src" / pid
    shutil.rmtree(src, ignore_errors=True)
    src.parent.mkdir(parents=True, exist_ok=True)
    clone = ["git", "clone", "-q", "--depth", "1", "--branch", tag]
    if build.get("recursive"):
        clone += ["--recursive", "--shallow-submodules"]
    print(f"  cloning {prog['repo']} at {tag} ...", flush=True)
    subprocess.run([*clone, f"https://github.com/{prog['repo']}.git", str(src)], check=True)
    staging.mkdir(parents=True, exist_ok=True)

    use_vcvars = WINDOWS and "msvc" in build.get("needs", [])
    env = dict(os.environ, HOME=str(ctx.home))  # test mode installs into its own HOME
    for step in build["steps"]:
        cmd = step.format(dest=str(staging).replace("\\", "/"), exe=EXE)
        print(f"  $ {cmd}", flush=True)
        if WINDOWS:
            if use_vcvars:
                cmd = f'call "{vcvars()}" >nul && {cmd}'
            result = subprocess.run(f'cmd /d /s /c "{cmd}"', cwd=src, env=env)
        else:
            result = subprocess.run(["sh", "-c", cmd], cwd=src, env=env)
        if result.returncode != 0:
            raise SetupError(f"build step failed: {step}")
    if build.get("self_install"):
        shutil.rmtree(staging, ignore_errors=True)
        print(f"  installed {prog['name']} ({tag})")
        return
    dest = place(ctx, pid, staging)
    finish(ctx, prog, spec, dest, build.get("bin"))


def install_pkg(ctx: Context, prog: dict, spec: dict) -> None:
    pkg = spec["pkg"]
    if WINDOWS:
        if "winget" in pkg:
            cmd = ["winget", "install", "--id", pkg["winget"], "-e", "--silent",
                   "--accept-package-agreements", "--accept-source-agreements"]
            if "winget_override" in pkg:
                cmd += ["--override", pkg["winget_override"]]
            ctx.system(cmd, f"installing {prog['name']} with winget")
            refresh_path_from_registry()
        elif "choco" in pkg:
            ctx.queue_admin(f"Install {prog['name']} (Chocolatey)", f"choco install {pkg['choco']} -y --no-progress")
        return
    manager = linux_package_manager()
    name = pkg.get(manager) if manager else None
    if not name:
        raise SetupError(f"no package for {prog['name']} with {manager or 'this package manager'}")
    cmd = (["sudo", "pacman", "-S", "--needed", "--noconfirm", name] if manager == "pacman"
           else ["sudo", "apt-get", "install", "-y", name])
    ctx.system(cmd, f"installing {prog['name']}")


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
        cmds = []
        if "default" not in run_quiet(["opam", "switch", "list", "--short"]).split():
            # --no-setup: .bashrc (tracked in dotfiles) already runs `opam env`
            cmds.append(["opam", "init", "--yes", "--no-setup"])
        cmds.append(["opam", "install", "--yes", *packages])
    elif tool == "cs":
        cmds = [["cs", "install", *packages]]
    elif tool == "luarocks":
        cmds = [["luarocks", "install", "--local", p] for p in packages]
    else:
        raise SetupError(f"unknown install tool {tool!r}")
    for cmd in cmds:
        ctx.system(cmd, f"installing with {tool}")
    expose_dir(ctx, via_bin(tool))
    path = shutil.which(prog["command"])
    if path:
        v = installed_version(path, prog.get("version_args", ["--version"]))
        print(f"  installed {prog['name']} {version_text(v)}")
    elif not ctx.test_mode:
        print(f"  note: {prog['command']} isn't on PATH yet; open a new terminal")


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
    expose(ctx, bin_dir, dest, command)
    v = installed_version(str(bin_dir / (command + EXE)), prog.get("version_args", ["--version"]))
    print(f"  installed {prog['name']} {version_text(v)} in {dest}")
    remove_replaced(ctx, prog, spec)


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


def remove_replaced(ctx: Context, prog: dict, spec: dict) -> None:
    replaces = spec.get("replaces") or {}
    for path in other_copies(ctx, prog["command"]):
        if "chocolatey" in str(path).lower() and "choco" in replaces:
            ctx.queue_admin(f"Remove the older {prog['name']} (Chocolatey)",
                            f"choco uninstall {replaces['choco']} -y")
        elif "winget" in replaces:
            ctx.system(["winget", "uninstall", "--id", replaces["winget"], "-e", "--silent"],
                       f"removing the older {prog['name']} at {path.parent}")
        else:
            print(f"  note: another {prog['command']} at {path.parent} may come first on PATH")


# ─── Admin batch (Windows) ──────────────────────────────────────────────────

def run_admin_batch(ctx: Context) -> bool:
    """Runs every queued admin step in one elevated PowerShell (one UAC prompt)."""
    if not ctx.admin_lines:
        return True
    lines = ["$ErrorActionPreference = 'Continue'"]
    if any("choco " in ps for _, ps in ctx.admin_lines) and not shutil.which("choco"):
        lines += [
            "Write-Host '> Install Chocolatey'",
            "Set-ExecutionPolicy Bypass -Scope Process -Force",
            "[Net.ServicePointManager]::SecurityProtocol = 3072",
            "iex ((New-Object Net.WebClient).DownloadString('https://community.chocolatey.org/install.ps1'))",
            "$env:Path += ';' + \"$env:ProgramData\\chocolatey\\bin\"",
        ]
    for description, ps in ctx.admin_lines:
        lines.append(f"Write-Host '> {description.replace(chr(39), chr(39) * 2)}'")
        lines.append(ps)
    print("\nAdmin steps (one administrator prompt):")
    for description, _ in ctx.admin_lines:
        print(f"  - {description}")
    if ctx.test_mode:
        print("  (test mode) not run. Script:\n    " + "\n    ".join(lines))
        return True
    ctx.cache.mkdir(parents=True, exist_ok=True)
    script, log = ctx.cache / "admin-steps.ps1", ctx.cache / "admin-steps.log"
    log.unlink(missing_ok=True)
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
        print("  The administrator prompt was declined or failed; those steps didn't run.")
        return False
    refresh_path_from_registry()
    return True
