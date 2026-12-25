# This part runs for EVERY shell (even background scripts)
if type -q micro
    set -gx EDITOR micro
end

if test -d "$HOME/.local/bin"
    fish_add_path "$HOME/.local/bin"
end

if status is-interactive
    # Everything in here only runs when you open a terminal window

    if set -q KITTY_INSTALLATION_DIR
        set -gx KITTY_SHELL_INTEGRATION enabled
        source "$KITTY_INSTALLATION_DIR/shell-integration/fish/vendor_conf.d/kitty-shell-integration.fish"
    end

    # 1. Start the prompt
    if type -q starship
        starship init fish | source
    end

    # 2. Your Abbreviations
    abbr -a update 'sudo apt update && sudo apt upgrade -y'
    abbr -a ktconf 'micro ~/.config/kitty/kitty.conf'
    abbr -a ssconf 'micro ~/.config/starship.toml'
    abbr -a fconf  'micro ~/.config/fish/config.fish'

    # 3. Disable the default fish greeting
    set -g fish_greeting ""

    # 4. Replace standard ls with eza + icons when installed
    if type -q eza
        alias ls='eza --icons'
        alias ll='eza -l --icons --header'
        alias la='eza -la --icons'
    end

    if type -q fastfetch
        fastfetch
        echo
    end

    # Weather in Fahrenheit
    #curl -s "wttr.in?0u"
end

if type -q fnm
    fnm env --use-on-cd --shell fish | source
end
