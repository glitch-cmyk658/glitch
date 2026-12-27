"""Dragon 网页壁纸（dragon-space.html）集成：模式状态与进程控制。

壁纸选择器（Mod+W）把 Dragon 星空幕拆成两个特殊 Live 项，进程都由
~/bin/dragon-web-wallpaper 启动（GTK3+WebKitGTK+layer-shell）：
  - dragon（无缝壁纸版，默认）：background 层 + niri place-within-backdrop，
    下拉/overview 时和 backdrop 融为一体，但桌面不能点（backdrop 层忽略输入）；
  - dragon-interactive（交互版）：bottom 层，桌面能点地球/拖/搜索，需要交互时选它。
模式文件 ~/.local/state/nyxuri/wallpaper-mode 记住上次选择（dragon /
dragon-interactive / off）；登录时 ~/.config/niri/scripts/wallpaper-start.sh
按它决定是否拉起网页壁纸以及 --layer 参数。
"""

import contextlib
import fcntl
import os
import signal
import subprocess
import sys
import time

RUNTIME_DIR = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
STATE_ROOT = os.path.join(
    os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"),
    "nyxuri",
)
MODE_FILE = os.path.join(STATE_ROOT, "wallpaper-mode")
MODE_LOCK = os.path.join(STATE_ROOT, "wallpaper-mode.lock")

MODE_DRAGON = "dragon"
MODE_DRAGON_INTERACTIVE = "dragon-interactive"
MODE_OFF = "off"
DRAGON_ITEM_PATH = "dragon-web-wallpaper://dragon-space"
DRAGON_INTERACTIVE_ITEM_PATH = "dragon-web-wallpaper://dragon-space-interactive"
DRAGON_TITLE = "Dragon 星空幕"
DRAGON_INTERACTIVE_TITLE = "Dragon 星空幕 · 交互"
DRAGON_SCRIPT = os.path.expanduser(
    "~/Projects/dragon-wallpaper/web/wallpaper/dragon-web-wallpaper.py"
)
DRAGON_LAUNCHER = os.path.expanduser("~/bin/dragon-web-wallpaper")
DRAGON_LOCK = os.path.join(RUNTIME_DIR, "dragon-web-wallpaper.lock")
DRAGON_THUMB_SOURCE = os.path.expanduser(
    os.environ.get("DRAGON_WALLPAPER_THUMB")
    or "~/Projects/dragon-wallpaper/assets/space.png"
)
# 同步给 Noctalia 的静态背景图（background 层）：交互版 Dragon 在 bottom 层，没法
# 自己当 backdrop，所以下拉/切换工作区露出的那条底图用同一张 space.png 兜底。
DRAGON_BACKDROP_IMAGE = os.path.expanduser(
    os.environ.get("DRAGON_WALLPAPER_BACKDROP")
    or "~/Projects/dragon-wallpaper/assets/space.png"
)
_spawned = None



def layer_for_mode(mode: str) -> str:
    """Return the layer-shell layer used by a wallpaper mode (default: seamless)."""
    return "bottom" if mode == MODE_DRAGON_INTERACTIVE else "background"


def mode_for_layer(layer: str) -> str:
    return MODE_DRAGON_INTERACTIVE if layer == "bottom" else MODE_DRAGON


def item_path_for_mode(mode: str) -> str:
    return DRAGON_INTERACTIVE_ITEM_PATH if mode == MODE_DRAGON_INTERACTIVE else DRAGON_ITEM_PATH


def mode_for_item_path(path: str) -> str:
    return MODE_DRAGON_INTERACTIVE if path == DRAGON_INTERACTIVE_ITEM_PATH else MODE_DRAGON


@contextlib.contextmanager
def mode_lock():
    """Serialize wallpaper backend operations across short-lived picker processes."""
    os.makedirs(STATE_ROOT, exist_ok=True)
    with open(MODE_LOCK, "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def read_mode() -> str:
    try:
        with open(MODE_FILE, "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def write_mode(mode: str):
    os.makedirs(STATE_ROOT, exist_ok=True)
    tmp = f"{MODE_FILE}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(mode + "\n")
    os.replace(tmp, MODE_FILE)


def available() -> bool:
    """True when the Dragon web wallpaper launcher/script is installed locally."""
    return os.access(DRAGON_LAUNCHER, os.X_OK) or os.path.isfile(DRAGON_SCRIPT)


def _lock_is_held() -> bool:
    """Authoritative liveness check: the Dragon process holds flock on DRAGON_LOCK."""
    try:
        fd = os.open(DRAGON_LOCK, os.O_RDONLY)
    except OSError:
        return False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def _pid_is_dragon(pid: int) -> bool:
    """True only if pid runs this exact dragon-web-wallpaper.py script."""
    if pid <= 0:
        return False
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            raw = f.read()
    except OSError:
        return False
    target = os.path.realpath(DRAGON_SCRIPT)
    for arg in raw.split(b"\0"):
        if not arg:
            continue
        s = arg.decode("utf-8", "surrogateescape")
        if s != "dragon-web-wallpaper.py" and not s.endswith("/dragon-web-wallpaper.py"):
            continue
        if not os.path.isabs(s):
            try:
                s = os.path.join(os.readlink(f"/proc/{pid}/cwd"), s)
            except OSError:
                continue
        if os.path.realpath(s) == target:
            return True
    return False


def _scan_dragon_pid() -> int:
    """Fallback when the lock is held but its PID text is missing/corrupt."""
    try:
        pids = [int(x) for x in os.listdir("/proc") if x.isdigit()]
    except OSError:
        return 0
    me = os.getpid()
    for pid in pids:
        if pid != me and _pid_is_dragon(pid):
            return pid
    return 0


def running_pid() -> int:
    if not _lock_is_held():
        return 0
    try:
        with open(DRAGON_LOCK, "r", encoding="utf-8") as f:
            pid = int(f.read().strip() or "0")
    except (OSError, ValueError):
        pid = 0
    if _pid_is_dragon(pid):
        return pid
    return _scan_dragon_pid()


def is_running() -> bool:
    return running_pid() > 0


def stop(timeout: float = 4.0) -> bool:
    """Stop the running dragon-web-wallpaper instance (SIGTERM, then SIGKILL)."""
    global _spawned
    pid = running_pid()
    if not pid and _lock_is_held():
        # Tiny window between flock and PID write; give it a moment to settle.
        deadline = time.time() + 0.5
        while time.time() < deadline and not pid:
            time.sleep(0.02)
            pid = running_pid()
    if not pid:
        return not _lock_is_held()
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return not _lock_is_held()
    except OSError as e:
        print(f"Warning: failed to stop dragon-web-wallpaper (pid {pid}): {e}", file=sys.stderr)
        return False
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _pid_is_dragon(pid):
            break
        time.sleep(0.05)
    if _pid_is_dragon(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
        deadline = time.time() + 1.0
        while time.time() < deadline and _pid_is_dragon(pid):
            time.sleep(0.05)
    gone = not _pid_is_dragon(pid)
    if gone and _spawned is not None and _spawned.pid == pid:
        try:
            _spawned.wait(timeout=0.5)
        except Exception:
            pass
        _spawned = None
    return gone


def running_layer() -> str:
    """Layer-shell layer of the running Dragon instance (--layer argv, default bottom)."""
    pid = running_pid()
    if not pid:
        return ""
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            args = [
                a.decode("utf-8", "surrogateescape")
                for a in f.read().split(b"\0") if a
            ]
    except OSError:
        return ""
    for i, arg in enumerate(args):
        if arg == "--layer" and i + 1 < len(args):
            return "background" if args[i + 1] == "background" else "bottom"
        if arg.startswith("--layer="):
            return "background" if arg.split("=", 1)[1] == "background" else "bottom"
    return "bottom"


def running_mode() -> str:
    layer = running_layer()
    return mode_for_layer(layer) if layer else ""


def start(timeout: float = 2.5, layer: str = "bottom") -> bool:
    """Launch the Dragon wallpaper (given layer) unless already running; wait for lock/pid."""
    global _spawned
    if is_running():
        return True
    if os.access(DRAGON_LAUNCHER, os.X_OK):
        cmd = [DRAGON_LAUNCHER, "--layer", layer]
    elif os.path.isfile(DRAGON_SCRIPT):
        cmd = [sys.executable, DRAGON_SCRIPT, "--layer", layer]
    else:
        return False
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except OSError as e:
        print(f"Error: failed to launch dragon-web-wallpaper: {e}", file=sys.stderr)
        return False
    _spawned = proc
    deadline = time.time() + timeout
    while time.time() < deadline:
        if is_running():
            return True
        if proc.poll() is not None:
            break
        time.sleep(0.05)
    # Timed out or child exited without acquiring the lock: clean up our child.
    if proc.poll() is None:
        try:
            proc.terminate()
        except OSError:
            pass
        try:
            proc.wait(timeout=1.0)
        except Exception:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=1.0)
            except Exception:
                pass
    if _spawned is proc:
        _spawned = None
    return is_running()


def disable(stop_process: bool = True) -> bool:
    """Remember that a non-Dragon wallpaper is active and stop the Dragon layer."""
    write_mode("off")
    if stop_process:
        return stop()
    return True
