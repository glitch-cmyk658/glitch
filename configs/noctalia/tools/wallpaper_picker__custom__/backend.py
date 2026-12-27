"""
Nyxuri wallpaper picker backend
Executes wallpaper switching for static images, live video wallpapers and the
Dragon web wallpaper layer, synchronized with Noctalia & mpvpaper plugin state.
"""

import os
import sys
import json
import time
import subprocess

from . import dragon

STATE_DIR = os.path.expanduser("~/.local/state/noctalia/mpvpaper")
ASSIGNMENTS_FILE = os.path.join(STATE_DIR, "assignments.json")


def _clear_mpvpaper() -> bool:
    """Terminate mpvpaper instances and report whether none remain."""
    try:
        subprocess.run(["pkill", "-x", "mpvpaper"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        for _ in range(10):
            res = subprocess.run(["pgrep", "-x", "mpvpaper"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            if res.returncode != 0:
                return True
            time.sleep(0.05)
        # mpvpaper can ignore SIGTERM (observed with auto-pause/hook); force kill stragglers
        subprocess.run(["pkill", "-9", "-x", "mpvpaper"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        for _ in range(10):
            res = subprocess.run(["pgrep", "-x", "mpvpaper"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            if res.returncode != 0:
                return True
            time.sleep(0.05)
        return False
    except Exception:
        return False


def _write_mpvpaper_assignments(assignments: dict):
    """Write mpvpaper assignments atomically to synchronize with Noctalia's mpvpaper service."""
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        tmp_file = f"{ASSIGNMENTS_FILE}.tmp.{os.getpid()}"
        data = {
            "assignments": assignments,
            "launchedAsSystemd": {k: False for k in assignments}
        }
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp_file, ASSIGNMENTS_FILE)
    except Exception as e:
        print(f"Warning: Failed to update mpvpaper assignments: {e}", file=sys.stderr)


def _clear_mpvpaper_state() -> bool:
    """Clear Noctalia's mpvpaper assignments and terminate any running mpvpaper."""
    try:
        subprocess.run(
            ["noctalia", "msg", "plugin", "noctalia/mpvpaper:service", "all", "clear-all"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2, check=False
        )
    except Exception:
        pass
    _write_mpvpaper_assignments({})
    return _clear_mpvpaper()


def apply_static_wallpaper(path: str) -> bool:
    """Apply static wallpaper, clear video/Dragon layers, and restore host wallpaper rendering."""
    try:
        with dragon.mode_lock():
            # 1. Clear mpvpaper video state
            if not _clear_mpvpaper_state():
                print("Error: failed to stop mpvpaper; keeping current wallpaper", file=sys.stderr)
                return False
            # 2. Apply through Noctalia first so the image is ready before the Dragon layer is removed
            wp_ok = False
            try:
                res = subprocess.run(
                    ["noctalia", "msg", "wallpaper-set", path],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2, check=False
                )
                wp_ok = res.returncode == 0
                if not wp_ok:
                    print(f"Warning: noctalia wallpaper-set exited {res.returncode}", file=sys.stderr)
            except Exception as e:
                print(f"Warning: noctalia wallpaper-set failed: {e}", file=sys.stderr)
            # 3. Stop the web wallpaper layer and remember the non-Dragon choice
            disabled = dragon.disable()
            if not disabled:
                print("Warning: dragon-web-wallpaper did not stop cleanly", file=sys.stderr)
            return wp_ok and disabled
    except Exception as e:
        print(f"Error applying static wallpaper: {e}", file=sys.stderr)
        return False


def apply_dynamic_wallpaper(video_path: str, thumb_path: str = None) -> bool:
    """Apply dynamic video wallpaper via mpvpaper and synchronize Noctalia Material You palette."""
    try:
        with dragon.mode_lock():
            # 1. Terminate existing mpvpaper instances and wait for exit
            if not _clear_mpvpaper():
                print("Error: failed to stop mpvpaper; keeping current wallpaper", file=sys.stderr)
                return False

            # 2. Update assignments so Noctalia's plugin and hooks recognize the active video
            _write_mpvpaper_assignments({"*": video_path})
            time.sleep(0.15)

            # 3. If thumbnail is available, set it as Noctalia wallpaper for instant theme sync
            if thumb_path and os.path.isfile(thumb_path):
                try:
                    res = subprocess.run(
                        ["noctalia", "msg", "wallpaper-set", thumb_path],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2, check=False
                    )
                    if res.returncode != 0:
                        print(f"Warning: noctalia wallpaper-set exited {res.returncode}", file=sys.stderr)
                except Exception as e:
                    print(f"Warning: noctalia wallpaper-set failed: {e}", file=sys.stderr)

            # 4. Launch mpvpaper with isolated config, auto-pause, and Noctalia lua sync hook
            hook_script = os.path.expanduser("~/.config/noctalia/mpv-hook.lua")
            mpv_opts = "config=no load-scripts=no loop-file=inf panscan=1.0 no-audio hwdec=auto"
            if os.path.isfile(hook_script):
                mpv_opts += f" --script={hook_script}"

            cmd = ["mpvpaper", "--auto-pause", "-o", mpv_opts, "*", video_path]
            try:
                subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception as e:
                _write_mpvpaper_assignments({})
                print(f"Error launching mpvpaper: {e}", file=sys.stderr)
                return False

            # 5. Stop the Dragon layer and remember the non-Dragon choice
            disabled = dragon.disable()
            if not disabled:
                print("Warning: dragon-web-wallpaper did not stop cleanly", file=sys.stderr)
            return disabled
    except Exception as e:
        print(f"Error applying live wallpaper: {e}", file=sys.stderr)
        return False


def apply_dragon_wallpaper() -> bool:
    """Apply the Dragon web wallpaper layer (and clear any mpvpaper video wallpaper)."""
    try:
        with dragon.mode_lock():
            if not dragon.is_running() and not dragon.start():
                print("Error: failed to start dragon-web-wallpaper", file=sys.stderr)
                return False
            dragon.write_mode("dragon")
            if not _clear_mpvpaper_state():
                print("Error: failed to stop mpvpaper", file=sys.stderr)
                return False
            return True
    except Exception as e:
        print(f"Error applying Dragon wallpaper: {e}", file=sys.stderr)
        return False


def stop_dynamic_wallpapers() -> bool:
    """Stop both video and Dragon overlays and remember mode=off (under mode_lock)."""
    with dragon.mode_lock():
        video_ok = _clear_mpvpaper_state()
        if not video_ok:
            print("Error: failed to stop mpvpaper", file=sys.stderr)
        dragon_ok = dragon.disable()
        if not dragon_ok:
            print("Error: dragon-web-wallpaper did not stop", file=sys.stderr)
        return video_ok and dragon_ok


def apply_random_wallpaper() -> bool:
    """Stop dynamic overlays and ask Noctalia for a random static wallpaper atomically."""
    with dragon.mode_lock():
        if not _clear_mpvpaper_state():
            print("Error: failed to stop mpvpaper; random wallpaper cancelled", file=sys.stderr)
            return False
        if not dragon.disable():
            print("Error: dragon-web-wallpaper did not stop; random wallpaper cancelled", file=sys.stderr)
            return False
        try:
            res = subprocess.run(
                ["noctalia", "msg", "wallpaper-random"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=False
            )
        except Exception as e:
            print(f"Error: noctalia wallpaper-random failed: {e}", file=sys.stderr)
            return False
        if res.returncode != 0:
            print(f"Error: noctalia wallpaper-random exited {res.returncode}", file=sys.stderr)
            return False
        return True


def apply_wallpaper(item) -> bool:
    """Polymorphic wallpaper application dispatcher."""
    if getattr(item, "is_dragon", False):
        return apply_dragon_wallpaper()
    if item.is_video:
        return apply_dynamic_wallpaper(item.path, item.thumb_path)
    else:
        return apply_static_wallpaper(item.path)
