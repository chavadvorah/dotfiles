"""The setup checklist: what to offer, how to detect it, and how to run it."""

import concurrent.futures
import json
import os
import platform
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import installers as inst
from .installers import WINDOWS, Context, SetupError, version_text
from .progress import checks
from .tui import checklist

ACCOUNTS = "Accounts and Claude Code"


@dataclass
class Item:
    key: str
    group: str
    label: str
    status: str = ""
    tone: str = "missing"          # ok | update | missing | error
    checked: bool = False
    methods: list = field(default_factory=list)     # labels shown (winget, npm, ...)
    method_keys: list = field(default_factory=list)  # build | release | pkg | via
    method: int = 0
    locked: bool = False           # can't be toggled (done, or needed by a build)
    forced: bool = False           # checked because a build needs it
    note: str = ""
    needs: dict = field(default_factory=dict)  # method -> toolchain ids
    run: Callable | None = None
    default_checked: bool = False
    base_note: str = ""
    installed: bool = False        # present now (a program on PATH, signed in, setting on)
    remove: Callable | None = None  # removes it (None: can't be removed here)
    removing: bool = False         # marked for removal (red ✗)
    base_locked: bool = False
    verify: Callable | None = None  # after the run: None if fine, else what's wrong
    verify_removed: Callable | None = None  # same, after a removal

    @property
    def upgradable(self) -> bool:
        """Installed, but outdated or broken: checking it reinstalls (↑)."""
        return self.installed and self.tone != "ok"

    def mark(self) -> str:
        """+ install · ↑ upgrade · ✓ installed, kept · ✗ remove · blank: nothing."""
        if self.removing:
            return "✗"
        if self.checked:
            return "↑" if self.upgradable or self.tone == "update" else "+"
        return "✓" if self.installed else " "

    def cycle(self) -> None:
        """Space: the next state this item can be in."""
        if self.locked:
            return
        if not self.installed:
            self.checked = not self.checked
            return
        keep, up, rm = (False, False), (True, False), (False, True)
        # From where it started, the first press is never a removal
        first = [up, keep] if self.default_checked else [keep, up]
        states = [s for s in first if s != up or self.upgradable] + ([rm] if self.remove else [])
        now = (self.checked, self.removing)
        self.checked, self.removing = states[(states.index(now) + 1) % len(states)] if now in states else states[0]

    def pick_method(self) -> None:
        """←/→ changed the install method: that means install or upgrade it."""
        if not self.locked and (not self.installed or self.upgradable):
            self.checked, self.removing = True, False

    def finalize(self) -> "Item":
        self.installed = self.installed or self.tone == "ok"
        if self.tone == "ok":
            self.checked = False
        if self.installed and self.tone == "ok" and self.remove:
            self.locked = False  # (can be marked for removal)
        self.default_checked, self.base_note, self.base_locked = self.checked, self.note, self.locked
        return self


# ─── Programs ───────────────────────────────────────────────────────────────

def detect_program(ctx: Context, prog: dict, spec: dict) -> dict:
    info = {"path": None, "version": None, "latest": None, "release": None, "tag": None,
            "error": None, "in_place": None}
    detect = prog.get("detect", "")
    if detect == "vswhere":
        v = inst.vswhere("catalog_productDisplayVersion")
        info["path"], info["version"] = ("Visual Studio Installer" if v else None), inst.version_tuple(v)
    elif detect.startswith("appx:"):
        v = inst.appx_version(detect[5:])
        info["path"], info["version"] = ("Microsoft Store app" if v else None), v
    elif detect.startswith("file:"):
        # Installed as a file to source, not a command (ble.sh, bash-completion)
        f = Path(os.path.expanduser(detect[5:].replace("~", str(ctx.home), 1)))
        if f.exists():
            info["path"] = str(f)
    else:
        path = shutil.which(prog["command"])
        if path:
            info["path"] = path
            if prog.get("version_from") == "install":
                # (no version flag: running it starts a server that never exits)
                info["version"] = inst.recorded_version(path)
                info["unrecorded"] = info["version"] is None
            else:
                out = inst.run_quiet([path, *prog.get("version_args", ["--version"])])
                if "error while loading shared libraries" in out:
                    # (yay after a pacman upgrade: built against the old libalpm)
                    info["broken"] = out.strip().splitlines()[-1][:80]
                else:
                    info["version"] = inst.program_version(prog, out)
    try:
        release = spec.get("release") or {}
        if release.get("source"):
            info["release"] = inst.special_release(release["source"], ctx.os)
            info["latest"] = inst.version_tuple(info["release"][0])
        elif prog.get("repo") and ("release" in spec or "build" in spec):
            releases = inst.github_releases(prog["repo"], ctx.token, prog.get("tag"))
            info["tag"] = releases[0]["tag_name"] if releases else None
            if release:
                info["release"] = inst.github_asset(releases, release["asset"])
            newest = info["release"][0] if info["release"] else info["tag"]
            info["latest"] = inst.version_tuple(newest)
    except Exception as e:  # offline, rate-limited, ...
        info["error"] = str(e)
    if WINDOWS and info["path"] and not info.get("broken") and not {"release", "build"} & set(spec):
        # Nothing upstream to compare with: ask the package manager that installed it
        origin = inst.detect_origin(ctx, spec, info["path"])
        if origin.kind in ("winget", "choco"):
            table = inst.winget_upgrades(ctx) if origin.kind == "winget" else inst.choco_upgrades(ctx)
            found = table.get(origin.ident.lower())
            if found:
                info["in_place"] = (origin.kind, origin.ident, *map(inst.version_tuple, found))
    return info


def check_result(prog: dict, info: dict) -> tuple[str, str]:
    """The progress line for one program check, and its tone."""
    name, v, latest = prog["name"], info["version"], info["latest"]
    if info.get("broken"):
        return f"{name} won't start", "error"
    if not info["path"]:
        return f"{name} not found", "missing"
    if info["in_place"]:
        v, latest = info["in_place"][2:]
        return f"{name} {version_text(v)} found, {version_text(latest)} available", "update"
    if inst.older(v, latest):
        return f"{name} {version_text(v)} found, {version_text(latest)} available", "update"
    unknown = " (latest unknown)" if info["error"] else ""
    return (f"{name} {version_text(v)} found{unknown}" if v else f"{name} found"), "ok"


def item_result(value) -> tuple[str, str]:
    """The progress line for a non-program check (an Item, or a list of them)."""
    if isinstance(value, list):
        on = sum(i.tone == "ok" for i in value)
        group = value[0].group if value else "Settings"
        return f"{group}: {on} of {len(value)} on", "ok" if on == len(value) else "missing"
    return f"{value.label}: {value.status}", value.tone


def packages_result(items: list) -> tuple[str, str]:
    newer = [i.label for i in items if i.tone == "update"]
    return ("Packages and plugins: " + (", ".join(newer) + " outdated" if newer else "nothing newer found"),
            "update" if newer else "ok")


def where_from(ctx: Context, path: str | None) -> str:
    if not path or not os.path.isabs(path):
        return f"  ({path})" if path else ""
    # Our ~/.local/bin entries are links into ctx.root; other things there aren't ours
    p = str(Path(path).resolve()).lower()
    if str(ctx.root).lower() in p:
        return "  (dotfiles)"
    if "chocolatey" in p:
        return "  (Chocolatey)"
    return f"  ({Path(path).parent})"


def method_needs(spec: dict) -> dict:
    """Program ids each install method needs first: build toolchains, the
    tool a `via` install runs (npm, uv, ...), yay for AUR packages."""
    needs = {}
    if "build" in spec:
        needs["build"] = spec["build"].get("needs", [])
    if (spec.get("release") or {}).get("needs"):
        needs["release"] = spec["release"]["needs"]
    if "via" in spec:
        needs["via"] = [inst.VIA_HOST[t] for t in spec["via"] if t in inst.VIA_HOST]
    if inst.pkg_manager(spec) == "aur":
        needs["pkg"] = ["yay"]
    elif spec.get("pkg_needs"):
        needs["pkg"] = spec["pkg_needs"]
    return needs


def program_methods(spec: dict) -> list[str]:
    """Install methods available on this machine (no `pkg` when this
    machine's package manager has no package for it)."""
    return [m for m in ("build", "release", "pkg", "via")
            if m in spec and (m != "pkg" or inst.pkg_manager(spec))]


def program_item(ctx: Context, prog: dict, spec: dict, info: dict) -> Item:
    methods = program_methods(spec)
    label = {"pkg": inst.pkg_manager(spec)}
    if "via" in spec:
        label["via"] = next(iter(spec["via"]))
    item = Item(key=prog["id"], group=prog["group"], label=prog["name"],
                methods=[label.get(m) or m for m in methods], method_keys=methods,
                installed=bool(info["path"]))
    detect = prog.get("detect", "")
    if info["path"] and detect != "vswhere" and not detect.startswith("appx:"):
        # (VS Build Tools and Store apps: their own installers remove them)
        path = info["path"]
        item.remove = lambda it, c: inst.uninstall_program(c, prog, spec, path, info["version"])
        # (same file, same version: still there; nvm's link now runs another Node)
        item.verify_removed = lambda c: (
            f"still installed ({path})" if not c.test_mode and Path(path).exists()
            and inst.installed_version(prog, path) == info["version"] else None)
    # Arch: its packages (official or AUR) are current, and `yay -Syu` keeps them so
    if label["pkg"] in ("pacman", "aur"):
        item.method = methods.index("pkg")
    item.needs = method_needs(spec)
    v, latest = info["version"], info["latest"]
    where = where_from(ctx, info["path"])
    if info.get("broken"):
        item.status = "installed, but won't start: reinstall"
        item.tone, item.checked = "missing", True
    elif not info["path"]:
        item.status = "not installed" + (f"  → {version_text(latest)}" if latest else "")
        item.tone, item.checked = "missing", not prog.get("optional")
    elif inst.older(v, latest):
        item.status = f"{version_text(v)} → {version_text(latest)}{where}"
        item.tone = "update"
    elif info.get("unrecorded") and latest and where == "  (dotfiles)":
        # Installed before setup recorded release tags: reinstalling records it
        item.status = f"version not recorded → {version_text(latest)}{where}"
        item.tone = "update"
    elif not v:  # present, but there's no version to compare (sourced files)
        item.status = f"installed{where}"
        item.tone, item.locked = "ok", True
    else:
        item.status = f"{version_text(v)}{' (latest)' if latest else ''}{where}"
        item.tone, item.locked = "ok", True
    if info["error"]:
        item.status += "  (latest unknown)"

    notes = []
    if "build" in spec:
        needs = ", ".join(spec["build"].get("needs", [])) or "nothing extra"
        what = f"the {spec['build']['branch']} branch" if spec["build"].get("branch") else "the latest tag"
        notes.append(f"build: {what} of {prog['repo']}, needs {needs}")
    if info["release"] and info["release"][1]:
        notes.append(f"release: {info['release'][1]}")
    if "via" in spec:
        (tool, packages), = spec["via"].items()
        notes.append(f"{tool}: {packages}")
    if item.tone == "update":
        notes.append("the old copy is removed after the install")
    if info["error"]:
        notes.append(f"version check failed: {info['error']}")
    if info.get("broken"):
        notes.insert(0, info["broken"])
    item.note = " · ".join(notes)
    if info["in_place"]:
        kind, ident, have, newest = info["in_place"]
        item.status = f"{version_text(have)} → {version_text(newest)}  ({kind} {ident})"
        item.tone, item.locked = "update", False
        item.methods, item.method_keys, item.method, item.needs = [f"{kind} upgrade"], ["upgrade"], 0, {}
        item.note = f"{kind} upgrade {ident}, in place"
    if prog["id"] == "node" and inst.nvm_present():
        # nvm manages Node here: no second copy beside it
        item.methods, item.method_keys, item.method = ["nvm"], ["nvm"], 0
        item.needs = {}
        item.note = "nvm install lts, nvm use lts; other Node copies are removed"

    # A copy in the dotfiles folder only counts once it's what a new terminal runs
    item.verify = lambda c: inst.ours_runs(c, prog) if (c.root / prog["id"]).exists() else None
    other_first = WINDOWS and info["path"] and ctx.root not in Path(info["path"]).resolve().parents
    ours = inst.our_copy(ctx, prog) if other_first else None
    if ours and not inst.older(ours[1], latest):
        # Current already, but another copy comes first on PATH: fix that, no reinstall
        item.status = (f"{version_text(ours[1])} in dotfiles, but {version_text(v)} runs first"
                       f"  ({Path(info['path']).parent})")
        item.tone, item.checked, item.locked = "update", True, False
        item.methods, item.method_keys, item.method, item.needs = ["fix PATH"], ["takeover"], 0, {}
        item.note = ("Puts the dotfiles copy first on PATH; the other copy is removed if a package "
                     "manager installed it, else its folder moves to the end of PATH")
    shadow = inst.shadowing(ctx, spec, prog["command"]) if info["path"] and not ours else None
    if shadow:
        # Its package's copy is there, but another program's folder comes first
        first, own = shadow
        owner = inst.folder_owner(ctx, first)
        also = [c for c in inst.shadowed_commands(first) if c != prog["command"]]
        own_v = version_text(inst.installed_version(prog, str(own)))
        item.status = (f"{version_text(v)} from {owner + ' runs' if owner else first} first, "
                       f"not {inst.pkg_manager(spec) or 'its'} {own_v}  ({first})")
        item.tone, item.checked, item.locked = "update", True, False
        item.methods, item.method_keys, item.method, item.needs = ["fix PATH"], ["demote"], 0, {}
        item.note = (f"Moves {first} to the end of PATH"
                     + (f"; also changes {', '.join(also[:10])}{' …' if len(also) > 10 else ''}"
                        if also else ""))
        item.verify = lambda c: (f"{first} still comes first on PATH"
                                 if inst.shadowing(c, spec, prog["command"]) else None)

    def run(it: Item, c: Context) -> None:
        method = it.method_keys[it.method]
        # An earlier item may have brought it along (LuaRocks comes with Lua on Windows)
        if not info["path"] and not c.test_mode and shutil.which(prog["command"]):
            print(f"  already installed by another item: {shutil.which(prog['command'])}")
            return
        if method == "release":
            if not info["release"] and not (spec["release"].get("source")):
                raise SetupError("no release file found for this OS")
            inst.install_release(c, prog, spec, info)
        elif method == "build":
            inst.install_build(c, prog, spec, info)
        elif method == "via":
            inst.install_via(c, prog, spec)
        elif method == "nvm":
            inst.update_with_nvm(c, prog, spec)
        elif method == "takeover":
            inst.take_over(c, prog, spec, ours[0])
        elif method == "demote":
            inst.demote_folder(c, shadow[0])
        elif method == "upgrade":  # its package manager updates it where it is
            inst.install_pkg(c, prog, spec, upgrade=True)
        else:
            inst.install_pkg(c, prog, spec)
            if info["path"]:  # it was somewhere else before (a file in ~/.local/bin, say)
                inst.remove_old_copies(c, prog, spec)
    item.run = run
    return item


# ─── Other steps ────────────────────────────────────────────────────────────

def interactive(ctx: Context, cmd: list[str], what: str) -> None:
    if ctx.test_mode:
        print(f"  (test mode) would run: {' '.join(cmd)}")
        return
    if not shutil.which(cmd[0]):
        raise SetupError(f"{cmd[0]} isn't installed ({what} needs it)")
    code = subprocess.run(cmd).returncode
    inst.keep_title()
    if code != 0:
        raise SetupError(f"{' '.join(cmd)} didn't finish")


def font_item(ctx: Context, catalog: dict) -> Item:
    font = catalog.get("font", {})
    dirs = ([Path(ctx.values["LOCALAPPDATA"]) / "Microsoft" / "Windows" / "Fonts",
             Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"] if WINDOWS else
            [ctx.home / ".local" / "share" / "fonts", Path("/usr/share/fonts")])
    item = Item(key="font", group="Editor setup", label=f"{font.get('name', 'Nerd')} Nerd Font",
                note="Terminal and prompt icons (oh-my-posh font install)")
    if inst.WSL:  # the terminal runs on Windows and draws with Windows' fonts
        item.status, item.tone, item.locked, item.checked = "not needed in WSL", "ok", True, False
        return item
    found = any(any(d.rglob(font.get("files", "*Nerd*"))) for d in dirs if d.exists())
    item.status, item.tone = ("installed", "ok") if found else ("not installed", "missing")
    item.locked, item.checked = found, not found
    item.run = lambda it, c: interactive(c, ["oh-my-posh", "font", "install", font["name"]], "the font")
    return item


def nvim_plugins_item(ctx: Context) -> Item:
    if WINDOWS:
        config, data = Path(ctx.values["LOCALAPPDATA"]) / "nvim", Path(ctx.values["LOCALAPPDATA"]) / "nvim-data"
    else:
        config = Path(ctx.values["XDG_CONFIG_HOME"]) / "nvim"
        data = Path(os.environ.get("XDG_DATA_HOME") or ctx.home / ".local" / "share") / "nvim"
    try:
        wanted = json.loads((config / "lazy-lock.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        wanted = {}
    missing = [name for name in wanted if not (data / "lazy" / name).exists()]
    item = Item(key="nvim-plugins", group="Editor setup", label="Neovim plugins",
                note="Versions pinned in lazy-lock.json (:Lazy restore)")
    if not wanted:
        item.status, item.tone = "no lazy-lock.json (run install)", "missing"
    elif missing:
        item.status, item.tone, item.checked = f"{len(missing)} of {len(wanted)} missing", "missing", True
    else:
        item.status, item.tone, item.locked = f"all {len(wanted)} installed", "ok", True
    item.run = lambda it, c: interactive(c, ["nvim", "--headless", "+Lazy! restore", "+qa"], "plugins")
    if (data / "lazy").exists():
        item.installed = True
        item.remove = lambda it, c: inst._delete(c, data / "lazy")
    return item


def git_identity_item(ctx: Context, identity_file: Path, set_identity: Callable) -> Item:
    def get(key):
        if not identity_file.exists():
            return ""
        return inst.run_quiet(["git", "config", "--file", str(identity_file), "--get", key]).strip()
    name, email = (get("user.name"), get("user.email")) if shutil.which("git") else ("", "")
    item = Item(key="git-identity", group=ACCOUNTS, label="Git name and email",
                note=f"Saved in {identity_file}, outside the repo")
    if name and email:
        item.status, item.tone = f"{name} <{email}>", "ok"
    else:
        item.status, item.tone, item.checked = "not set", "missing", True

    def run(it, c):
        if c.test_mode:
            print("  (test mode) would ask for the git name and email")
        else:
            set_identity(dry_run=False)
    item.run = run
    return item


def ssh_item(ctx: Context) -> Item:
    ssh = ctx.home / ".ssh"
    keys = [p for p in ssh.glob("id_*") if not p.name.endswith(".pub")] if ssh.exists() else []
    item = Item(key="ssh", group=ACCOUNTS, label="SSH key for GitHub",
                note="Creates ~/.ssh/id_ed25519; uploads it with gh if signed in, "
                     "else copies it to the clipboard")
    if keys:
        item.status, item.tone, item.locked = f"{keys[0].name} exists", "ok", True
    else:
        item.status, item.tone, item.checked = "no key", "missing", True

    def run(it, c):
        key = c.home / ".ssh" / "id_ed25519"
        email = inst.run_quiet(["git", "config", "--get", "user.email"]).strip() or "dotfiles"
        interactive(c, ["ssh-keygen", "-t", "ed25519", "-C", email, "-f", str(key)], "the SSH key")
        if c.test_mode:
            return
        pub = key.with_suffix(".pub")
        title = f"{platform.node()} (dotfiles)"
        if shutil.which("gh") and subprocess.run(["gh", "auth", "status"], capture_output=True).returncode == 0:
            subprocess.run(["gh", "ssh-key", "add", str(pub), "--title", title], check=True)
            print("  public key uploaded to GitHub")
            return
        text = pub.read_text()
        copier = (["clip"] if WINDOWS else
                  ["wl-copy"] if shutil.which("wl-copy") else ["xclip", "-sel", "clip"] if shutil.which("xclip") else None)
        if copier:
            subprocess.run(copier, input=text, text=True)
            print("  public key copied to the clipboard")
        print(f"  {text.strip()}\n  Add it at https://github.com/settings/ssh/new")
    item.run = run
    return item


def gh_login_item(ctx: Context) -> Item:
    item = Item(key="gh-login", group=ACCOUNTS, label="GitHub sign-in",
                note="gh auth login (pick SSH to upload your key)")
    if shutil.which("gh") and subprocess.run(["gh", "auth", "status"], capture_output=True).returncode == 0:
        item.status, item.tone, item.locked = "signed in", "ok", True
    else:
        item.status, item.tone, item.checked = "signed out", "missing", True
    item.run = lambda it, c: interactive(c, ["gh", "auth", "login"], "GitHub sign-in")
    item.remove = lambda it, c: interactive(c, ["gh", "auth", "logout", "--hostname", "github.com"],
                                            "signing out")
    return item


def claude_login_item(ctx: Context) -> Item:
    item = Item(key="claude-login", group=ACCOUNTS, label="Claude sign-in",
                note="claude auth login (opens the browser)")
    status = {}
    if shutil.which("claude"):
        try:
            status = json.loads(inst.run_quiet(["claude", "auth", "status"]))
        except ValueError:
            pass
    if status.get("loggedIn"):
        item.status, item.tone, item.locked = f"signed in ({status.get('authMethod', '')})", "ok", True
    else:
        item.status, item.tone, item.checked = "signed out", "missing", True
    item.run = lambda it, c: interactive(c, ["claude", "auth", "login"], "Claude sign-in")
    item.remove = lambda it, c: interactive(c, ["claude", "auth", "logout"], "signing out")
    return item


def claude_plugins_item(ctx: Context, catalog: dict) -> Item:
    try:
        settings = json.loads((ctx.home / ".claude" / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        settings = {}
    wanted = [p for p, on in settings.get("enabledPlugins", {}).items() if on]
    installed = set()
    if shutil.which("claude"):
        try:
            installed = {p["id"] for p in json.loads(inst.run_quiet(["claude", "plugin", "list", "--json"], 60))}
        except (ValueError, TypeError, KeyError):
            pass
    missing = [p for p in wanted if p not in installed]
    item = Item(key="claude-plugins", group=ACCOUNTS, label="Claude plugins",
                note="Enabled in settings.json: " + (", ".join(wanted) or "none"))
    if not wanted:
        item.status, item.tone, item.locked = "none enabled", "ok", True
    elif missing:
        item.status, item.tone, item.checked = f"{len(missing)} of {len(wanted)} missing", "missing", True
    else:
        item.status, item.tone, item.locked = f"all {len(wanted)} installed", "ok", True
    markets = catalog.get("claude", {}).get("marketplaces", {})

    def run(it, c):
        for plugin in (missing or wanted):
            market = plugin.split("@", 1)[1] if "@" in plugin else ""
            if market in markets:
                if c.test_mode:
                    print(f"  (test mode) would add marketplace {markets[market]}")
                else:
                    subprocess.run(["claude", "plugin", "marketplace", "add", markets[market]],
                                   capture_output=True)
            interactive(c, ["claude", "plugin", "install", plugin], "plugins")
    item.run = run
    present = [p for p in wanted if p in installed]
    if present:
        item.installed = True

        def remove(it, c):
            for plugin in present:
                interactive(c, ["claude", "plugin", "uninstall", plugin], "plugins")
        item.remove = remove
    return item


def wsl_state(store_wsl: Path) -> str:
    """Where the Store WSL stands: "missing", "no feature" (Windows' own WSL
    feature is off), "restart" (turned on, but Windows hasn't restarted since),
    "no arch" or "installed"."""
    if not store_wsl.exists():
        return "missing"
    raw = subprocess.run([str(store_wsl), "-l", "-q"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT).stdout
    text = raw.replace(b"\0", b"").decode("utf-8", errors="ignore")  # (UTF-16)
    if "archlinux" in text.lower():
        return "installed"
    if "WSL_E_WSL_OPTIONAL_COMPONENT_REQUIRED" not in text:  # (codes aren't translated)
        return "no arch"
    state = inst.run_quiet(["powershell", "-NoProfile", "-Command",
                            "(Get-CimInstance Win32_OptionalFeature -Filter "
                            "\"Name='VirtualMachinePlatform'\").InstallState"])
    return "restart" if state.strip() == "1" else "no feature"


def windows_items(ctx: Context, identity_file: Path) -> list[Item]:
    import winreg

    def reg(root, path, name):
        try:
            with winreg.OpenKey(root, path) as key:
                return winreg.QueryValueEx(key, name)[0]
        except OSError:
            return None
    HKLM, HKCU = winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER
    group = "Windows settings"
    items = []

    fs = r"SYSTEM\CurrentControlSet\Control\FileSystem"
    git_long = inst.run_quiet(["git", "config", "--get", "core.longpaths"]).strip() == "true"
    on = reg(HKLM, fs, "LongPathsEnabled") == 1 and git_long
    it = Item(key="long-paths", group=group, label="Long paths",
              note="LongPathsEnabled (admin) and git core.longpaths")
    it.status, it.tone, it.locked, it.checked = ("on", "ok", True, False) if on else ("off", "missing", False, True)

    def run_long(i, c):
        c.queue_admin("Turn on long paths",
                      f"Set-ItemProperty -Path 'HKLM:\\{fs}' -Name LongPathsEnabled -Value 1 -Type DWord")
        if not c.test_mode:
            identity_file.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "config", "--file", str(identity_file), "core.longpaths", "true"], check=True)

    def off_long(i, c):
        c.queue_admin("Turn off long paths",
                      f"Set-ItemProperty -Path 'HKLM:\\{fs}' -Name LongPathsEnabled -Value 0 -Type DWord")
        if not c.test_mode:
            subprocess.run(["git", "config", "--file", str(identity_file), "--unset", "core.longpaths"])
    it.run, it.remove = run_long, off_long
    items.append(it)

    adv = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
    on = reg(HKCU, adv, "HideFileExt") == 0 and reg(HKCU, adv, "Hidden") == 1
    it = Item(key="explorer", group=group, label="Explorer: extensions, hidden",
              note="Takes effect after Explorer restarts")
    it.status, it.tone, it.locked, it.checked = ("on", "ok", True, False) if on else ("off", "missing", False, True)

    def run_explorer(i, c):
        if c.test_mode:
            print("  (test mode) would set HideFileExt=0, Hidden=1")
            return
        with winreg.OpenKey(HKCU, adv, 0, winreg.KEY_WRITE) as key:
            winreg.SetValueEx(key, "HideFileExt", 0, winreg.REG_DWORD, 0)
            winreg.SetValueEx(key, "Hidden", 0, winreg.REG_DWORD, 1)

    def off_explorer(i, c):  # Windows' defaults
        if c.test_mode:
            print("  (test mode) would set HideFileExt=1, Hidden=2")
            return
        with winreg.OpenKey(HKCU, adv, 0, winreg.KEY_WRITE) as key:
            winreg.SetValueEx(key, "HideFileExt", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(key, "Hidden", 0, winreg.REG_DWORD, 2)
    it.run, it.remove = run_explorer, off_explorer
    items.append(it)

    dev = r"SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock"
    on = reg(HKLM, dev, "AllowDevelopmentWithoutDevLicense") == 1
    it = Item(key="dev-mode", group=group, label="Developer Mode",
              note="Symlinks without admin (turning it on needs admin)")
    it.status, it.tone, it.locked, it.checked = ("on", "ok", True, False) if on else ("off", "missing", False, True)
    it.run = lambda i, c: c.queue_admin(
        "Turn on Developer Mode",
        f"New-Item -Path 'HKLM:\\{dev}' -Force | Out-Null; "
        f"New-ItemProperty -Path 'HKLM:\\{dev}' -Name AllowDevelopmentWithoutDevLicense -Value 1 -PropertyType DWord -Force | Out-Null")
    it.remove = lambda i, c: c.queue_admin(
        "Turn off Developer Mode",
        f"Set-ItemProperty -Path 'HKLM:\\{dev}' -Name AllowDevelopmentWithoutDevLicense -Value 0 -Type DWord")
    items.append(it)

    # Windows 10's built-in wsl.exe is only an installer stub: it knows just
    # Microsoft's old distro list, which has no Arch. The Store WSL (in
    # Program Files) reads the current list.
    store_wsl = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "WSL" / "wsl.exe"
    state = wsl_state(store_wsl)
    it = Item(key="wsl", group=group, label="WSL + Arch Linux",
              note="Admin; a new WSL needs a reboot before Arch can be added")
    it.status = {"installed": "installed", "restart": "restart Windows to finish WSL",
                 "no arch": "WSL installed, Arch Linux not"}.get(state, "not installed")
    it.tone, it.locked, it.checked = "ok" if state == "installed" else "missing", state in ("installed", "restart"), False

    def install_wsl(i: Item, c: Context) -> None:
        if state == "restart":  # (--only wsl checks it even when locked)
            raise SetupError("restart Windows to finish WSL, then run dotfiles install prog again")
        if state in ("missing", "no feature"):
            c.queue_admin("Install WSL", "wsl --install --no-distribution")
        exe = str(store_wsl).replace("'", "''")
        c.queue_admin("Install Arch Linux in WSL",
                      f"& '{exe}' --install -d archlinux --no-launch; "
                      "if ($LASTEXITCODE) { Write-Host '  If WSL was just installed: reboot, "
                      "then run dotfiles install prog again' }")
    it.run = install_wsl
    items.append(it)
    return items


# ─── Assembling and running ─────────────────────────────────────────────────

def catalog_programs(ctx: Context, catalog: dict) -> list[tuple[dict, dict]]:
    """(program, this OS's spec) for programs offered on this machine."""
    out = []
    for p in catalog.get("program", []):
        spec = p.get(ctx.os)
        if spec is None or (p.get("only_with") and not shutil.which(p["only_with"])):
            continue
        if program_methods(spec):
            out.append((p, spec))
    ctx.programs = out  # (the PATH checks name the program a folder belongs to)
    return out

def build_items(ctx: Context, catalog: dict, identity_file: Path, set_identity: Callable,
                only: set | None = None) -> list[Item]:
    """All checklist items, or with `only`, just those keys (plus the
    toolchains their builds need), so fewer version checks are made."""
    programs = catalog_programs(ctx, catalog)
    if only:
        needs = {n for p, s in programs if p["id"] in only
                 for ids in method_needs(s).values() for n in ids}
        programs = [(p, s) for p, s in programs if p["id"] in only | needs]
    makers = {
        "font": (font_item, ctx, catalog),
        "nvim-plugins": (nvim_plugins_item, ctx),
        "git-identity": (git_identity_item, ctx, identity_file, set_identity),
        "ssh": (ssh_item, ctx),
        "gh-login": (gh_login_item, ctx),
        "claude-login": (claude_login_item, ctx),
        "claude-plugins": (claude_plugins_item, ctx, catalog),
    }
    if WINDOWS:
        makers["windows"] = (windows_items, ctx, identity_file)
    labels = {"font": "Nerd Font", "nvim-plugins": "Neovim plugins", "git-identity": "git identity",
              "ssh": "SSH key", "gh-login": "GitHub sign-in", "claude-login": "Claude sign-in",
              "claude-plugins": "Claude plugins", "windows": "Windows settings"}
    chosen = {k: m for k, m in makers.items() if not only or k in only or k == "windows"}
    from .packages import package_items, system_item  # (it imports this module)
    if not only or any(k.startswith("pkgs-") or k in ("nvim-update", "claude-update") for k in only):
        chosen["packages"] = (package_items, ctx, catalog, only)
        labels["packages"] = "packages and plugins"
    with checks("Checking programs and accounts") as (live, pool):
        live.expect(len(programs) + len(chosen))
        infos = list(pool.map(lambda ps: live.task(
            ps[0]["name"], detect_program, ctx, *ps,
            result=lambda info, p=ps[0]: check_result(p, info)), programs))
        futures = {k: pool.submit(live.task, labels[k], *m, result=packages_result if k == "packages" else item_result)
                   for k, m in chosen.items()}
        extra = {k: f.result() for k, f in futures.items()}
    inst.keep_title()

    prog_items = [program_item(ctx, p, s, info) for (p, s), info in zip(programs, infos)]
    items = []
    if not WINDOWS and (not only or "system" in only):
        behind = [f"{p['name']} {version_text(i['version'])} → {version_text(i['latest'])}"
                  for (p, s), i in zip(programs, infos)
                  if i["path"] and inst.older(i["version"], i["latest"])
                  and inst.detect_origin(ctx, s, i["path"]).kind in ("pacman", "apt")]
        items += [x for x in [system_item(behind)] if x]
    items += [i for i in prog_items if i.group != ACCOUNTS]
    items += [extra[k] for k in ("font", "nvim-plugins", "git-identity", "ssh", "gh-login") if k in extra]
    items += [i for i in prog_items if i.group == ACCOUNTS]
    items += [extra[k] for k in ("claude-login", "claude-plugins") if k in extra]
    items += extra.get("packages", [])
    items += extra.get("windows", [])
    if only:
        items = [i for i in items if i.key in only or i.key in needs]
    return [i.finalize() for i in items]


def select_only(items: list[Item], only: set, prefer: str | None) -> None:
    """--only: check each named item that isn't already fine; --prefer picks
    its install method when it has that one (e.g. release, for a quick start)."""
    for i in items:
        if i.key not in only:
            # (a toolchain listed only because one method could need it:
            # update_deps checks it if the chosen method really does)
            i.checked = i.default_checked = False
            continue
        if prefer and prefer in i.method_keys:
            i.method = i.method_keys.index(prefer)
        if i.tone != "ok":
            i.checked = True
            i.default_checked = True


def update_deps(items: list[Item]) -> None:
    """Checks (and locks) what the chosen installs need first: toolchains for
    builds, and npm/uv/... for `via` installs."""
    needed: dict[str, list[str]] = {}
    for i in items:
        if i.checked and i.method_keys:
            for n in i.needs.get(i.method_keys[i.method], []):
                needed.setdefault(n, []).append(i.label)
    for i in items:
        if i.forced and i.key not in needed:
            i.forced, i.locked = False, i.base_locked
            i.checked, i.note = i.default_checked, i.base_note
        # Missing (or broken): installed first. Marked for removal: kept.
        # (installed but old is fine)
        if i.key in needed and (i.tone == "missing" or i.removing):
            i.forced = i.locked = True
            i.checked, i.removing = i.tone == "missing", False
            i.note = "Needed for " + ", ".join(needed[i.key])


def print_table(items: list[Item]) -> None:
    group = None
    for i in items:
        if i.group != group:
            print(f"\n{i.group}")
            group = i.group
        box = f"[{i.mark()}]"
        method = i.methods[i.method] if i.methods else ""
        print(f"  {box} {i.label:<30} {i.status:<44} {method}")


def stdin_is_terminal() -> bool:
    """isatty(), except that on Windows it also says True for NUL; a real
    console is one that GetConsoleMode accepts."""
    if not sys.stdin.isatty():
        return False
    if not WINDOWS:
        return True
    import ctypes
    import msvcrt
    mode = ctypes.c_uint32()
    handle = msvcrt.get_osfhandle(sys.stdin.fileno())
    return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))


def run_setup(ctx: Context, catalog: dict, identity_file: Path, set_identity: Callable,
              assume_yes: bool, list_only: bool, only: set | None = None,
              prefer: str | None = None) -> int:
    inst.add_user_bin_to_path(ctx)
    inst.refresh_path_from_registry()  # (a terminal opened before the last install)
    items = build_items(ctx, catalog, identity_file, set_identity, only)
    if only:
        unknown = only - {i.key for i in items}
        if unknown:
            print(f"Not available here: {', '.join(sorted(unknown))}")
        select_only(items, only, prefer)
    update_deps(items)
    return run_items(ctx, items, "dotfiles install prog", assume_yes, list_only)


def run_items(ctx: Context, items: list[Item], title: str, assume_yes: bool, list_only: bool) -> int:
    ctx.assume_yes = assume_yes
    title += f"  (test mode: {ctx.home})" if ctx.test_mode else ""
    if list_only:
        print_table(items)
        return 0
    if not assume_yes:
        if not stdin_is_terminal():
            print_table(items)
            print("\nNot a terminal: pass --yes to run the checked items.")
            return 1
        if not checklist(items, title, on_change=update_deps):
            print("Cancelled.")
            return 1
    # Removals first: a program moving to another source is reinstalled after
    chosen = [i for i in items if i.removing] + [i for i in items if i.checked and not i.removing]
    if not chosen:
        print("Nothing selected.")
        return 0

    results = []
    cancelled = False
    path_before = inst.registry_path()
    for i in chosen:
        if cancelled:
            results.append((i, "not run"))
            continue
        if i.removing:
            heading, step, done = f"Remove {i.label}", i.remove, "removed"
        else:
            method = f" ({i.methods[i.method]})" if i.methods else ""
            heading, step, done = f"{i.label}{method}", i.run, "done"
        print(f"\n── {heading} " + "─" * max(0, 60 - len(heading)), flush=True)
        try:
            step(i, ctx)
            results.append((i, done))
        except (SetupError, subprocess.CalledProcessError, OSError) as e:
            print(f"  failed: {e}")
            results.append((i, f"failed: {e}"))
        except (KeyboardInterrupt, EOFError):
            print("\n  cancelled")
            results.append((i, "cancelled"))
            cancelled = True
        inst.keep_title()  # (a step may have run a program that renamed the tab)
    if not cancelled:
        # (a new install's folder may hide programs installed earlier: Free Pascal's make)
        inst.demote_new_shadows(ctx, ";".join(os.path.expandvars(p) for p in path_before if p))
    admin_ok = not cancelled and inst.run_admin_batch(ctx)
    if admin_ok or ctx.admin_failed:
        inst.prune_user_path(ctx)
    inst.shorten_user_path(ctx)
    # A new copy only counts once it's the one a new terminal runs
    results = [(i, i.verify(ctx) or outcome if outcome == "done" and i.verify else outcome)
               for i, outcome in results]
    # ... and a removal once it's gone (a failed admin step leaves it in place)
    results = [(i, i.verify_removed(ctx) or outcome if outcome == "removed" and i.verify_removed
                else outcome) for i, outcome in results]

    print("\nSummary")
    for i, outcome in results:
        print(f"  {'✓' if outcome in ('done', 'removed') else '✗'} {i.label}: {outcome}")
    for description in ctx.admin_failed:
        print(f"  ✗ admin step failed: {description}")
    if ctx.admin_lines and not admin_ok and not ctx.admin_failed:
        print("  ✗ admin steps " + ("skipped" if cancelled else "didn't run"))
    if ctx.log_path:
        print(f"\nFull output: {ctx.log_path}")
    if cancelled:
        return 130
    if inst.registry_path() != path_before:
        print(f"\nPATH changed: run {inst.RELOAD_PATH} to load it here.")
    return 0 if all(o in ("done", "removed") for _, o in results) and admin_ok else 1
