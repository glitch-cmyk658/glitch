#!/bin/bash
# Nyxuri multi-app scratchpad toggle
# Controls floating scratchpad lifecycle for Ghostty/Kitty, Mission Center, Nautilus, and custom apps.

# shellcheck disable=SC2317
set -uo pipefail

TARGET_APP="${1:-ghostty}"

# ── Serialization Lock ──────────────────────────────────────────────
LOCK_NAME=$(printf '%s' "$TARGET_APP" | tr -c 'a-zA-Z0-9_' '_')
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/nyxuri-${UID}-scratch-${LOCK_NAME}.lock"
flock -n 9 || exit 0

case "$TARGET_APP" in
    kitty|ghostty|terminal|Kitty|Terminal|Ghostty)
        TMUX_SESSION="scratch"
        # 默认用 Ghostty；显式传 kitty 时仍走旧的 kitty 后备。
        TERM_BIN="ghostty"
        case "$TARGET_APP" in
            kitty|Kitty) TERM_BIN="kitty" ;;
        esac
        # Ghostty 的 class 必须带点（GTK GApplication ID 校验），niri 窗口规则同步匹配两者
        if [ "$TERM_BIN" = "ghostty" ]; then
            APP_ID="com.glitch.ghostty.scratchpad"
            LEGACY_ID="scratchpad"
        else
            APP_ID="scratchpad"
            LEGACY_ID=""
        fi

        ACTIVE_WS=$(niri msg -j workspaces 2>/dev/null \
            | jq -r '(.[] | select(.is_focused == true) | .id) // (.[] | select(.is_active == true) | .id)' \
            | head -n1)

        read -r win_id win_ws < <(niri msg -j windows 2>/dev/null \
            | jq -r --arg id "$APP_ID" --arg legacy "$LEGACY_ID" \
                '.[] | select(.app_id == $id or ($legacy != "" and .app_id == $legacy)) | "\(.id) \(.workspace_id)"' \
            | head -n1)

        spawn_scratch() {
            local -a term_cmd
            if [ "$TERM_BIN" = "kitty" ]; then
                term_cmd=(kitty --app-id "$APP_ID" --title "Scratchpad")
            else
                term_cmd=(ghostty --gtk-single-instance=false --class="$APP_ID" --title=Scratchpad)
            fi
            if command -v tmux >/dev/null 2>&1; then
                if [ "$TERM_BIN" = "kitty" ]; then
                    niri msg action spawn -- "${term_cmd[@]}" \
                        tmux new-session -A -D -s "$TMUX_SESSION" \
                        "fish -C 'function fish_greeting; end' -C 'set -g fish_history scratchpad'" \
                        \; set-option status off \
                        \; set-option mouse on \
                        \; set-option history-limit 50000
                else
                    niri msg action spawn -- "${term_cmd[@]}" \
                        -e tmux new-session -A -D -s "$TMUX_SESSION" \
                        "fish -C 'function fish_greeting; end' -C 'set -g fish_history scratchpad'" \
                        \; set-option status off \
                        \; set-option mouse on \
                        \; set-option history-limit 50000
                fi
            else
                niri msg action spawn -- "${term_cmd[@]}"
            fi
        }

        if [ -z "${win_id:-}" ]; then
            spawn_scratch
        elif [ -n "$ACTIVE_WS" ] && [ -n "${win_ws:-}" ] && [ "$win_ws" != "$ACTIVE_WS" ]; then
            # Relocate from other workspace to current active workspace
            niri msg action close-window --id "$win_id"
            sleep 0.05
            spawn_scratch
        else
            # On current workspace -> toggle off
            niri msg action close-window --id "$win_id"
        fi
        ;;

    missioncenter|monitor|"mission center"|"Mission Center"|MissionCenter)
        APP_ID="io.missioncenter.MissionCenter"

        ACTIVE_WS=$(niri msg -j workspaces 2>/dev/null \
            | jq -r '(.[] | select(.is_focused == true) | .id) // (.[] | select(.is_active == true) | .id)' \
            | head -n1)

        read -r win_id win_ws < <(niri msg -j windows 2>/dev/null \
            | jq -r --arg id "$APP_ID" \
                '.[] | select(.app_id == $id) | "\(.id) \(.workspace_id)"' \
            | head -n1)

        if [ -z "${win_id:-}" ]; then
            if command -v missioncenter >/dev/null 2>&1; then
                niri msg action spawn -- missioncenter
            elif command -v flatpak >/dev/null 2>&1 && flatpak info io.missioncenter.MissionCenter >/dev/null 2>&1; then
                niri msg action spawn -- flatpak run io.missioncenter.MissionCenter
            fi
        elif [ -n "$ACTIVE_WS" ] && [ -n "${win_ws:-}" ] && [ "$win_ws" != "$ACTIVE_WS" ]; then
            niri msg action focus-window --id "$win_id"
        else
            niri msg action close-window --id "$win_id"
        fi
        ;;

    nautilus|files|Nautilus|Files)
        APP_ID="org.gnome.Nautilus"

        ACTIVE_WS=$(niri msg -j workspaces 2>/dev/null \
            | jq -r '(.[] | select(.is_focused == true) | .id) // (.[] | select(.is_active == true) | .id)' \
            | head -n1)

        read -r win_id win_ws < <(niri msg -j windows 2>/dev/null \
            | jq -r --arg id "$APP_ID" \
                '.[] | select(.app_id == $id) | "\(.id) \(.workspace_id)"' \
            | head -n1)

        if [ -z "${win_id:-}" ]; then
            niri msg action spawn -- nautilus --new-window
        elif [ -n "$ACTIVE_WS" ] && [ -n "${win_ws:-}" ] && [ "$win_ws" != "$ACTIVE_WS" ]; then
            niri msg action focus-window --id "$win_id"
        else
            niri msg action close-window --id "$win_id"
        fi
        ;;

    wallpaper|wallpapers|"wallpaper-picker"|WallpaperPicker|*wallpaper-picker.py)
        if [ -f "$HOME/.config/noctalia/tools/wallpaper-picker.py" ]; then
            niri msg action spawn -- "$HOME/.config/noctalia/tools/wallpaper-picker.py"
        elif [ -f "$(dirname "${BASH_SOURCE[0]}")/../../noctalia/tools/wallpaper-picker.py" ]; then
            niri msg action spawn -- "$(dirname "${BASH_SOURCE[0]}")/../../noctalia/tools/wallpaper-picker.py"
        else
            niri msg action spawn -- wallpaper-picker.py
        fi
        ;;

    clean|clean-cache.py|\~/.config/fish/clean-cache.py|"$HOME/.config/fish/clean-cache.py")
        # Older preserved Orbit menus still carry the former script path.
        niri msg action spawn -- ghostty --gtk-single-instance=false --class=com.glitch.ghostty.scratchpad -e nyxuri clean
        ;;

    translate|translate-settings|Translate)
        # Settings TUI in the floating scratchpad terminal; the popup itself is Alt+E.
        niri msg action spawn -- ghostty --gtk-single-instance=false --class=com.glitch.ghostty.scratchpad --title=Translate \
            -e "$HOME/.config/noctalia/tools/orbit-translate.py" --settings
        ;;

    *)
        # Custom command or script execution
        if [[ "$TARGET_APP" =~ ^~.* ]]; then
            TARGET_APP="${TARGET_APP/#\~/$HOME}"
        fi
        if [ -x "$TARGET_APP" ] || command -v "$TARGET_APP" >/dev/null 2>&1; then
            niri msg action spawn -- "$TARGET_APP"
        else
            # No shell-string execution: menu cmds are data, not commands to
            # interpret. Wrap anything fancier in a script and point cmd at it.
            printf 'niri-scratch-toggle: refusing to run "%s" as a shell command\n' "$TARGET_APP" >&2
        fi
        ;;
esac
