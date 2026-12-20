# glitch — 个人桌面配置

基于 [ech678/Nyxuri](https://github.com/ech678/Nyxuri) **v3.1.0** 的个人版，跑在 CachyOS + Niri + Noctalia V5 上。
上游 `main` 后来已演进到 v4 架构，本仓库保留 v3.1.0 的 `configs/` 结构，记录我当前桌面的实际状态。

## 安装 / 恢复

```bash
git clone https://github.com/glitch-cmyk658/glitch.git ~/Nyxuri
cd ~/Nyxuri && ./install.sh
```

已有 Nyxuri 环境时，也可以用 `./install.sh config`（或 `nyxuri install config`）只重新部署配置。

个人层统一用 `glitch` 命名（nvim 的 `lua/glitch/` 模块与 `:Glitch` 命令、Noctalia 的 `glitch_*` 模板、kitty 主题 `glitch.conf`、`nvim-glitch.sock` 等）；引擎和上游自带的 `nyxuri` 命令 / 路径保持不变。

配置里的 `/home/user` 是 Nyxuri 的占位符，部署时会自动替换成实际的 `$HOME`（覆盖 `noctalia-config.toml`、`niri/config.kdl`）。`niri/__custom__.kdl` 和 `kitty.conf` 里给 `~/bin`、`~/.local/bin` 的绝对路径沿用了本机用户名 `/home/user`，换用户名时需要改一下。

> 新机器装完基础配置后，最好接着按下面的「extras 恢复」把 `pkg-center` 插件和辅助脚本放好——顶栏配置里引用了这个本地插件。

## 相对 Nyxuri v3.1.0 的个人改动

### niri

- Vim 风格导航与窗口搬运：`Mod+H/J/K/L`、`Mod+Shift+H/J/K/L`、`Mod+Ctrl+H/J/K/L`；方向键保留为备份
- 快捷键调整：锁屏挪到 `Mod+Alt+L`，新增 `Mod+O` 控制中心、`Mod+W` 自定义壁纸选择器（含「添加壁纸」）、`Mod+E` Bennu、`Mod+Shift+V` 录屏、`Mod+Shift+S` / `Print` Babry 截图
- `monitor.kdl`：`eDP-1` 使用 1.7 缩放（ThinkBook 2560×1600）
- 形态体系：`__forms__/{effects,glow,layout}` + 改写过的 `toggle-eyecare.sh`，支持 5500K 护眼色温、开机状态同步、`xray-blur` 等形态；`effects.kdl` / `layout.kdl` / `glow.kdl` 改为指向 `__forms__` 的相对软链接
- `glow-material-you` 模板配合 `glitch-focus-accent` 后置钩子，从壁纸主色派生互补的焦点环强调色
- `config.kdl` 启动 `mpvpaper-autopause`：有窗口时暂停视频壁纸
- `niri-brightness.sh` 在 Noctalia 没接管时回退到 `brightnessctl`
- `__custom__.kdl` 里的窗口规则与覆盖绑定（kitty 默认最大化、KuroCat 浮动贴右下角等）

### Noctalia

- `zz-gamut-bar__custom__.toml`：GAMUT 风格顶栏（活动窗口标题、网络/蓝牙标签与左键面板/右键开关动作、`pkg-center` 图标）
- `zz-gamut-look__custom__.toml`：`disc` 圆形扩张壁纸过渡、Dock 与启动器图标着色
- `noctalia-config.toml`：Dock 自动隐藏与固定应用列表、idle 超时、音频可视化桌面组件；新增 tmux / nvim / yazi / kitty 主题模板，以及 `glitch-focus-accent` 后置钩子
- 自定义壁纸选择器：`tools/wallpaper-picker__custom__.py` + `tools/wallpaper_picker__custom__/`，在原版基础上加了「从文件添加壁纸」按钮和 toast 提示
- 本地软件中心插件：`steven/pkg-center`（源码在 `extras/local-plugins/pkg-center/`），顶栏显示待更新数量，面板支持搜索 / 更新 / 已安装，仓库包走 `pacman`、AUR 走 `paru`

### kitty

- Windows 风格快捷键；`Ctrl+V` 智能粘贴（剪贴板为图片时存成 PNG 并粘贴路径）
- 分屏布局与 `Alt+Shift+方向/Enter`、`Ctrl+Alt+hjkl` 切窗格 / 换位置
- CJK 字体回退到 Noto Sans CJK SC、触摸板平滑滚动、不闪光标
- 光标拖尾配色跟随壁纸主色（`themes/glitch.conf`）；`Ctrl+A` 让给 tmux 前缀（全选复制挪到 `Ctrl+Shift+A`）

### fish

- 代理脚本修正：`all_proxy` 改走 mixed-port 7890；`NO_PROXY` 排除 `deepseek.com` 直连
- `eza` 别名（`ls/ll/la/lt`）、`zoxide` 初始化、默认 `EDITOR/VISUAL=nvim`、`MANPAGER='nvim +Man!'`
- `y` 函数：退出 yazi 后保留最后浏览目录
- 额外函数 `keymaps` / `proj` / `sessions`，fisher 插件（autopair、fzf.fish），kitty 启动欢迎卡片、`ls` 配色、CUDA 路径

## extras 里有什么

- `extras/local-plugins/pkg-center/` — Noctalia 本地插件「软件中心」的源码、翻译和可选的 polkit 规则
- `extras/bin/` — 配置引用的本地脚本：
  - `mpvpaper-autopause`、`record-toggle`、`kitty-smart-paste`、`kitty`、`welcome` → 放 `~/bin/`
  - `glitch-focus-accent` → 放 `~/.local/bin/`
- `extras/noctalia/settings.toml` — Noctalia 的 GUI override 快照（`~/.local/state/noctalia/settings.toml`）。已把路径换成 `/home/user` 占位符并清掉定位坐标；它覆盖 `noctalia-config.toml` 中的同名配置（栏边距、插件开关、语言、壁纸路径等）
- `extras/config/tmux/`、`extras/config/yazi/` — 配套的 tmux / yazi 配置；配色主题文件由 Noctalia 模板自动生成

可选恢复命令（在仓库目录里执行）：

```bash
# 本地脚本
install -Dm755 extras/bin/mpvpaper-autopause extras/bin/record-toggle \
  extras/bin/kitty-smart-paste extras/bin/kitty extras/bin/welcome ~/bin/
install -Dm755 extras/bin/glitch-focus-accent ~/.local/bin/glitch-focus-accent

# 软件中心插件
mkdir -p ~/Projects/noctalia-plugins
cp -a extras/local-plugins/pkg-center ~/Projects/noctalia-plugins/
# 可选：一次密码跑完 pacman 事务的 polkit 规则
sudo install -Dm644 extras/local-plugins/pkg-center/polkit/49-pkg-center-pacman.rules \
  /etc/polkit-1/rules.d/49-pkg-center-pacman.rules

# 可选：Noctalia GUI override（含插件开启状态、栏边距、语言等）
mkdir -p ~/.local/state/noctalia
sed "s|/home/user|$HOME|g" extras/noctalia/settings.toml > ~/.local/state/noctalia/settings.toml

# 可选：tmux / yazi 基础配置
mkdir -p ~/.config/tmux/themes ~/.config/yazi
sed "s|/home/user|$HOME|g" extras/config/tmux/tmux.conf > ~/.config/tmux/tmux.conf
install -Dm644 extras/config/tmux/themes/noctalia.conf ~/.config/tmux/themes/noctalia.conf
install -Dm644 extras/config/yazi/yazi.toml extras/config/yazi/keymap.toml \
  extras/config/yazi/init.lua extras/config/yazi/package.toml \
  extras/config/yazi/theme.toml ~/.config/yazi/
```

恢复 `settings.toml` 后重启 Noctalia，插件一般会随配置启用；如果没有，执行 `noctalia msg plugins enable steven/pkg-center`（`noctalia/mpvpaper` 同理）。yazi 的插件依赖 `package.toml`，可用 `ya pkg install` 安装。

## 没有放进仓库的东西

- `~/.config/nvim`：单独维护在 [glitch-cmyk658/-LazyVim-](https://github.com/glitch-cmyk658/-LazyVim-)
- 壁纸图片、视频壁纸文件
- `~/.config/fish/fish_variables`（通用变量/潜在隐私）
- 各种 `.bak-*`、`__pycache__`、日志缓存

## 和上游的关系

本仓库不是 GitHub fork，但保留了 Nyxuri v3.1.0 的完整提交历史。需要看上游更新时可以自己加 remote：

```bash
git remote add upstream https://github.com/ech678/Nyxuri.git
git fetch upstream --tags
```

注意上游 `main` 已经是 v4 架构，配置目录结构不同，不要直接合并；要参考旧版就看 `v3.1.0` tag。
