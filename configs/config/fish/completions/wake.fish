# Fish completions for wake

function __wake_saved_hosts
    set -l hosts_file "$HOME/.config/wake/hosts"
    if set -q XDG_CONFIG_HOME; and test -n "$XDG_CONFIG_HOME"
        set hosts_file "$XDG_CONFIG_HOME/wake/hosts"
    end
    if test -f "$hosts_file"
        string match -rv '^\s*(#|$)' < "$hosts_file" | while read -l line
            set -l parts (string split -n ' ' -- (string replace -ra '\t+' ' ' -- $line))
            if test (count $parts) -ge 2
                printf "%s\t%s\n" $parts[1] $parts[2]
            end
        end
    end
end

complete -c wake -f
complete -c wake -n "not __fish_seen_subcommand_from --add --remove --list -l" -a "(__wake_saved_hosts)"
complete -c wake -s L -l learn -r -d "Discover an awake host's MAC via ARP and save it"
complete -c wake -l add -r -d "Save a host entry: HOSTNAME MAC [BROADCAST]"
complete -c wake -l remove -r -a "(__wake_saved_hosts)" -d "Remove a saved host entry"
complete -c wake -s l -l list -d "List saved hosts"
complete -c wake -s b -l broadcast -r -d "Override broadcast IP address"
complete -c wake -s p -l port -r -d "UDP port (default: 9)"
complete -c wake -s c -l count -r -d "Number of magic packets per broadcast (default: 3)"
complete -c wake -s n -l dry-run -d "Show what would be sent without transmitting"
complete -c wake -s v -l verbose -d "Show detailed resolution and transmission info"
complete -c wake -s h -l help -d "Show help message"
