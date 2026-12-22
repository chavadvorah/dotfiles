"""The checklist's package updates: tools that install packages (npm, uv,
Neovim plugins, ...) and Linux system packages. Each item runs that tool's own
upgrade. They start unticked, like outdated programs.

On Linux one "System packages" item upgrades every pacman or apt program,
since Arch only supports whole-system upgrades.
"""

import shutil
import subprocess
from typing import Callable

from . import installers as inst
from . import outdated
from .installers import WINDOWS, Context
from .items import Item, catalog_programs, interactive

PACKAGES = "Packages and plugins"


def system_item(behind: list[str]) -> Item | None:
    if WINDOWS:
        return None
    manager = inst.linux_package_manager()
    # yay only when it runs (a pacman upgrade can leave it broken until it's rebuilt)
    yay_ok = bool(shutil.which("yay")) and subprocess.run(
        ["yay", "--version"], capture_output=True).returncode == 0
    if manager == "pacman":
        tool = "yay" if yay_ok else "pacman"
        label = f"System packages ({tool} -Syu)"
    elif manager == "apt":
        label = "System packages (apt upgrade)"
    else:
        return None
    item = Item(key="system", group="System", label=label, tone="update", installed=True)
    item.status = f"{len(behind)} programs behind upstream" if behind else "all packages"
    item.note = "Runs first" + (". Behind: " + ", ".join(behind) if behind else "")

    def run(it, c):
        yes = getattr(c, "assume_yes", False)
        if manager == "pacman" and yay_ok:
            interactive(c, ["yay", "-Syu", *(["--noconfirm"] if yes else [])], "the system upgrade")
        elif manager == "pacman":
            interactive(c, ["sudo", "pacman", "-Syu", *(["--noconfirm"] if yes else [])], "the system upgrade")
        else:
            interactive(c, ["sudo", "apt-get", "update"], "the package lists")
            interactive(c, ["sudo", "apt-get", "upgrade", *(["-y"] if yes else [])], "the system upgrade")
    item.run = run
    return item


def _lines(cmd: list[str]) -> list[str]:
    return [l for l in inst.run_quiet(cmd, 60).splitlines() if l.strip()]


def _tool_item(key: str, label: str, found: list | None, error: str | None, note: str) -> Item:
    """A package tool's item, with what its check found."""
    it = Item(key=key, group=PACKAGES, label=label, installed=True, note=note)
    if found:
        names = [f.split()[0] for f in found]
        it.status = f"{len(found)} outdated: {', '.join(names[:4])}{' …' if len(names) > 4 else ''}"
        it.note = " · ".join(found) + " · " + note
        it.tone = "update"
    elif error:
        it.status, it.tone = f"couldn't check: {error}", "error"
    elif found == []:
        it.status, it.tone, it.locked = "up to date", "ok", True
    else:  # (no way to check without changing something)
        it.status, it.tone = "not checked; tick to update", "unknown"
    return it


def package_items(ctx: Context, catalog: dict, only: set | None = None) -> list[Item]:
    """One item per tool that installs packages (language servers, Neovim and
    Claude plugins, ...), or with `only`, just those keys."""
    programs = catalog_programs(ctx, catalog)

    def via(tool: str) -> list[tuple[dict, str]]:
        return [(p, spec["via"][tool]) for p, spec in programs
                if tool in spec.get("via", {}) and shutil.which(p["command"])]
    # key: (label, commands, check; None: can't be checked)
    tools: dict[str, tuple[str, list[list[str]], Callable | None]] = {}
    if shutil.which("npm"):
        prefix = [] if WINDOWS else ["--prefix", str(ctx.home / ".local")]
        tools["npm"] = ("npm global packages", [["npm", "update", "-g", *prefix]],
                        lambda: outdated.npm(prefix))
    if shutil.which("uv") and _lines(["uv", "tool", "list"]):
        tools["uv"] = ("uv tools", [["uv", "tool", "upgrade", "--all"]], outdated.uv)
    if shutil.which("dotnet"):
        names = [l.split()[0] for l in _lines(["dotnet", "tool", "list", "--global"])[2:]]
        if names:
            tools["dotnet"] = (".NET global tools",
                               [["dotnet", "tool", "update", "--global", t] for t in names], outdated.dotnet)
    if shutil.which("go") and via("go"):
        tools["go"] = ("Go programs", [["go", "install", pkg] for _, pkg in via("go")],
                       lambda: outdated.go([p["command"] for p, _ in via("go")]))
    if shutil.which("rustup"):
        tools["rustup"] = ("Rust toolchain", [["rustup", "update"]], outdated.rustup)
    if shutil.which("ghcup"):
        names = [t for t in ("ghc", "cabal", "hls") if t != "hls" or shutil.which("haskell-language-server-wrapper")]
        tools["ghcup"] = ("Haskell (ghcup)", [["ghcup", "upgrade"]] + [
            ["ghcup", "install", t, "recommended", "--set"] for t in names],
            lambda: outdated.ghcup(names))
    if shutil.which("opam") and "default" in inst.run_quiet(["opam", "switch", "list", "--short"]).split():
        # (knowing what's outdated needs `opam update` first, which takes minutes)
        tools["opam"] = ("OCaml packages", [["opam", "update"], ["opam", "upgrade", "--yes"]], None)
    if shutil.which("cs") and via("cs"):
        tools["cs"] = ("Coursier apps", [["cs", "update"]], lambda: outdated.coursier(inst.via_bin("cs")))
    if shutil.which("luarocks") and via("luarocks"):
        rocks = [pkg for _, pkg in via("luarocks")]
        tools["luarocks"] = ("LuaRocks packages", [["luarocks", "install", "--local", p] for p in rocks],
                             lambda: outdated.luarocks(rocks))
    if only:
        tools = {k: t for k, t in tools.items() if f"pkgs-{k}" in only}
    checks_to_run = {k: c for k, (_, _, c) in tools.items() if c}
    if shutil.which("nvim") and (not only or "nvim-update" in only):
        checks_to_run["nvim"] = outdated.nvim_plugins
    if shutil.which("claude") and (not only or "claude-update" in only):
        checks_to_run["claude"] = lambda: outdated.claude_plugins(ctx.home)
    results = outdated.run_all(checks_to_run)

    items = []
    for key, (label, cmds, _) in tools.items():
        found, error = results.get(key, (None, None))
        it = _tool_item(f"pkgs-{key}", label, found, error, " · ".join(" ".join(c) for c in cmds))

        def run(i, c, cmds=cmds, key=key):
            for cmd in cmds:
                c.system(cmd, f"updating with {key}")
            inst.expose_dir(c, inst.via_bin(key))
        it.run = run
        items.append(it.finalize())
    if "nvim" in results:
        items.append(nvim_update_item(*results["nvim"]))
    if "claude" in results:
        items.append(claude_update_item(*results["claude"]))
    return items


def nvim_update_item(found: list | None, error: str | None) -> Item:
    it = _tool_item("nvim-update", "Neovim plugin updates", found, error,
                    "Lazy update; rewrites lazy-lock.json, which `dotfiles save` keeps")

    def run(i, c):
        interactive(c, ["nvim", "--headless", "+Lazy! update", "+qa"], "plugins")
        print("  lazy-lock.json changed: `dotfiles save` keeps it")
    it.run = run
    return it.finalize()


def claude_update_item(found: list | None, error: str | None) -> Item:
    """Plugins from marketplaces that don't update themselves (Claude Code
    and Anthropic's marketplaces do)."""
    plugins = [p for p, _ in found or []]
    it = _tool_item("claude-update", "Claude plugin updates",
                    None if found is None else [line for _, line in found], error,
                    "marketplace update, then plugin update")

    def run(i, c):
        for market in dict.fromkeys(p.partition("@")[2] for p in plugins):
            interactive(c, ["claude", "plugin", "marketplace", "update", market], "the plugin marketplace")
        for p in plugins:
            interactive(c, ["claude", "plugin", "update", p], "plugins")
        print("  restart Claude Code to load the new plugins")
    it.run = run
    return it.finalize()
