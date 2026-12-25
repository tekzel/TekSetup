function wakelocks --description "List or clear systemd and desktop (KDE Plasma / Cinnamon) sleep/idle inhibitors"
    argparse 'c/clear' 'h/help' -- $argv
    or return 1

    if set -ql _flag_help
        echo "Usage: wakelocks [-c|--clear] [-h|--help]"
        echo "  -c, --clear   Restart desktop portal/power services to clear stale inhibitions"
        echo "  -h, --help    Show this help message"
        return 0
    end

    set -l has_kde (busctl --user call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus NameHasOwner s org.kde.Solid.PowerManagement.PolicyAgent 2>/dev/null)
    set -l has_gnome (busctl --user call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus NameHasOwner s org.gnome.SessionManager 2>/dev/null)

    if set -ql _flag_clear
        if string match -q '*true*' -- $has_kde
            echo "Restarting plasma-xdg-desktop-portal-kde.service..."
            systemctl --user restart plasma-xdg-desktop-portal-kde.service
            sleep 0.5

            set -l remaining (busctl --user call org.kde.Solid.PowerManagement.PolicyAgent \
                /org/kde/Solid/PowerManagement/PolicyAgent \
                org.kde.Solid.PowerManagement.PolicyAgent \
                ListInhibitions 2>/dev/null)
            if not string match -rq '^a[({]ss[)}] 0$' -- $remaining
                echo "Inhibitions still present; restarting plasma-powerdevil.service..."
                systemctl --user restart plasma-powerdevil.service
                for _ in (seq 15)
                    set has_kde (busctl --user call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus NameHasOwner s org.kde.Solid.PowerManagement.PolicyAgent 2>/dev/null)
                    if string match -q '*true*' -- $has_kde
                        break
                    end
                    sleep 0.2
                end
            end
            echo ""
        else if string match -q '*true*' -- $has_gnome
            set -l restarted 0
            for svc in xdg-desktop-portal-xapp.service xdg-desktop-portal-gtk.service
                if systemctl --user is-active --quiet $svc 2>/dev/null
                    echo "Restarting $svc..."
                    systemctl --user restart $svc
                    set restarted 1
                end
            end
            if test $restarted -eq 0
                echo "No active Cinnamon portal backend found to restart."
            else
                sleep 0.5
            end
            echo ""
        else
            echo "No supported desktop session manager detected on D-Bus; nothing to clear."
            echo ""
        end
    end

    echo "=== Systemd inhibitors (only MODE=block on sleep/idle prevents sleep) ==="
    systemd-inhibit --list --no-pager

    set -l found_de 0

    # KDE Plasma (PowerDevil)
    if string match -q '*true*' -- $has_kde
        set found_de 1
        echo ""
        echo "=== KDE Plasma / PowerDevil inhibitors ==="

        set -l sleep_blocked (busctl --user call org.kde.Solid.PowerManagement.PolicyAgent \
            /org/kde/Solid/PowerManagement/PolicyAgent \
            org.kde.Solid.PowerManagement.PolicyAgent \
            HasInhibition u 1 2>/dev/null | string match -rq 'true'; and echo yes; or echo no)
        set -l screen_blocked (busctl --user call org.kde.Solid.PowerManagement.PolicyAgent \
            /org/kde/Solid/PowerManagement/PolicyAgent \
            org.kde.Solid.PowerManagement.PolicyAgent \
            HasInhibition u 4 2>/dev/null | string match -rq 'true'; and echo yes; or echo no)
        echo "Sleep inhibited: $sleep_blocked  |  Screen/idle inhibited: $screen_blocked"

        busctl --user --json=short call org.kde.Solid.PowerManagement.PolicyAgent \
            /org/kde/Solid/PowerManagement/PolicyAgent \
            org.kde.Solid.PowerManagement.PolicyAgent \
            ListInhibitions 2>/dev/null | python3 -c '
import json, sys
raw = sys.stdin.read().strip()
if not raw:
    print("None")
    sys.exit(0)
data = json.loads(raw).get("data", [])
items = data[0] if data else []
if isinstance(items, dict):
    items = list(items.items())
if not items:
    print("None")
else:
    for app, reason in items:
        print(f"app={app!r}  reason={reason!r}")
'
    end

    # Cinnamon / GNOME SessionManager
    if string match -q '*true*' -- $has_gnome
        set found_de 1
        echo ""
        echo "=== Cinnamon / Session inhibitors ==="
        set -l paths (gdbus call --session \
            --dest org.gnome.SessionManager \
            --object-path /org/gnome/SessionManager \
            --method org.gnome.SessionManager.GetInhibitors \
            | string match -ra '/org/gnome/SessionManager/Inhibitor\d+')

        if test (count $paths) -eq 0
            echo "None"
        else
            for p in $paths
                set -l app (gdbus call --session --dest org.gnome.SessionManager --object-path $p --method org.gnome.SessionManager.Inhibitor.GetAppId)
                set -l why (gdbus call --session --dest org.gnome.SessionManager --object-path $p --method org.gnome.SessionManager.Inhibitor.GetReason)
                set -l flags (gdbus call --session --dest org.gnome.SessionManager --object-path $p --method org.gnome.SessionManager.Inhibitor.GetFlags)
                echo "$p  app=$app  reason=$why  flags=$flags"
            end
        end
    end

    if test $found_de -eq 0
        echo ""
        echo "=== Desktop session inhibitors ==="
        echo "No supported session manager detected on D-Bus (checked KDE Plasma PowerDevil and Cinnamon/GNOME SessionManager)."
    end
end
