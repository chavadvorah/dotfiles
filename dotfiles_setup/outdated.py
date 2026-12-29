"""What the checklist's package tools would change. Each check asks its
tool or registry without changing anything and returns the outdated entries
("name 1.0 → 1.1"), or raises CheckFailed when it can't tell (offline, ...)."""

import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from . import installers as inst
from .installers import WINDOWS, version_tuple


class CheckFailed(Exception):
    pass


def _run(cmd: list[str], ok=(0,), cwd: str | None = None, timeout: int = 60) -> str:
    """stdout of cmd (stderr has progress and warnings); CheckFailed if it
    can't run or exits with a code not in ok."""
    try:
        r = subprocess.run(inst.resolve(cmd), capture_output=True, text=True, errors="replace",
                           timeout=timeout, stdin=subprocess.DEVNULL, cwd=cwd)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise CheckFailed(f"{cmd[0]}: {e}")
    finally:
        inst.keep_title()
    if r.returncode not in ok:
        last = (r.stderr.strip() or r.stdout.strip()).splitlines()
        raise CheckFailed(f"{' '.join(cmd[:3])} exited with {r.returncode}"
                          + (f": {last[-1][:80]}" if last else ""))
    return r.stdout


def _http(url: str) -> str:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": inst.USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read().decode("utf-8", errors="replace")
    except OSError as e:
        raise CheckFailed(f"{url.split('/')[2]}: {e}")


def _newer(name: str, current: str, latest: str) -> list[str]:
    """[ "name current → latest" ] when latest is newer, else []."""
    if inst.older(version_tuple(current), version_tuple(latest)):
        return [f"{name} {current} → {latest}"]
    return []


def _stable(versions: list[str]) -> str | None:
    """Newest release version (digits and dots only: no RCs, milestones, ...)."""
    good = [v for v in versions if re.fullmatch(r"v?\d+(\.\d+)*", v)]
    return max(good, key=lambda v: version_tuple(v) or ()) if good else None


# ─── Package tools ──────────────────────────────────────────────────────────

def npm(prefix: list[str]) -> list[str]:
    # (exit code 1 means some are outdated)
    text = _run(["npm", "outdated", "-g", "--json", *prefix], ok=(0, 1)).strip()
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        raise CheckFailed("npm outdated: unreadable output")
    # "wanted": what `npm update -g` moves to (latest can be out of its reach)
    return [f"{n} {d.get('current', '?')} → {d['wanted']}" for n, d in sorted(data.items())
            if d.get("wanted") and d.get("wanted") != d.get("current")]


def uv() -> list[str]:
    out = []
    for line in _run(["uv", "tool", "list", "--outdated"]).splitlines():
        m = re.match(r"(\S+) v?(\S+) \[latest: v?([^\]]+)\]", line)
        if m:
            out.append(f"{m[1]} {m[2]} → {m[3]}")
    return out


def dotnet() -> list[str]:
    out = []
    for line in _run(["dotnet", "tool", "list", "--global"]).splitlines()[2:]:
        parts = line.split()
        if len(parts) < 2:
            continue
        tool, current = parts[0], parts[1]
        index = json.loads(_http(f"https://api.nuget.org/v3-flatcontainer/{tool.lower()}/index.json"))
        latest = _stable(index.get("versions", []))
        if latest:
            out += _newer(tool, current, latest)
    return out


def go(commands: list[str]) -> list[str]:
    """Programs `go install` put on PATH: the module each was built from
    (`go version -m`) against that module's latest version."""
    out = []
    with tempfile.TemporaryDirectory() as outside:  # (go list -m works outside a module)
        for command in commands:
            path = shutil.which(command)
            if not path:
                continue
            m = re.search(r"^\s*mod\s+(\S+)\s+(\S+)", _run(["go", "version", "-m", path]), re.M)
            if not m or m[2] == "(devel)":
                continue
            latest = _run(["go", "list", "-m", f"{m[1]}@latest"], cwd=outside).split()
            if len(latest) >= 2:
                out += _newer(command, m[2].lstrip("v"), latest[1].lstrip("v"))
    return out


def rustup() -> list[str]:
    out = []
    # (exit code 100 means updates are available)
    for line in _run(["rustup", "check"], ok=(0, 100)).splitlines():
        if "update available" in line.lower():
            versions = re.findall(r"\d+\.\d+\.\d+", line)
            name = line.split(" - ")[0].strip()
            out.append(f"{name} {versions[0]} → {versions[-1]}" if len(versions) >= 2 else name)
    return out


def ghcup(tools: list[str]) -> list[str]:
    """The set ghc, cabal, hls against ghcup's recommended ones (what update
    installs), and ghcup itself against its latest."""
    def rows(args: list[str]) -> list[tuple[str, str, list[str]]]:
        found = []
        for line in _run(["ghcup", "list", "-r", *args]).splitlines():
            parts = line.split()
            if len(parts) >= 2:
                found.append((parts[0], parts[1], parts[2].split(",") if len(parts) > 2 else []))
        return found
    current = {tool: ver for tool, ver, _ in rows(["-c", "set"])}
    out = []
    for tool, ver, tags in rows([]):
        wanted = "latest" if tool == "ghcup" else "recommended"
        if wanted in tags and (tool == "ghcup" or tool in tools) and tool in current:
            out += _newer(tool, current[tool], ver)
    return out


def coursier(bin_dir: Path | None) -> list[str]:
    """Each Coursier launcher records its app's version rule (info.json:
    latest.stable, ...) and the artifacts it resolved (lock-file); the main
    artifact's Maven versions say whether `cs update` would move it."""
    out = []
    if not bin_dir or not bin_dir.is_dir():
        return out
    for launcher in sorted(bin_dir.iterdir()):
        try:
            with zipfile.ZipFile(launcher) as z:
                info = json.loads(z.read("META-INF/coursier/info.json"))
                lock = z.read("META-INF/coursier/lock-file").decode("utf-8", errors="replace")
        except (zipfile.BadZipFile, KeyError, OSError, ValueError):
            continue  # not a Coursier launcher
        for dep in info.get("dependencies", []):
            org, _, rest = dep.partition(":")
            module, rule = rest.lstrip(":").partition(":")[::2]
            if not rule.startswith("latest"):
                continue  # pinned to a version
            org_path = org.replace(".", "/")
            m = re.search(rf"/{re.escape(org_path)}/({re.escape(module)}(?:_[^/]+)?)/([^/]+)/", lock)
            if not m:
                continue
            artifact, current = m[1], m[2]
            meta = _http(f"https://repo1.maven.org/maven2/{org_path}/{artifact}/maven-metadata.xml")
            versions = re.findall(r"<version>([^<]+)</version>", meta)
            latest = (_stable(versions) if rule in ("latest.stable", "latest.release")
                      else max(versions, key=lambda v: version_tuple(v) or (), default=None))
            if latest:
                out += _newer(launcher.stem, current, latest)
    return out


def luarocks(packages: list[str]) -> list[str]:
    out = []
    for line in _run(["luarocks", "list", "--outdated", "--local", "--porcelain"]).splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[0] in packages:
            out.append(f"{parts[0]} {parts[1]} → {parts[2]}")
    return out


# ─── Neovim plugins ─────────────────────────────────────────────────────────

def _nvim_dirs() -> tuple[Path, Path]:
    """(config folder, lazy.nvim's plugin folder)."""
    home = Path.home()
    if WINDOWS:
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        return local / "nvim", local / "nvim-data" / "lazy"
    config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share")
    return config / "nvim", data / "nvim" / "lazy"


def nvim_plugins() -> list[str]:
    """Each plugin's checked-out commit against its branch on its remote
    (what :Lazy update moves to). The checkout, not lazy-lock.json: `dotfiles
    install` can put an older lock file in place of the live one."""
    config, plugins = _nvim_dirs()
    try:
        lock = json.loads((config / "lazy-lock.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise CheckFailed(f"lazy-lock.json: {e}")

    def heads(name: str, entry: dict) -> tuple[str, str | None]:
        """(checked-out commit, the branch's newest on the remote)."""
        repo = plugins / name
        have = _run(["git", "-C", str(repo), "rev-parse", "HEAD"]).strip()
        url = _run(["git", "-C", str(repo), "remote", "get-url", "origin"]).strip()
        line = _run(["git", "ls-remote", url, f"refs/heads/{entry['branch']}"], timeout=30).split()
        return have, (line[0] if line else None)

    out, failed = [], []
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        futures = {name: pool.submit(heads, name, e) for name, e in lock.items() if "branch" in e}
        for name, f in sorted(futures.items()):
            try:
                have, newest = f.result()
            except CheckFailed:
                failed.append(name)
                continue
            if newest and newest != have:
                out.append(f"{name} {have[:7]} → {newest[:7]}")
    if failed and len(failed) == len(futures):
        raise CheckFailed("git ls-remote failed for every plugin")
    return out


# ─── opam ───────────────────────────────────────────────────────────────────

def opam() -> list[str]:
    """What `opam upgrade` would change, after refreshing opam's package lists.
    (Newer versions that conflict with installed packages don't count: opam
    leaves those alone.)"""
    _run(["opam", "update"], timeout=180)
    return parse_opam(_run(["opam", "upgrade", "--show-actions"]))


def parse_opam(text: str) -> list[str]:
    if "Nothing to do" in text:
        return []
    found = re.findall(r"\b(?:upgrade|downgrade)\s+(\S+)\s+(\S+)(?: \(pinned\))? to (\S+)", text)
    if not found and "=====" not in text and "following actions" not in text:
        raise CheckFailed("opam upgrade: unreadable output")
    return [f"{name} {a} → {b}" for name, a, b in found] or ["other package changes"]


# ─── Claude Code plugins ────────────────────────────────────────────────────

# Anthropic's own marketplaces update themselves; others don't unless told to
AUTO_UPDATING = {"claude-plugins-official"}


def claude_plugins(home: Path) -> list[tuple[str, str]]:
    """(plugin, "name 1.0 → 1.1") for enabled plugins from GitHub
    marketplaces that don't update themselves, by the version their
    marketplace now lists."""
    claude = home / ".claude"
    try:
        enabled = json.loads((claude / "settings.json").read_text(encoding="utf-8")).get("enabledPlugins", {})
        markets = json.loads((claude / "plugins" / "known_marketplaces.json").read_text(encoding="utf-8"))
        installed = json.loads((claude / "plugins" / "installed_plugins.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise CheckFailed(f"Claude plugin files: {e}")
    out, listings = [], {}
    for plugin, on in sorted(enabled.items()):
        name, _, market = plugin.partition("@")
        info = markets.get(market, {})
        source = info.get("source", {})
        if not on or market in AUTO_UPDATING or info.get("autoUpdate") or source.get("source") != "github":
            continue
        repo = source["repo"]
        if repo not in listings:
            listings[repo] = json.loads(_http(
                f"https://raw.githubusercontent.com/{repo}/HEAD/.claude-plugin/marketplace.json"))
        entry = next((p for p in listings[repo].get("plugins", []) if p.get("name") == name), None)
        current = (installed.get("plugins", {}).get(plugin) or [{}])[0].get("version")
        if entry and entry.get("version") and current:
            out += [(plugin, line) for line in _newer(name, current, entry["version"])]
    return out


def run_all(checks: dict) -> dict:
    """{key: check} → {key: (outdated list, None) or (None, why it failed)},
    the checks running side by side."""
    def one(check):
        try:
            return check(), None
        except CheckFailed as e:
            return None, str(e)
        except Exception as e:  # (a tool's output changed shape: say so, don't crash)
            return None, f"{type(e).__name__}: {e}"
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        futures = {k: pool.submit(one, c) for k, c in checks.items()}
        return {k: f.result() for k, f in futures.items()}
