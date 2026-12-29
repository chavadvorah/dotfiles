"""Short user PATH entries through folder links (Windows).

Explorer drops the whole user PATH once it and the system PATH together pass
about 4095 characters (variables expanded). Tools in long folders are therefore
listed through a junction in ~/.local/opt:

    ~/.local/opt/llvm/bin  ->  ...\\Programs\\dotfiles\\llvm\\clang+llvm-23...\\bin

The registry holds the link form. The rest of the setup works with real
folders: `real` is applied on reading, `short` on writing.
"""

import os
from pathlib import Path

LINKS = Path.home() / ".local" / "opt"
_local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
# Folders whose subfolders each hold one tool
TOOL_ROOTS = [_local / "Programs" / "dotfiles", _local / "Microsoft" / "WinGet" / "Packages"]


def _key(path) -> str:
    return os.path.expandvars(str(path)).rstrip("\\").lower()


def _below(path: str, root: Path) -> list[str] | None:
    """The parts of path after root; None when it isn't inside."""
    full = os.path.expandvars(path).rstrip("\\")
    if not full.lower().startswith(_key(root) + "\\"):
        return None
    return full[len(str(root)) + 1:].split("\\")


def _target(link: Path) -> str | None:
    """Where a junction points; None if link isn't one."""
    try:
        return os.readlink(link).removeprefix("\\\\?\\").rstrip("\\")
    except OSError:
        return None


def _ours(target: str | None) -> bool:
    """Whether a link target is a tool folder (others may use LINKS too)."""
    return bool(target) and any(_below(target, root) for root in TOOL_ROOTS)


def real(value: str) -> str:
    """A PATH value with link entries replaced by the folders they stand for."""
    out = []
    for entry in value.split(";"):
        parts = _below(entry, LINKS)
        target = _target(LINKS / parts[0]) if parts else None
        out.append("\\".join([target, *parts[1:]]) if target else entry)
    return ";".join(out)


def _split(folder: str) -> tuple[str, Path, list[str]] | None:
    """(link name, folder to link, rest of the path) for a tool's folder.

    The link goes to the tool's root, not its bin folder: programs look for
    files relative to themselves (..\\lib, ..\\share). A folder that only
    wraps another one (a version folder) is skipped."""
    for root in TOOL_ROOTS:
        parts = _below(folder, root)
        if not parts:
            continue
        name = parts[0].lower()
        if "_microsoft.winget.source_" in name:  # publisher.name_source -> name
            name = name.split("_microsoft.winget.source_")[0].split(".", 1)[-1]
        base, rest = root / parts[0], parts[1:]
        while rest and rest[0].lower() not in ("bin", "cmd"):
            try:
                if len(list(base.iterdir())) != 1:
                    break
            except OSError:
                break
            base, rest = base / rest[0], rest[1:]
        return name, base, rest
    return None


def short(value: str) -> str:
    """A PATH value with tool folders replaced by links (made as needed) and
    repeated entries dropped. A folder that can't be linked stays as it is."""
    out, seen, used = [], set(), {}
    for entry in real(value).split(";"):
        if not entry or _key(entry) in seen:
            continue
        seen.add(_key(entry))
        split = _split(entry)
        if split and os.path.isdir(os.path.expandvars(entry)):
            name, base, rest = split
            n = 1
            while used.setdefault(name, _key(base)) != _key(base):  # (two tools, one name)
                n += 1
                name = f"{split[0]}-{n}"
            if _link(LINKS / name, base):
                entry = "\\".join([str(LINKS / name), *rest])
        out.append(entry)
    return ";".join(out)


def _link(link: Path, target: Path) -> bool:
    current = _target(link)
    if current and _key(current) == _key(target):
        return True
    if current and not _ours(current):
        return False
    try:
        import _winapi
        LINKS.mkdir(parents=True, exist_ok=True)
        if current:
            os.rmdir(link)  # (removes the junction, not the folder behind it)
        _winapi.CreateJunction(str(target), str(link))
        return True
    except OSError:
        return False


def remove_unused(value: str) -> None:
    """Deletes our links that no entry of the stored PATH value uses."""
    used = {parts[0].lower() for e in value.split(";") if (parts := _below(e, LINKS))}
    if not LINKS.is_dir():
        return
    for link in LINKS.iterdir():
        if link.name.lower() not in used and _ours(_target(link)):
            try:
                os.rmdir(link)
            except OSError:
                pass


def drop_dead(value: str) -> str:
    """Without link entries whose folder is gone (an uninstalled tool)."""
    return ";".join(e for e in value.split(";")
                    if not (parts := _below(e, LINKS)) or not _ours(_target(LINKS / parts[0]))
                    or os.path.isdir(os.path.expandvars(e)))
