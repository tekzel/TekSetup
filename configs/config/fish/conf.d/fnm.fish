# fnm
set FNM_PATH "$HOME/.local/share/fnm"
if test -d "$FNM_PATH"
    fish_add_path "$FNM_PATH"
    if type -q fnm
        fnm env --shell fish | source
    end
end
