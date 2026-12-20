"""`dotfiles update`: the setup checklist, showing only what's installed and
has something newer, plus updates of packages and plugins.

Where an outdated program came from decides how it's updated:
- dotfiles' own copy: reinstalled the same way (build or release);
- winget, Chocolatey or a plain file (Windows; files in ~/.local/bin on
  Linux): moved into the dotfiles folder from upstream, and the old copy is
  removed (fix-ups for Git, PowerShell and .NET are in installers.after_move);
  programs with no upstream download are upgraded by their package manager;
- nvm (Node on Windows): newest LTS through nvm;
- pacman / apt (Linux): one "System packages" item upgrades them all, since
  Arch only supports whole-system upgrades.

Package tools (npm, uv, Neovim plugins, ...) are listed when their check
(outdated.py) finds something newer, or can't tell.
"""

import shutil
import subprocess
from typing import Callable

from . import installers as inst
from . import outdated
from .installers import WINDOWS, Context, version_text
from .items import (Item, catalog_programs, check_result, detect_program, interactive,
                    method_needs, program_item, run_items, update_deps)
from .progress import checks

PACKAGES = "Packages and plugins"


def _outdated_program(ctx: Context, prog: dict, spec: dict, info: dict,
                      behind_system: list) -> Item | None:
    """The update item for one installed program, or None if it's current
    (or a system package, which the System packages item handles)."""
    if not info["path"]:
        return None
    if info.get("broken"):  # installed but won't start: reinstall, whatever installed it
        return program_item(ctx, prog, spec, info)
    origin = inst.detect_origin(ctx, spec, info["path"])
    v, latest = info["version"], info["latest"]
    # (a dotfiles copy from before release tags were recorded: reinstalling records it)
    newer = inst.older(v, latest) or bool(info.get("unrecorded") and latest
                                         and origin.kind == "dotfiles")
    if origin.kind in ("pacman", "apt"):
        if newer:
            behind_system.append(f"{prog['name']} {version_text(v)} → {version_text(latest)}")
        return None

    item = program_item(ctx, prog, spec, info)
    # Current, but another copy runs first: the dotfiles one (takeover), or a
    # package's, behind another program's folder (demote)
    if item.method_keys in (["takeover"], ["demote"]):
        return item
    where = f"  ({origin.text()})"
    if origin.kind == "nvm":
        if not newer:
            return None
        item.methods, item.method_keys, item.method = ["nvm"], ["nvm"], 0
        item.note = "nvm install lts, nvm use lts; Node installs outside nvm are removed"
    elif origin.kind in ("winget", "choco") and not {"release", "build"} & set(spec):
        # Nothing upstream to download: its package manager updates it in place
        table = inst.winget_upgrades(ctx) if origin.kind == "winget" else inst.choco_upgrades(ctx)
        found = table.get(origin.ident.lower())
        if not found:
            return None
        newer = True
        v, latest = inst.version_tuple(found[0]), inst.version_tuple(found[1])
        item.methods, item.method_keys, item.method = [f"{origin.kind} upgrade"], ["upgrade"], 0
        item.note = f"{origin.kind} upgrade {origin.ident}, in place"
    elif not newer:
        return None
    elif origin.kind != "dotfiles":
        item.note = (f"New copy in the dotfiles folder; the {origin.text()} copy is removed"
                     + (" · " + item.note if item.note else ""))
    item.status = f"{version_text(v)} → {version_text(latest)}{where}"
    item.tone, item.checked, item.locked = "update", True, False
    return item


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
    item = Item(key="system", group="System", label=label, tone="update", checked=True)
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
    """A package tool's item: checked when its check found something newer."""
    it = Item(key=key, group=PACKAGES, label=label, installed=True, note=note)
    if found:
        names = [f.split()[0] for f in found]
        it.status = f"{len(found)} outdated: {', '.join(names[:4])}{' …' if len(names) > 4 else ''}"
        it.note = " · ".join(found) + " · " + note
        it.tone, it.checked = "update", True
    elif error:
        it.status, it.tone = f"couldn't check: {error}", "error"
    else:  # (no way to check without changing something)
        it.status, it.tone = "not checked; tick to update", "ok"
    return it


def package_items(ctx: Context, catalog: dict) -> list[Item]:
    """One item per tool that installs packages (language servers, Neovim and
    Claude plugins, ...), listed when its check finds something newer or
    can't tell: each runs that tool's own upgrade."""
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
    checks_to_run = {k: c for k, (_, _, c) in tools.items() if c}
    checks_to_run["nvim"] = outdated.nvim_plugins if shutil.which("nvim") else None
    checks_to_run["claude"] = (lambda: outdated.claude_plugins(ctx.home)) if shutil.which("claude") else None
    results = outdated.run_all({k: c for k, c in checks_to_run.items() if c})

    items = []
    for key, (label, cmds, check) in tools.items():
        found, error = results.get(key, (None, None))
        if check and found == []:
            continue
        it = _tool_item(f"pkgs-{key}", label, found, error, " · ".join(" ".join(c) for c in cmds))

        def run(i, c, cmds=cmds, key=key):
            for cmd in cmds:
                c.system(cmd, f"updating with {key}")
            inst.expose_dir(c, inst.via_bin(key))
        it.run = run
        items.append(it.finalize())
    if "nvim" in results and results["nvim"][0] != []:
        items.append(nvim_update_item(*results["nvim"]))
    if "claude" in results and results["claude"][0] != []:
        items.append(claude_update_item(*results["claude"]))
    return items


def nvim_update_item(found: list | None, error: str | None) -> Item:
    it = _tool_item("nvim-update", "Neovim plugins", found, error,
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
    it = _tool_item("claude-update", "Claude plugins", [line for _, line in found or []] or None, error,
                    "marketplace update, then plugin update")

    def run(i, c):
        for market in dict.fromkeys(p.partition("@")[2] for p in plugins):
            interactive(c, ["claude", "plugin", "marketplace", "update", market], "the plugin marketplace")
        for p in plugins:
            interactive(c, ["claude", "plugin", "update", p], "plugins")
        print("  restart Claude Code to load the new plugins")
    it.run = run
    return it.finalize()


def _check(ctx: Context, prog: dict, spec: dict, behind_system: list):
    info = detect_program(ctx, prog, spec)
    return info, _outdated_program(ctx, prog, spec, info, behind_system)


def _check_result(prog: dict):
    def word(value) -> tuple[str, str]:
        info, item = value
        if not item:
            return check_result(prog, info)
        tone = "error" if info.get("broken") else "update"
        return f"{prog['name']} {' '.join(item.status.split())}", tone
    return word


def update_items(ctx: Context, catalog: dict) -> list[Item]:
    programs = catalog_programs(ctx, catalog)
    behind_system: list[str] = []
    lists = []
    if WINDOWS:  # read the package lists once; program checks wait for them
        if shutil.which("winget"):
            lists += [("winget packages", "installed", inst.winget_installed),
                      ("winget upgrades", "available", inst.winget_upgrades)]
        if shutil.which("choco"):
            lists += [("Chocolatey packages", "installed", inst.choco_installed),
                      ("Chocolatey upgrades", "available", inst.choco_upgrades)]
    with checks("Checking for updates") as (live, pool):
        live.expect(len(lists) + len(programs) + 1)
        for label, word, f in lists:
            pool.submit(live.task, label, f, ctx,
                        result=lambda d, l=label, w=word: (f"{l}: {len(d)} {w}", "ok"))
        found = list(pool.map(lambda ps: live.task(
            ps[0]["name"], _check, ctx, *ps, behind_system, result=_check_result(ps[0])), programs))
        packages = pool.submit(live.task, "package tools and plugins", package_items, ctx, catalog,
                               result=lambda its: (
                                   "Packages and plugins: " + (", ".join(
                                       f"{i.label} ({i.status.split(':')[0]})" for i in its) or "up to date"),
                                   "update" if any(i.tone == "update" for i in its) else "ok"))
        package_list = packages.result()
    inst.keep_title()
    infos = [info for info, _ in found]
    chosen = [(it, spec) for ((_, spec), (_, it)) in zip(programs, found) if it]
    # Toolchains a chosen method needs, when they're missing (e.g. building
    # Neovim needs CMake): listed too, so update_deps can check them
    needed = {n for it, spec in chosen for ids in method_needs(spec).values() for n in ids}
    have = {it.key for it, _ in chosen}
    deps = [program_item(ctx, p, s, info).finalize() for (p, s), info in zip(programs, infos)
            if p["id"] in needed - have and not info["path"]]
    for d in deps:
        d.checked = d.default_checked = False

    order = {p["id"]: n for n, (p, _) in enumerate(programs)}  # checklist order
    items = [x for x in [system_item(behind_system)] if x]
    items += sorted([it.finalize() for it, _ in chosen] + deps, key=lambda i: order[i.key])
    items += package_list
    return items


def run_update(ctx: Context, catalog: dict, assume_yes: bool, list_only: bool) -> int:
    inst.add_user_bin_to_path(ctx)
    inst.refresh_path_from_registry()
    items = update_items(ctx, catalog)
    update_deps(items)
    if not any(i.tone == "update" for i in items):
        unknown = [i for i in items if i.tone == "error"]
        print("Everything is up to date." if not unknown else "Everything else is up to date.")
        for i in unknown:
            print(f"  {i.label}: {i.status}")
        return 0
    return run_items(ctx, items, "dotfiles update", assume_yes, list_only)
