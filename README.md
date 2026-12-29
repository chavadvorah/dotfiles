# dotfiles

Config for PowerShell, Neovim, vifm, Claude Code, Windows Terminal, git and
(on Linux) bash, plus a setup tool that installs the programs they use, for
Windows and Linux.

The real files stay where each program reads them. This repo holds copies,
and `dotfiles.py` moves them in either direction. `manifest.toml` lists every
tracked file and its location on each OS; files with only a `linux` (or only
a `windows`) location are used on that OS alone.

## Everyday use

Edit your config files where they live, as usual. Then, from this folder:

```
python dotfiles.py status conf   # what differs between the repo and the real files
python dotfiles.py diff          # the differences, line by line
python dotfiles.py save          # copy the real files in and commit them
```

`save -m "message"` sets the commit message; `save --no-commit` only copies.
Running with no command shows the help.

`install` and `status` take a target; without one they do both:

| Target | `install` | `status` |
|---|---|---|
| `conf` (`config`, `configs`) | copies the repo's config files into place | which config files differ |
| `prog` (`program`, `programs`) | opens the program checklist | which programs are installed or outdated |
| `all` (default) | both | both |

`update` pulls this repo and rebuilds the binary. The old `setup` and
`install --no-setup` still work and print the new name.

A program can't change the PATH of the terminal it runs in, so after an
install, run `Update-Path` (PowerShell) or `update-path` (bash) to pick up
the new programs without opening a new terminal. Both come with the shell
configs here.

Don't edit the copies in this repo: `save` overwrites them with the real files.

**Two machines:** `save` copies *this* machine's files in. Before saving on a
machine whose files are older (say Arch after editing on Windows), run
`update` and `install conf` there first, or `save` will bring the old versions
back into the repo.

## New machine

Nothing needs to be installed first, not even git or Python. Download the
binary for your OS from the
[latest GitHub Release](https://github.com/chavadvorah/dotfiles/releases/latest)
and run it:

- Windows: [`dotfiles-windows-x64.exe`](https://github.com/chavadvorah/dotfiles/releases/latest/download/dotfiles-windows-x64.exe)
  (double-click it, or run it in a terminal; SmartScreen may warn because it
  isn't signed: More info → Run anyway)
- Linux: [`dotfiles-linux-x64`](https://github.com/chavadvorah/dotfiles/releases/latest/download/dotfiles-linux-x64)

  ```sh
  curl -LO https://github.com/chavadvorah/dotfiles/releases/latest/download/dotfiles-linux-x64
  chmod +x dotfiles-linux-x64 && ./dotfiles-linux-x64
  ```

Started with no command, outside a clone, it runs `bootstrap`:

1. installs git if it's missing (Windows: PortableGit, which includes Git
   Bash; Linux: pacman or apt),
2. clones this repo to `~/dotfiles` (or updates it if it's already there),
3. copies itself into `~/dotfiles/bin/` for everyday use,
4. runs `install`: config files, then the program checklist.

It asks once before starting. `bootstrap --dir <folder>` clones elsewhere;
`--repo <url>` clones another repo (the URL is built into the binary).

Afterwards, in a new terminal, `dotfiles <command>` works from any folder:
`install` puts the binary on PATH (the clone's `bin\` on the Windows user
PATH as `dotfiles.exe`; a `~/.local/bin/dotfiles` link on Linux).

**By hand**, if git is already there: clone the repo and run
`python dotfiles.py install conf --dry-run`, then `install`. Run this way, `install`
builds the binary first if `bin/` has none (needs pip access for PyInstaller).

`install` backs up any file it replaces as `<name>.bak-<date-time>` next to it,
and clones the vifm color schemes if they're missing. Files that already match
are left alone. If the `~/.gitconfig` it replaces has a name and email, they
move into this machine's `~/.config/git/config` (see Git identity below).

Then `install` opens the **program checklist** (below). `install conf` skips it.

The Linux binary is built on Debian 13 (glibc 2.41): it runs there, on Arch
and on anything newer, but not on older distros (Ubuntu 24.04, Debian 12).
Use `python3 dotfiles.py install` there, or rebuild the binary on that
machine (below).

## Program checklist

```
python dotfiles.py install prog               # the checklist (needs a terminal)
python dotfiles.py install prog --only glow   # just the named items, ticked
python dotfiles.py install prog --yes         # install everything ticked, no checklist
python dotfiles.py status prog                # just print what's installed and what's new
```

It checks every program in `programs.toml` against its latest release and
shows a checklist, grouped: build tools, editor and shell, code tools, Unix
tools, LaTeX, shell tools (Linux), language toolchains and language servers (for
`new`, below), editor setup (font, Neovim plugins), accounts (git name and
email, SSH key, GitHub and Claude sign-in, Claude plugins), packages and
plugins (below) and, on Windows, system settings (long paths, Explorer, Developer Mode, WSL).

- Marks: `[+]` install, `[↑]` upgrade (or reinstall a broken one), `[✓]`
  installed, kept, `[✗]` remove (red), `[ ]` nothing. Missing things start
  at `[+]`, except LaTeX, language toolchains and servers; outdated ones at `[✓]`.
- Keys: ↑/↓ or j/k move, Home jumps to the top, End to Continue, Space or Enter cycles an item's marks (remove
  always last), ←/→ or h/l change how a program is installed (**build** from
  the latest git tag, download the **release**, the package manager, or
  another tool such as npm, uv, dotnet, go, rustup, ghcup, opam, cs or
  luarocks), `a`/`n` all or no installs and upgrades, q quits. The
  **Continue** row after the last item runs it all and shows what it will do
  ("2 to install · 1 to remove"). Pasted text is ignored.
- Removing goes through what installed it: dotfiles' own copies are deleted
  with their PATH entries and links; winget and Chocolatey uninstall in the
  admin prompt; pacman, apt, npm, uv, ... their own uninstall. Sign-ins sign
  out, Windows settings turn off. The SSH key, WSL, the font, the git
  identity, VS Build Tools and Windows Terminal can't be removed here.
- Building needs compilers (VS Build Tools, CMake, Rust, Go …); checking a
  build checks its toolchains too, and checking an npm/uv/... install checks
  that tool when it's missing.
- Programs go in `%LOCALAPPDATA%\Programs\dotfiles` (Windows, added to your
  user PATH) or `~/.local/opt/dotfiles` (Linux, linked into `~/.local/bin`).
- Windows: tool folders are on the user PATH through links in `~\.local\opt`
  (`.local\opt\llvm\bin`), which `install prog` maintains. Explorer drops the whole
  user PATH when it and the system PATH together pass about 4095 characters.
- Windows settings that need admin are collected and run together after
  one admin prompt.
- While a tool runs, one line follows its output, then a result line takes
  its place. The full output goes to `%LOCALAPPDATA%\dotfiles-build\logs`
  (Linux: `~/.cache/dotfiles-build/logs`; the 20 newest are kept). If a tool
  fails, its last 30 lines and the log's path are shown. Tools that ask
  questions (makepkg, removals without `--yes`) get the terminal as usual.
- Where nvm-windows manages Node, Node is installed and updated through nvm,
  and other Node copies are removed.
- A new copy counts as installed only once it's the one a new terminal runs;
  the summary says which copy comes first otherwise. If the dotfiles copy is
  current but another runs first, the item offers **fix PATH**: the dotfiles
  folder goes ahead of the other on the user PATH, and a package-manager copy
  is removed (by its MSI where winget can't, as with PowerShell's and
  CMake's). A copy of unknown origin on the system PATH has its folder moved
  to the end of PATH instead. Failed admin steps are listed by name.
- Some installers put a whole toolbox on the system PATH, which comes before
  the user PATH (Free Pascal's folder has make 3.82, gcc, ld, ...). When such
  a folder hides a program's own winget or Chocolatey copy, the item offers
  **fix PATH**: the folder moves to the end of the user PATH and off the
  system PATH (admin), so its own programs still run. A folder a run adds that
  hides programs installed earlier is moved the same way at the end of the
  run. Windows' own folders are never moved.
- winget installs that fail with "Installer hash does not match" (the
  publisher replaced the file before winget's catalog caught up) are retried
  once after refreshing the catalog.
- WSL: Windows 10's built-in `wsl.exe` only installs WSL and doesn't know Arch
  Linux; setup installs the Store WSL first, then Arch. A new WSL needs a
  restart before Arch can be added; until then the item is locked. Restart and
  run `install prog` again.
- Without signing in to GitHub (`gh auth login`), GitHub allows 60 version
  checks an hour; a few `--list` runs use that up and versions then show
  "latest unknown". Signing in lifts the limit.

- **Linux:** on Arch a program's package is the default (pacman, or the AUR
  through yay when it isn't in the official repos; setup offers yay itself).
  On Debian/Ubuntu, apt's versions are often a year or two old, so programs
  with a release or build default to those. `.bashrc` puts `~/.local/bin`
  first on PATH, so what setup installs there wins over system packages.

**Test mode:** set `DOTFILES_HOME` to an empty folder and everything (configs
and programs) goes inside it; package managers, the registry and admin steps
are only printed.

## Updating

```
python dotfiles.py update          # pull the repo, rebuild the binary
python dotfiles.py update --list   # just say whether there's something new
```

`update` pulls `main` from GitHub (only a fast-forward, on `main` with no local
changes; otherwise it just says how far behind the clone is), and if the
binary's source changed since it was built, rebuilds it (installing Python 3
first if there's none). It changes no config files or programs: run `install`
for those.

Every other command run from the binary (except `build`, `release` and
`bootstrap`) checks the binary before it starts: it records a hash of
`dotfiles.py`, `dotfiles_setup/` and `programs.toml` (uncommitted edits
count), and when the source no longer matches it rebuilds and reruns the
command from the new binary, which also becomes the `dotfiles` command.

### Programs and packages

Outdated programs show in the program checklist, unticked: tick the ones to
upgrade, or press `a` for everything. `--yes` doesn't upgrade them; name them
with `--only` for that. The checklist also has:
- **System packages** (Linux): `yay -Syu` (or `pacman -Syu`) on Arch, `apt
  upgrade` on Debian.
- **Packages and plugins:** npm global packages, uv tools, .NET tools,
  `go install`ed programs, `rustup update`, ghcup, Coursier, LuaRocks;
  Neovim plugins (`:Lazy update`, which rewrites lazy-lock.json: `save` it
  afterwards); Claude plugins from marketplaces that don't update themselves
  (Claude Code and Anthropic's marketplaces do). Each shows what its check
  (the tool's own outdated listing, the package registry, or the plugin's git
  branch or marketplace) found, or "couldn't check" (offline, say).

How a program is updated depends on where it came from:
- **dotfiles' own copy:** reinstalled the same way (build or release).
- **winget, Chocolatey, a plain file** (uv's installer, ...): the newest
  upstream copy goes into the dotfiles folder, then the old copy is removed
  (winget/Chocolatey uninstall, in the one admin prompt; files deleted).
  Programs with no upstream download (gawk, ...) are upgraded in place by
  their package manager instead.
- **Node under nvm:** `nvm install lts` + `nvm use lts`; other Node installs
  (winget's) are removed.
- **Fix-ups:** Git: `CLAUDE_CODE_GIT_BASH_PATH` points Claude Code at the new
  Git Bash. PowerShell: Windows Terminal's PowerShell profile runs `pwsh.exe`
  from PATH, and the old PowerShell is uninstalled last (it may be running
  the update; files in use go at the next restart). .NET: Visual Studio's own
  .NET stays in Program Files but comes off PATH; the new one brings every
  runtime the old one had, so older projects still run.
- A program that's installed but won't start (yay after a pacman upgrade)
  is offered for reinstalling.

Upgrade Git from a plain terminal, not from inside Claude Code: moving it
changes the Git Bash that Claude Code runs commands in. Restart Claude Code
afterwards.

### Git identity

Your name and email are per machine, in `~/.config/git/config`, which isn't
in the repo. `python dotfiles.py git-identity` (or the checklist) asks for
them. When you're signed in with `gh`, it suggests GitHub's private
`<id>+<user>@users.noreply.github.com` address, which links commits to your
account without publishing your real email.

## New coding workspace

```
python dotfiles.py new my-tool                    # pick languages in a checklist
python dotfiles.py new my-tool --lang cpp,python  # or name them
python dotfiles.py new --list-languages
```

It creates `~/dev/my-tool` (`--dir` picks another parent folder) with, for
each language: the usual folder layout, starter code and one passing test,
plus one `Makefile`, `README.md`, `CLAUDE.md` and `.gitignore` for the whole
workspace. With several languages each gets its own subfolder (`cpp/`,
`python/`, ...) and the top Makefile runs every target in each of them.

- **Make targets, the same everywhere:** `make` (build), `make run`,
  `make test`, `make fmt`, `make clean`, `make setup` (dependencies). They
  call the language's own tool: CMake presets + Ninja + clang for C/C++, uv
  for Python, npm + Vite/Vitest for HTML/TS/JS, dotnet for C#/VB, Gradle for
  Java, scala-cli, cargo, go, dune, cabal, fpm, fpc, SBCL/ASDF, SWI-Prolog,
  busted, Icarus Verilog, sqlite3, xmllint/xsltproc. On Windows the recipes
  run in PowerShell 7, on Linux in sh. Neovim's `:Make` runs `make`.
- **Tools:** anything missing (compilers, build tools, the language server)
  is offered in the program checklist first; `--no-tools` skips that, `--yes`
  installs without the checklist. Neovim enables each language server that's
  installed.
- **git:** the first commit goes on `main`, then you're on a `dev` branch.
  It asks whether to create a GitHub repo (private or public) and push;
  `--github no|private|public` answers up front.

Languages: C, C++, HTML (Vite web app), TypeScript, JavaScript, Python, XML,
C#, Java, Scala, Common Lisp, OCaml, Prolog, Go, Rust, SQL (SQLite), Visual
Basic .NET, Fortran, Pascal, Lua, Haskell, Verilog. C with C++ makes one CMake
project; HTML with TypeScript or JavaScript makes one Vite project (without
HTML, a Node project).

Each language is a folder in `templates/`: `template.toml` (tools, one-time
generator commands such as `dotnet new`, and the text for README.md,
CLAUDE.md and .gitignore), `make.mk` (its Makefile targets) and `files/`
(copied with `{{name}}`, `{{ident}}`, `{{Pascal}}`, ... filled in). Edit
them to change what new workspaces get.

## Tracking another file

Add a `[[file]]` entry to `manifest.toml` with its path in the repo and its
real location on each OS, then run `save`. Add `executable = true` for
scripts. To add a program to the checklist, add a `[[program]]` to
`programs.toml` (its header explains the fields).

## Rebuilding and releasing the binaries

The binaries aren't in git (`bin/` is ignored); they're published as GitHub
Release files. After changing `dotfiles.py`, `dotfiles_setup/` or
`programs.toml`, push, rebuild both, then release:

```
python dotfiles.py build                # Windows -> bin/dotfiles-windows-x64.exe
wsl -d Debian -- python3 dotfiles.py build   # Linux -> bin/dotfiles-linux-x64
python dotfiles.py release              # new release vYYYY.MM.DD with both
```

Build the Linux binary on the *oldest* distro it should run on (Debian
here): it only starts where glibc is at least as new as where it was built.
A binary built on Arch fails on Debian. Debian needs `python3-venv` and
`binutils` for the build.

`build` stores the repo's `origin` URL in the binary (that's what bootstrap
clones) and packs in `programs.toml`. `release` needs `gh`, signed in, and
warns if a binary is older than the code.

`build` uses the PyInstaller installed for the Python running it. If there is
none (as in WSL), it installs one into a separate cache folder
(`~/.cache/dotfiles-build`) instead of your main Python.

## Not tracked, on purpose

- Credentials and keys: `~/.ssh`, `~/.claude/.credentials.json`,
  `~/.claude.json`, `~/.claude-mem/settings.json` (holds API tokens).
- Your git name and email (`~/.config/git/config`, see above).
- Program state and history: `vifminfo.json`, Claude's history, sessions and
  caches; `~/.claude/skills` (synced by claude.ai).
- `vifm/colors`: a clone of github.com/vifm/vifm-colors; `install` clones it.
  Only `catppuccin.vifm`, which vifm-colors lacks, is tracked.
- Arch leftovers replaced by the shared configs: `.vimrc` and
  `~/.config/nvim/coc-settings.json` (Vim + coc, now Neovim + `init.lua`).

## Claude Code hooks

`settings.json` runs these on both OSes:

- `claude/hooks/shell_guard.py`, on every Bash/PowerShell call: blocks
  foreground timeouts over 2 minutes, long or multi-line inline code
  (`-c`, `-e`, `-Command`) and unquoted heredocs (see `CLAUDE.md`); after a
  quoting error it adds a reminder. Tests:
  `python ~/.claude/hooks/test_shell_guard.py` (ends `FAILURES: 0`).
- `claude/hooks/notify.py`, when Claude asks a question or finishes with no
  background task or wake-up pending (one notification per session): a
  silent toast on Windows (`toast.ps1`, skipped while the session's terminal
  is in front), `notify-send` on Linux if installed.

Old `inline_command_guard.py` files in `~/.claude/hooks` are no longer used
and can be deleted.

## Linux notes

The PowerShell profile is installed on Linux too, but its Windows parts
(`nvim.exe`, Chocolatey) only work on Windows. `init.lua` and `vifmrc` work
on both.
