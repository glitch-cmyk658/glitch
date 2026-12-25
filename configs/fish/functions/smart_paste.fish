# smart_paste —— Ctrl+V 智能粘贴（对应原来 kitty 的 kitty-smart-paste）：
#   - 剪贴板是 image/png → 存到 ~/.cache/ghostty-paste/*.png，并插入该文件路径
#   - 否则 → 走 fish 自带 fish_clipboard_paste（文本粘贴）
# 只在交互式 fish 里生效；DSH TUI / nvim 这类程序自己接收 Ctrl+V。
function smart_paste --description '智能粘贴：图片存文件贴路径，文本照常粘贴'
    set -l types (wl-paste --list-types 2>/dev/null)
    if contains -- image/png $types
        set -l cache_home $XDG_CACHE_HOME
        if test -z "$cache_home"
            set cache_home $HOME/.cache
        end
        set -l dir $cache_home/ghostty-paste
        mkdir -p -- $dir
        set -l payload $dir/(date +%Y%m%d-%H%M%S-%3N)-$fish_pid.png
        if wl-paste --type image/png >$payload 2>/dev/null
            commandline -i -- $payload
        else
            rm -f -- $payload
        end
    else
        fish_clipboard_paste
    end
end
