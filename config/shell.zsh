# Rex interactive shell. Keep the original history and directory database.
typeset -g REX_SHELL_DIR="$HOME/.local/share/rex-shell"
path=(${path:#$HOME/.config/kaku/zsh/bin})
if [[ -d /Applications/Kaku.app/Contents/MacOS ]]; then
    k() { /Applications/Kaku.app/Contents/MacOS/k "$@" }
    kaku() { /Applications/Kaku.app/Contents/MacOS/kaku "$@" }
fi
eval "$(starship init zsh)"
# Enable color output for ls
export CLICOLOR=1
export LSCOLORS="gxfxcxdxbxegedabagacad"

# Smart History Configuration
HISTSIZE="${HISTSIZE:-50000}"
SAVEHIST="${SAVEHIST:-50000}"
if [[ -z "${HISTFILE:-}" ]]; then
    HISTFILE="${ZDOTDIR:-$HOME}/.zsh_history"
fi
setopt HIST_IGNORE_ALL_DUPS      # Remove older duplicate when new entry is added
setopt HIST_FIND_NO_DUPS         # Do not display duplicates when searching history
setopt HIST_REDUCE_BLANKS        # Remove blank lines from history
setopt HIST_IGNORE_SPACE         # Skip commands that start with a space
setopt SHARE_HISTORY             # Share history between all sessions
setopt APPEND_HISTORY            # Append history to the history file (no overwriting)
setopt INC_APPEND_HISTORY        # Write each command to history file immediately
setopt EXTENDED_HISTORY          # Include timestamps in saved history

# Set default Zsh options
setopt interactive_comments

# Rex only. Use "command codex" to run with the standard Codex settings.
alias codex='codex --sandbox danger-full-access --ask-for-approval never'
bindkey -e

# Prefix history search on Up/Down (e.g. type "curl" then press Up)
# This is shell behavior, not terminal behavior, so Kaku configures it here.
# Skip if an external history navigator (atuin, mcfly, etc.) already owns the
# Up key. After "bindkey -e" the emacs default for ^[[A is "up-line-or-history";
# any other value means a third-party tool has already claimed it.
if [[ "$(bindkey -M emacs '^[[A' 2>/dev/null)" == *"up-line-or-history"* ]]; then
    autoload -U up-line-or-beginning-search down-line-or-beginning-search
    zle -N up-line-or-beginning-search
    zle -N down-line-or-beginning-search
    zmodload zsh/terminfo 2>/dev/null || true
    for _rex_keymap in emacs viins; do
        [[ -n "${terminfo[kcuu1]:-}" ]] && bindkey -M "$_rex_keymap" "${terminfo[kcuu1]}" up-line-or-beginning-search
        [[ -n "${terminfo[kcud1]:-}" ]] && bindkey -M "$_rex_keymap" "${terminfo[kcud1]}" down-line-or-beginning-search
        bindkey -M "$_rex_keymap" '^[[A' up-line-or-beginning-search
        bindkey -M "$_rex_keymap" '^[[B' down-line-or-beginning-search
        bindkey -M "$_rex_keymap" '^[OA' up-line-or-beginning-search
        bindkey -M "$_rex_keymap" '^[OB' down-line-or-beginning-search
    done
    unset _rex_keymap
fi
bindkey '^H' backward-delete-char
bindkey '^[[3~' delete-char
# Cmd+Backspace sends ^U via the default Kaku key binding. zsh emacs mode
# defaults ^U to kill-whole-line, which also deletes text after the cursor;
# backward-kill-line matches macOS/readline delete-to-line-start behavior.
bindkey '^U' backward-kill-line
bindkey '^G' send-break

# Directory Navigation Options
setopt auto_cd
setopt auto_pushd
setopt pushd_ignore_dups
setopt pushdminus

# Only enhance bare, interactive ls. Preserve native flags and piped output.
if (( $+commands[eza] )); then
    unalias ls 2>/dev/null
    function ls {
        if (( $# == 0 )) && [[ -t 1 ]]; then
            eza --icons=auto --group-directories-first
        else
            command ls "$@"
        fi
    }
    alias ll='eza -l --git --icons=auto --group-directories-first'
    alias la='eza -la --git --icons=auto --group-directories-first'
    alias lt='eza --tree --level=2 --icons=auto --group-directories-first'
else
    alias ll='ls -lhF'
    alias la='ls -lAhF'
fi
alias l='ls -CF'     # Compact list

# Search Linux commands by name or by their cached Chinese descriptions.
cheat() {
    local pages="$HOME/Library/Caches/tlrc/pages.zh" choice
    choice=$(
        tldr -p linux --list |
        awk '
            FILENAME == "-" { print $0, desc[$0]; next }
            /^> / && !/更多信息/ {
                name = FILENAME
                sub(/^.*\//, "", name)
                sub(/\.md$/, "", name)
                desc[name] = desc[name] substr($0, 3)
            }
        ' "$pages"/{common,linux}/*.md(N) - |
        fzf --query "$*" --prompt 'Linux > ' --preview-window 'right,55%,wrap' \
            --preview 'tldr --offline -p linux --color always -- {1}'
    ) || return
    tldr -p linux -- "${choice%% *}"
}

# Directory Navigation
alias ...='../..'
alias ....='../../..'
alias .....='../../../..'
alias ......='../../../../..'

alias md='mkdir -p'
alias rd=rmdir

# Grep Colors
alias grep='grep --color=auto'
alias egrep='grep -E --color=auto'
alias fgrep='grep -F --color=auto'

# Common Git Aliases (The Essentials)
alias g='git'
alias ga='git add'
alias gaa='git add --all'
alias gb='git branch'
alias gbd='git branch -d'
alias gc='git commit -v'
alias gcmsg='git commit -m'
alias gco='git checkout'
alias gcb='git checkout -b'
alias gd='git diff'
alias gds='git diff --staged'
alias gf='git fetch'
alias gl='git pull'
alias gp='git push'
alias gst='git status'
alias gss='git status -s'
alias glo='git log --oneline --decorate'
alias glg='git log --stat'
alias glgp='git log --stat -p'

# yazi launcher - cd into the directory yazi is in when you exit.
'y'() {
    emulate -L zsh
    setopt local_options no_sh_word_split

    local yazi_cmd="$commands[yazi]"
    if [[ ! -x "$yazi_cmd" ]]; then
        yazi_cmd="$(command -v yazi 2>/dev/null || true)"
    fi

    if [[ -z "$yazi_cmd" ]]; then
        echo "yazi not found. Install it with: brew install yazi"
        return 127
    fi

    local tmp cwd
    tmp="$(mktemp -t 'yazi-cwd.XXXXXX')"
    "$yazi_cmd" "$@" --cwd-file="$tmp"
    if cwd="$(command cat -- "$tmp")" && [[ -n "$cwd" && "$cwd" != "$PWD" ]]; then
        builtin cd -- "$cwd"
    fi
    rm -f -- "$tmp"
}

# Load Plugins (Performance Optimized)

# Load zsh-completions into fpath before compinit.
# If the user already added this path, do not duplicate it.
if [[ -d "$REX_SHELL_DIR/plugins/zsh-completions/src" ]] && (( ${fpath[(Ie)$REX_SHELL_DIR/plugins/zsh-completions/src]} == 0 )); then
    fpath=("$REX_SHELL_DIR/plugins/zsh-completions/src" $fpath)
fi

# Optimized compinit:
# - If completion system is already initialized by user config/plugin manager, skip.
# - Otherwise use cache and only rebuild when needed.
autoload -Uz compinit
# The (#q...) age test needs EXTENDED_GLOB; without it the test is always
# true and every shell rebuilds. Scope the option so it does not leak.
_rex_zcompdump_stale() {
    setopt local_options extended_glob
    [[ -n "${ZDOTDIR:-$HOME}/.zcompdump"(#qN.mh+24) ]]
}
if ! (( ${+functions[_main_complete]} )) || ! (( ${+_comps} )); then
    if _rex_zcompdump_stale; then
        # Recheck after 24 hours. An unchanged dump keeps its old mtime,
        # so mark a successful check to use the cache in the next shell.
        compinit && touch "${ZDOTDIR:-$HOME}/.zcompdump"
    else
        # Load from cache (much faster)
        compinit -C
    fi
fi

_rex_has_jump_provider() {
    (( ${+functions[z]} ))         || (( ${+functions[zshz]} ))         || (( ${+functions[__zoxide_z]} ))         || (( ${+functions[_zoxide_z]} ))
}

# Load zsh-z (smart directory jumping) if not already provided by user config.
if [[ -f "$REX_SHELL_DIR/plugins/zsh-z/zsh-z.plugin.zsh" ]] && ! _rex_has_jump_provider; then
    # Default to smart case matching so `z kaku` prefers `Kaku` over lowercase
    # path entries. Users can still override this in their own shell config.
    : "${ZSHZ_CASE:=smart}"
    export ZSHZ_CASE
    source "$REX_SHELL_DIR/plugins/zsh-z/zsh-z.plugin.zsh"
fi
unset -f _rex_has_jump_provider 2>/dev/null

# cd + Tab falls back to zsh-z frecency history when filesystem completion
# has no match. Delegate ranking to zshz --complete so behavior stays aligned
# with the plugin (frecency ordering, smart-case, future plugin changes).
if (( ${+functions[zshz]} )); then
    _rex_cd_history_complete() {
        emulate -L zsh
        setopt extended_glob no_sh_word_split

        _cd
        local ret=$?
        local nmatches="${compstate[nmatches]:-0}"
        if (( nmatches > 0 )); then
            return $ret
        fi

        local token="${PREFIX:-}"
        [[ -n "$token" ]] || return $ret
        [[ "$token" != -* ]] || return $ret

        (( ${+functions[zshz]} )) || return $ret

        local -a matches
        local match
        while IFS= read -r match; do
            [[ -n "$match" ]] || continue
            matches+=("$match")
        done < <(zshz --complete -- "$token" 2>/dev/null)

        (( ${#matches[@]} )) || return $ret

        compadd -Q -U -X "zsh-z history dirs" -- "${matches[@]}"
        return 0
    }

    if (( ${+functions[compdef]} )); then
        compdef _rex_cd_history_complete cd
    fi
fi

# Detect if any autosuggest system is already active (e.g., Kiro CLI, Fig, etc.)
# These systems wrap zle widgets with names containing "autosuggest", which would
# conflict with zsh-autosuggestions and cause FUNCNEST recursion errors.
_rex_has_autosuggest_system() {
    local w
    for w in ${(k)widgets}; do
        case "${w:l}" in
            autosuggest-*) continue ;;  # zsh-autosuggestions' own widgets
            *autosuggest*) return 0 ;;  # third-party (Kiro CLI, Fig, etc.)
        esac
    done
    return 1
}

typeset -g _rex_autosuggest_cli_provider=""
typeset -g _rex_external_autosuggest_provider=0

if _rex_has_autosuggest_system; then
    _rex_external_autosuggest_provider=1
fi

# Load zsh-autosuggestions only if:
# 1. User config has not loaded it yet (_zsh_autosuggest_start not defined)
# 2. No other autosuggest system is active (to avoid widget wrapping conflicts)
if ! (( ${+functions[_zsh_autosuggest_start]} )) && [[ "${_rex_external_autosuggest_provider:-0}" != "1" ]] && [[ -f "$REX_SHELL_DIR/plugins/zsh-autosuggestions/zsh-autosuggestions.zsh" ]]; then
    source "$REX_SHELL_DIR/plugins/zsh-autosuggestions/zsh-autosuggestions.zsh"
fi
unset -f _rex_has_autosuggest_system 2>/dev/null

# Smart Tab behavior:
# - Use completion while typing arguments/path-like tokens
# - When Kaku sets KAKU_TAB_ACCEPT_SUGGEST_FIRST=1, accept a visible
#   autosuggestion before falling back to completion
# - Without KAKU_TAB_ACCEPT_SUGGEST_FIRST, prefer completion so Tab reveals
#   candidates instead of accepting recent-history suggestions
# Enable smart Tab in Rex.
if [[ -z "${KAKU_SMART_TAB_DISABLE:-}" ]]; then
    _rex_tab_widget() {
        emulate -L zsh

        local has_suggestion=0
        local prefer_suggestion_first=0

        if [[ "${KAKU_TAB_ACCEPT_SUGGEST_FIRST:-0}" == "1" ]]; then
            prefer_suggestion_first=1
        fi

        # When Kaku defers autosuggestions to an external provider, keep Tab
        # as completion-only to avoid widget recursion.
        if [[ "${_rex_external_autosuggest_provider:-0}" != "1" ]] && (( ${+widgets[autosuggest-accept]} )) && [[ -n "${POSTDISPLAY:-}" ]]; then
            has_suggestion=1
        fi

        # Use completion while typing arguments (e.g. 'vim READ<Tab>')
        # and for path-like command tokens ('./scr<Tab>').
        local lbuf="${LBUFFER}"
        local trimmed="${lbuf#${lbuf%%[![:space:]]*}}"
        local current_token="${lbuf##*[[:space:]]}"

        if [[ -z "$trimmed" || "$trimmed" == *[[:space:]]* || "$current_token" == */* ]]; then
            zle expand-or-complete
            return
        fi

        if (( has_suggestion )) && (( prefer_suggestion_first )); then
            zle autosuggest-accept
        else
            zle expand-or-complete
        fi
    }
    zle -N _rex_tab_widget
    bindkey '^I' _rex_tab_widget
fi

# Load fzf shortcuts without replacing Rex's Tab completion.
if [[ -r /opt/homebrew/opt/fzf/shell/key-bindings.zsh ]]; then
    source /opt/homebrew/opt/fzf/shell/key-bindings.zsh
fi

# Defer fast-syntax-highlighting to first prompt (~40ms saved at startup)
# This plugin must be loaded LAST, and we delay it for faster shell startup.
# If user config already loaded it, skip to avoid overriding user settings.
if ! (( ${+functions[_zsh_highlight]} )) && [[ -f "$REX_SHELL_DIR/plugins/fast-syntax-highlighting/fast-syntax-highlighting.plugin.zsh" ]]; then
    # Defer loading until first prompt display
    fast_syntax_highlighting_defer() {
        source "$REX_SHELL_DIR/plugins/fast-syntax-highlighting/fast-syntax-highlighting.plugin.zsh"

        # Override comment color: fsh default (fg=8) is invisible on dark backgrounds.
        typeset -gA FAST_HIGHLIGHT_STYLES
        FAST_HIGHLIGHT_STYLES[comment]='fg=249'

        # Drop the underline on existing-directory paths: fsh default for
        # path-to-dir is fg=magenta,underline, and that underline stacks with
        # Kaku's hyperlink hover underline into a confusing double line. Keep
        # the magenta color so a valid directory still reads as a path.
        FAST_HIGHLIGHT_STYLES[path-to-dir]='fg=magenta'

        # Remove this hook after first run
        precmd_functions=("${precmd_functions[@]:#fast_syntax_highlighting_defer}")
    }

    # Hook into precmd (runs before prompt is displayed)
    precmd_functions+=(fast_syntax_highlighting_defer)
fi
