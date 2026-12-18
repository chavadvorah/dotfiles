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
python dotfiles.py status    # what differs between the repo and the real files
python dotfiles.py diff      # the differences, line by line
python dotfiles.py save      # copy the real files in and commit them
```

`save -m "message"` sets the commit message; `save --no-commit` only copies.
Running with no command shows `status`.

Don't edit the copies in this repo: `save` overwrites them with the real files.

**Two machines:** `save` copies *this* machine's files in. Before saving on a
machine whose files are older (say Arch after editing on Windows), run
`git pull` and `install` there first, or `save` will bring the old versions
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
4. runs `install` (config files) and then the setup checklist.

It asks once before starting. `bootstrap --dir <folder>` clones elsewhere;
`--repo <url>` clones another repo (the URL is built into the binary).

Afterwards, run commands from the clone:
`~/dotfiles/bin/dotfiles-windows-x64.exe status` (or `python dotfiles.py ...`).

**By hand**, if git is already there: clone the repo and run
`python dotfiles.py install --dry-run`, then `install`.

`install` backs up any file it replaces as `<name>.bak-<date-time>` next to it,
and clones the vifm color schemes if they're missing. Files that already match
are left alone. If the `~/.gitconfig` it replaces has a name and email, they
move into this machine's `~/.config/git/config` (see Git identity below).

Then `install` opens the **setup checklist** (below). `install --no-setup`
skips it.

The Linux binary was built on Arch (glibc 2.42) and won't start on distros
with an older glibc (e.g. Ubuntu 24.04). Use `python3 dotfiles.py install`
there, or rebuild the binary on that machine (below).

## Setup checklist

```
python dotfiles.py setup           # the checklist (needs a terminal)
python dotfiles.py setup --list    # just print what's installed and what's new
python dotfiles.py setup --yes     # install everything checked, no checklist
```

It checks every program in `programs.toml` against its latest release and
shows a checklist, grouped: build tools, editor and shell, code tools, Unix
tools, shell tools (Linux), language toolchains and language servers (for
`new`, below), editor setup (font, Neovim plugins), accounts (git name and
email, SSH key, GitHub and Claude sign-in, Claude plugins) and, on Windows,
system settings (long paths, Explorer, Developer Mode, WSL).

- Missing things start checked, except language toolchains and servers;
  outdated ones are offered, unchecked; things that are fine are shown with a
  ✓ and can't be selected.
- Keys: ↑/↓ or j/k move, space checks, ←/→ or h/l change how a program is
  installed (**build** from the latest git tag, download the **release**, the
  package manager, or another tool such as npm, uv, dotnet, go, rustup, ghcup,
  opam, cs or luarocks), `a`/`n` all/none, Enter runs, q quits.
- Building needs compilers (VS Build Tools, CMake, Rust, Go …); checking a
  build checks its toolchains too, and checking an npm/uv/... install checks
  that tool when it's missing.
- Programs go in `%LOCALAPPDATA%\Programs\dotfiles` (Windows, added to your
  user PATH) or `~/.local/opt/dotfiles` (Linux, linked into `~/.local/bin`).
- Windows settings that need admin are collected and run together after
  one admin prompt.
- Without signing in to GitHub (`gh auth login`), GitHub allows 60 version
  checks an hour; a few `--list` runs use that up and versions then show
  "latest unknown". Signing in lifts the limit.

**Test mode:** set `DOTFILES_HOME` to an empty folder and everything (configs
and programs) goes inside it; package managers, the registry and admin steps
are only printed.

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
  is offered in the setup checklist first; `--no-tools` skips that, `--yes`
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
wsl -- python3 dotfiles.py build        # Linux   -> bin/dotfiles-linux-x64
python dotfiles.py release              # new release vYYYY.MM.DD with both
```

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
- Arch leftovers replaced by the shared configs: `.vimrc` and
  `~/.config/nvim/coc-settings.json` (Vim + coc, now Neovim + `init.lua`).

## Claude Code hook

`claude/hooks/inline_command_guard.py` blocks heredocs and long or
quote-heavy inline shell commands (see `CLAUDE.md`); `settings.json` runs it
for every Bash/PowerShell call on both OSes. Its tests:
`python ~/.claude/hooks/test_inline_command_guard.py` (ends `FAILURES: 0`).

## Linux notes

The PowerShell profile is installed on Linux too, but its Windows parts
(`nvim.exe`, Chocolatey) only work on Windows. `init.lua` and `vifmrc` work
on both.
