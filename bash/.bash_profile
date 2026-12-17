#
# ~/.bash_profile
#

[[ -f ~/.bashrc ]] && . ~/.bashrc

# bun
export BUN_INSTALL="$HOME/.bun"
export PATH="$BUN_INSTALL/bin:$PATH"

# uv's PATH helper, if uv is installed (it was missing and broke login)
[[ -f "$HOME/.local/bin/env" ]] && . "$HOME/.local/bin/env"
