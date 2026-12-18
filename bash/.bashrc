#
# ~/.bashrc
#

# If not running interactively, don't do anything
[[ $- != *i* ]] && return

# Enable ble.sh (Bash Line Editor) - must be near the top
[[ -f ~/.local/share/blesh/ble.sh ]] && source ~/.local/share/blesh/ble.sh --noattach

# Function definitions
md() {
    mkdir -p "$1" && cd "$1"
}

please() {
    if [ "$#" -eq 0 ]; then
        sudo $(history -p !!)
    else
        sudo $@
    fi
}

# Aliases
alias ls='ls --color=auto -aho'
alias grep='grep --color=auto'
alias colors='colorscript -e 48'
alias tree='tree -C'
alias vifm='vifm .'
alias :q='cd ~'
# Neovim is the editor (same init.lua as Windows); vim opens it, as in pwsh
command -v nvim >/dev/null && alias vim=nvim

# Environment Variables
export EDITOR=nvim
export VISUAL=nvim
export GALLIUM_DRIVER=d3d12
export LIBVA_DRIVER_NAME=d3d12
export JAVA_HOME="/usr/lib/jvm/default/"
export VCPKG_ROOT="$HOME/dev/vcpkg/"
export PATH="$PATH:$HOME/.dotnet/tools:$JAVA_HOME/bin:$HOME/.yarn/bin:$HOME/node_modules/.bin/:$VCPKG_ROOT"
# ~/.local/bin first: programs `dotfiles setup` installs there (newest from
# upstream) win over older system packages of the same name
[[ ":$PATH:" != *":$HOME/.local/bin:"* ]] && PATH="$HOME/.local/bin:$PATH"

# Language toolchains' own bin folders (installed by `dotfiles setup` / `dotfiles new`)
_toolchain_paths() {
    local d
    for d in "$HOME/.cargo/bin" "$HOME/go/bin" "$HOME/.ghcup/bin" \
             "$HOME/.local/share/coursier/bin" "$HOME/.luarocks/bin"; do
        [[ -d "$d" && ":$PATH:" != *":$d:"* ]] && PATH="$PATH:$d"
    done
    command -v opam >/dev/null && eval "$(opam env --shell=bash 2>/dev/null)"
    command -v luarocks >/dev/null && eval "$(luarocks path --bin 2>/dev/null | grep -v '^export PATH')"
    return 0
}
_toolchain_paths

# dotfiles: runs the dotfiles tool, then picks up toolchain folders it created
# and newly linked programs in this shell
dotfiles() {
    local repo="$DOTFILES_REPO" rc
    # (where `dotfiles install` ran from)
    [[ -z "$repo" ]] && repo=$(head -n1 "${XDG_CONFIG_HOME:-$HOME/.config}/dotfiles/repo" 2>/dev/null)
    repo="${repo:-$HOME/dotfiles}"
    if command -v python3 >/dev/null; then
        DOTFILES_RELOADS_PATH=1 python3 "$repo/dotfiles.py" "$@"
    else
        DOTFILES_RELOADS_PATH=1 "$repo/bin/dotfiles-linux-x64" "$@"
    fi
    rc=$?
    _toolchain_paths
    hash -r
    return $rc
}

# Prompt setup
source "$HOME/.local/bin/git-prompt.sh"
PS1='[\u@\h \W$(__git_ps1 " (%s)")]\$ '
# Same theme file as Windows, installed by the dotfiles repo
eval "$(oh-my-posh init bash --config "$HOME/.config/oh-my-posh/moonlight_custom-catppuccin.omp.json")"

# Autocompletion
if [ -f /usr/share/bash-completion/bash_completion ]; then
    . /usr/share/bash-completion/bash_completion
fi

# Attach ble.sh (must be at the END of .bashrc)
[[ ${BLE_VERSION-} ]] && ble-attach
shopt -s globstar
shopt -s nullglob
