#!/bin/sh
# 登录时恢复 Mod+W 壁纸选择器上次选的壁纸后端：
#   dragon（默认，模式文件缺失也算 dragon）= 网页版星空幕（layer-shell）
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

if [ -x "$HOME/bin/dragon-web-wallpaper" ]; then
    exec "$HOME/bin/dragon-web-wallpaper"
fi
exit 0
