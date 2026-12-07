#!/usr/bin/env bash
set -euo pipefail

source_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
data_root="${XDG_DATA_HOME:-$HOME/.local/share}"
config_root="${XDG_CONFIG_HOME:-$HOME/.config}"
state_root="${XDG_STATE_HOME:-$HOME/.local/state}"
install_root="$data_root/daymark-app"
bin_dir="$HOME/.local/bin"
app_id=io.daymark.Daymark
launcher="$data_root/applications/$app_id.desktop"
autostart="$config_root/autostart/$app_id.desktop"
icon="$data_root/icons/hicolor/scalable/apps/$app_id.svg"
mode="${1:-install}"

case "$mode" in
    uninstall)
        rm -f -- "$bin_dir/daymark" "$launcher" "$autostart" "$icon"
        if [[ -d "$install_root" ]]; then
            find "$install_root" -depth -delete
        fi
        printf 'Daymark removed. User data and settings were preserved.\n'
        exit
        ;;
    install|update) ;;
    *) printf 'Usage: %s [install|update|uninstall]\n' "$0" >&2; exit 2 ;;
esac

python_bin="$(command -v python3)"
"$python_bin" -c 'from PySide6 import QtCore, QtWidgets, QtDBus, QtNetwork' || {
    printf 'Daymark needs the Manjaro pyside6 package or a Python environment with PySide6.\n' >&2
    exit 1
}
if [[ -e "$bin_dir/daymark" ]] && ! head -n 2 "$bin_dir/daymark" | grep -q '^# Managed by Daymark$'; then
    printf 'A different launcher already exists at %s\n' "$bin_dir/daymark" >&2
    exit 1
fi
install -d -- "$install_root/releases" "$bin_dir" "$(dirname "$launcher")" "$(dirname "$icon")"
install -d -m 700 -- "$data_root/daymark" "$config_root/daymark" "$state_root/daymark"
first_install=0
[[ -e "$launcher" ]] || first_install=1
release="$(mktemp -d "$install_root/releases/release.XXXXXXXX")"
chmod 700 "$release"
install -d -- "$release/daymark"
install -m 644 -- "$source_dir"/daymark/*.py "$release/daymark/"
install -m 644 -- "$source_dir/daymark.svg" "$release/daymark.svg"
"$python_bin" -m compileall -q "$release/daymark"
wrapper="$(mktemp "$bin_dir/.daymark.XXXXXXXX")"
printf '#!/usr/bin/env bash\n# Managed by Daymark\ncd -- %q\nexec %q -m daymark "$@"\n' "$release" "$python_bin" > "$wrapper"
chmod 755 "$wrapper"
mv -fT -- "$wrapper" "$bin_dir/daymark"
install -m 644 -- "$source_dir/daymark.svg" "$icon"
desktop_exec="${bin_dir//\\/\\\\}/daymark"
desktop_exec="${desktop_exec//\"/\\\"}"
while IFS= read -r line; do
    case "$line" in
        TryExec=daymark) continue ;;
        Exec=daymark*) printf 'Exec="%s"%s\n' "$desktop_exec" "${line#Exec=daymark}" ;;
        *) printf '%s\n' "$line" ;;
    esac
done < "$source_dir/io.daymark.Daymark.desktop" > "$launcher"
if [[ -e "$autostart" || "$first_install" == 1 && "$mode" == install ]]; then
    install -D -m 644 -- "$launcher" "$autostart"
fi
printf 'Daymark launcher installed at %s\n' "$bin_dir/daymark"
