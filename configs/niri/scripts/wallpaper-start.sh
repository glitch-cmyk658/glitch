#!/bin/sh
# 登录时恢复 Mod+W 壁纸选择器上次选的壁纸后端：
#   dragon（默认，模式文件缺失也算 dragon）= 无缝壁纸版（background 层 + backdrop，不可交互）
#   dragon-interactive = 交互版（bottom 层，桌面能点地球/拖/搜索）
#   off = 静态图 / mpvpaper 视频壁纸（由 Noctalia / 插件自己恢复）
set -u

state_root="${XDG_STATE_HOME:-$HOME/.local/state}"
mode="dragon"
if [ -r "$state_root/nyxuri/wallpaper-mode" ]; then
    mode=$(tr -d '[:space:]' < "$state_root/nyxuri/wallpaper-mode" 2>/dev/null || true)
fi

if [ "$mode" = "off" ]; then
    exit 0
fi

layer="background"
if [ "$mode" = "dragon-interactive" ]; then
    layer="bottom"
fi

if [ -x "$HOME/bin/dragon-web-wallpaper" ]; then
    # 无缝版在 background 层，要和 Noctalia 静态壁纸抢同层叠放顺序（后创建的在上面）；
    # 等 Noctalia 的壁纸层出现后再起 Dragon，避免登录竞态把它压在下面（最多等 5 秒）。
    if [ "$layer" = "background" ] && command -v niri >/dev/null 2>&1; then
        tries=0
        while [ "$tries" -lt 50 ]; do
            layers=$(niri msg layers 2>/dev/null) || break
            case "$layers" in
                *noctalia-wallpaper*) break ;;
            esac
            sleep 0.1
            tries=$((tries + 1))
        done
    fi
    exec "$HOME/bin/dragon-web-wallpaper" --layer "$layer"
fi
exit 0
