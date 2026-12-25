function xkonsole
    env QT_QPA_PLATFORM=xcb konsole --separate $argv &>/dev/null & 
    disown
end
