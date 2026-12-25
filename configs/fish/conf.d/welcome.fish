# 终端启动时的欢迎卡片（kitty / ghostty）
# 由 fish 在交互式启动时调用；只在受支持的终端里出现，每个终端 surface 显示一次。
# 想随时重看：直接运行 `welcome`
# 想关掉：删掉本文件，或把下面那行改成 `command false`

function fish_greeting
    if status is-interactive; and contains -- "$TERM" xterm-kitty xterm-ghostty; and command -q welcome
        command welcome --once
    end
end
