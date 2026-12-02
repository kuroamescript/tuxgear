#!/usr/bin/env bash
# TuxGear installer. Asks before every sudo action and before writing the autostart file or the menu entry.
#   ./install.sh               install or update
#   ./install.sh --uninstall   remove what the installer set up
#   ./install.sh --help        show usage
set -euo pipefail

SOURCE=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
VENV="$HOME/.local/share/tuxgear"
LINK="$HOME/.local/bin/tuxgear"
BIN=""  # set by install_package when $LINK stays another program's
RULE_SRC="$SOURCE/packaging/70-tuxgear.rules"
RULE_DST="/etc/udev/rules.d/70-tuxgear.rules"
AUTOSTART="${XDG_CONFIG_HOME:-$HOME/.config}/autostart/tuxgear.desktop"
MENU_SRC="$SOURCE/packaging/tuxgear.desktop"
MENU="${XDG_DATA_HOME:-$HOME/.local/share}/applications/tuxgear.desktop"
SETTINGS="${XDG_CONFIG_HOME:-$HOME/.config}/tuxgear"
SOUND_CONF="${XDG_CONFIG_HOME:-$HOME/.config}/pipewire/pipewire.conf.d/61-tuxgear-sound.conf"

usage() {
    cat <<'EOF'
Usage: ./install.sh [--uninstall | --help]
  (no argument)  install or update TuxGear
  --uninstall    remove what the installer set up
  -h, --help     show this help
EOF
}
have() { command -v "$1" >/dev/null 2>&1; }
ask() { local a; read -r -p "$1 [y/N] " a || a=n; [[ $a == [yY]* ]]; }
RELOAD_CMDS="sudo udevadm control --reload, sudo udevadm trigger --subsystem-match=hidraw"
reload_udev() { sudo udevadm control --reload && sudo udevadm trigger --subsystem-match=hidraw; }
# The link install_package makes; another tuxgear there belongs to pipx or the user.
our_link() { [[ -L $LINK && $(readlink -- "$LINK") == "$VENV/bin/tuxgear" ]]; }

uninstall() {
    echo "Quit TuxGear first (Quit in its tray menu): while it runs, it can write the sound setup again."
    if have pipx && pipx list --short 2>/dev/null | grep '^tuxgear ' >/dev/null; then
        ask "Remove the pipx install of tuxgear?" && pipx uninstall tuxgear
    fi
    if [[ -d $VENV ]]; then
        local what="the virtual environment $VENV"
        if our_link; then
            what+=" and the link $LINK"
        fi
        if ask "Remove $what?"; then
            rm -rf "$VENV"
            if our_link; then
                rm -f "$LINK"
            fi
        fi
    elif our_link && ask "Remove the link $LINK? Its virtual environment $VENV is gone."; then
        rm -f "$LINK"
    fi
    if [[ -f $RULE_DST ]]; then
        echo "Will run: sudo rm -f $RULE_DST, then $RELOAD_CMDS"
        ask "Remove the udev rule (needs sudo)?" && { sudo rm -f "$RULE_DST"; reload_udev; }
    fi
    if [[ -f $AUTOSTART ]]; then
        ask "Remove the autostart file $AUTOSTART?" && rm -f "$AUTOSTART"
    fi
    if [[ -f $MENU ]]; then
        ask "Remove the application menu entry $MENU?" && rm -f "$MENU"
    fi
    if [[ -f $SOUND_CONF ]] && ask "Remove the sound setup $SOUND_CONF?"; then
        rm -f "$SOUND_CONF"
        echo "The surround and equalizer outputs stay until PipeWire restarts. Log out and in again, or run:"
        echo "  systemctl --user restart pipewire pipewire-pulse wireplumber   (the sound stops for a moment)"
    fi
    echo "Done. Access that was already granted stays until you replug the device or log in again."
    echo "Your settings in $SETTINGS stay. Delete that folder by hand if you no longer need them."
}

install_package() {
    if have pipx; then
        pipx install --force "$SOURCE[tray]"
    else
        echo "pipx not found; using a virtual environment in $VENV"
        python3 -m venv "$VENV"
        "$VENV/bin/pip" install "$SOURCE[tray]"
        mkdir -p "$HOME/.local/bin"
        if [[ ! -e $LINK && ! -L $LINK ]] || our_link || ask "Replace $LINK, which is not TuxGear's link, with a link to $VENV/bin/tuxgear?"; then
            ln -sfn "$VENV/bin/tuxgear" "$LINK"
        else
            BIN="$VENV/bin/tuxgear"  # autostart and the menu entry must not start the other program
            echo "Kept $LINK. Start TuxGear with $BIN."
        fi
    fi
}

if (( $# > 1 )); then
    usage >&2
    exit 2
fi
case "${1:-}" in
    -h | --help) usage; exit 0 ;;
    "" | --uninstall) ;;
    *) usage >&2; exit 2 ;;
esac
if (( EUID == 0 )); then
    echo "error: run ./install.sh as your normal user, not as root or with sudo. It installs TuxGear for that user and asks before each step that needs sudo." >&2
    exit 1
fi
if [[ ${1:-} == --uninstall ]]; then
    uninstall
    exit 0
fi

have python3 || { echo "error: python3 is required" >&2; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "error: Python 3.11 or newer is required" >&2; exit 1; }

install_package

echo
echo "udev rule: gives your user read and write access (needed to send the battery query) to the hidraw nodes of the supported Logitech devices, without root. It contains:"
cat "$RULE_SRC"
echo "Will run: sudo install -m 644 $RULE_SRC $RULE_DST, then $RELOAD_CMDS"
if ask "Install the udev rule (needs sudo)?"; then
    sudo install -m 644 "$RULE_SRC" "$RULE_DST"
    reload_udev
fi

# Absolute path: ~/.local/bin is often not on the PATH of the login session.
BIN=${BIN:-$(command -v tuxgear || echo "$LINK")}

# Inside a quoted Exec argument these characters would need Desktop Entry escaping; refuse instead.
if [[ $BIN == *[\"\`\$\\%[:cntrl:]]* ]]; then
    echo
    echo "Skipping autostart and the menu entry: the path $BIN contains a character (\" \` \$ \\ % or a control character) that cannot be written safely into a .desktop file."
else
    echo
    echo "Autostart: will write $AUTOSTART with Exec=\"$BIN\" tray"
    if ask "Start the tray icon at login?"; then
        mkdir -p "$(dirname "$AUTOSTART")"
        printf '[Desktop Entry]\nType=Application\nName=TuxGear\nComment=Battery levels of Logitech devices\nExec="%s" tray\nTerminal=false\n' "$BIN" > "$AUTOSTART"
    fi

    echo
    echo "Menu entry: will write $MENU (from $MENU_SRC) with Exec=\"$BIN\" app"
    if ask "Add TuxGear to the application menu (opens the window)?"; then
        mkdir -p "$(dirname "$MENU")"
        while IFS= read -r line; do
            [[ $line == Exec=* ]] && line="Exec=\"$BIN\" app"
            printf '%s\n' "$line"
        done < "$MENU_SRC" > "$MENU"
    fi
fi

echo
echo "TuxGear is installed. Run: tuxgear   (make sure ~/.local/bin is in your PATH)"
echo "If a TuxGear tray from an older version is still running, quit it from its menu and start it again."
