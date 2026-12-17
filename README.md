# dotfiles

Config for PowerShell, Neovim, vifm, Claude Code, Windows Terminal and git,
for Windows and Linux.

The real files stay where each program reads them. This repo holds copies,
and `dotfiles.py` moves them in either direction. `manifest.toml` lists every
tracked file and its location on each OS.

## Everyday use

Edit your config files where they live, as usual. Then, from this folder:

```
python dotfiles.py status    # what differs between the repo and the real files
python dotfiles.py diff      # the differences, line by line
python dotfiles.py save      # copy the real files in and commit them
```

`save -m "message"` sets the commit message; `save --no-commit` only copies.
Running with no command shows `status`.

Don't edit the copies in this repo: `save` overwrites them with the real files.

## New machine

You need git to clone the repo; Python isn't needed.

**Windows**
```
git clone <repo-url> $HOME\dotfiles
cd $HOME\dotfiles
.\bin\dotfiles-windows-x64.exe install --dry-run   # see what it will do
.\bin\dotfiles-windows-x64.exe install
```

**Linux**
```
git clone <repo-url> ~/dotfiles
cd ~/dotfiles
./bin/dotfiles-linux-x64 install --dry-run
./bin/dotfiles-linux-x64 install
```

`install` backs up any file it replaces as `<name>.bak-<date-time>` next to it,
and clones the vifm color schemes if they're missing. Files that already match
are left alone.

The Linux binary was built on Arch (glibc 2.42) and won't start on distros
with an older glibc (e.g. Ubuntu 24.04). Use `python3 dotfiles.py install`
there, or rebuild the binary on that machine (below).

## Tracking another file

Add a `[[file]]` entry to `manifest.toml` with its path in the repo and its
real location on each OS, then run `save`.

## Rebuilding the binaries

After changing `dotfiles.py`, rebuild so the binaries match:

```
python dotfiles.py build                # Windows -> bin/dotfiles-windows-x64.exe
wsl -- python3 dotfiles.py build        # Linux   -> bin/dotfiles-linux-x64
```

`build` uses the PyInstaller installed for the Python running it. If there is
none (as in WSL), it installs one into a separate cache folder
(`~/.cache/dotfiles-build`) instead of your main Python.

## Not tracked, on purpose

- Credentials and keys: `~/.ssh`, `~/.claude/.credentials.json`,
  `~/.claude.json`, `~/.claude-mem/settings.json` (holds API tokens).
- Program state and history: `vifminfo.json`, Claude's history, sessions and
  caches.
- `vifm/colors`: a clone of github.com/vifm/vifm-colors; `install` clones it.

## Linux notes

The PowerShell profile and `init.lua` still contain Windows-only pieces
(`nvim.exe`, `vifm.exe`, Chocolatey, the `:VifmConfig` path), so they load
on Linux but those parts won't work there yet.
