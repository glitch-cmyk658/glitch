"""Contract tests for the Dragon web-wallpaper integration in the wallpaper picker.

Covers:
- dragon.py persistent mode file + flock serialization + flock-authoritative PID detection
- backend dispatch/order and failure paths (static/video stop Dragon; Dragon starts first;
  random wallpaper atomically stops video+Dragon before asking Noctalia)
- scanner synthetic "Dragon 星空幕" live item (available check, pinned first, searchable,
  current-wallpaper detection, thumbnail source/cache key, alpha flatten)
- wallpaper-start.sh login restore semantics (default dragon, off respected)
- shell-action.sh routes wallpaper-picker/wallpaper-random to the custom picker and
  propagates stop failures
- picker entrypoint CLI (--dragon-off / --random-wallpaper) works without GTK
"""

import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from tests.utils import TempEnv

_REPO = Path(__file__).resolve().parent.parent
_TOOLS = _REPO / "configs" / "noctalia" / "tools"
_PICKER = _TOOLS / "wallpaper-picker__custom__.py"
_START = _REPO / "configs" / "niri" / "scripts" / "wallpaper-start.sh"
_SHELL_ACTION = _REPO / "configs" / "niri" / "scripts" / "shell-action.sh"
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

from wallpaper_picker__custom__ import dragon, backend  # noqa: E402

try:
    from wallpaper_picker__custom__ import scanner as scanner_mod  # noqa: E402
except Exception:  # pragma: no cover - gi/GdkPixbuf missing
    scanner_mod = None


def _write_fake_dragon(script_path: Path, lock_path: Path, register: bool = True):
    """Write a stand-in dragon-web-wallpaper.py that holds DRAGON_LOCK like the real one."""
    if register:
        body = (
            "import fcntl, os, time\n"
            f"fd = os.open({str(lock_path)!r}, os.O_RDWR | os.O_CREAT, 0o644)\n"
            "f = os.fdopen(fd, 'r+')\n"
            "fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
            "f.seek(0); f.truncate(); f.write(str(os.getpid())); f.flush()\n"
            "time.sleep(30)\n"
        )
    else:
        body = "import os, time\nopen(os.environ['FAKE_PID_FILE'], 'w').write(str(os.getpid()))\ntime.sleep(30)\n"
    script_path.write_text(body, encoding="utf-8")


class _TempEnvCase(unittest.TestCase):
    def setUp(self):
        self._ctx = TempEnv()
        self._ctx.__enter__()
        self.addCleanup(self._ctx.__exit__)
        self.home = self._ctx.home


class _DragonPathsMixin(_TempEnvCase):
    def setUp(self):
        super().setUp()
        self.state_root = self.home / ".local" / "state" / "nyxuri"
        self.lock_file = self.home / "run" / "dragon-web-wallpaper.lock"
        self.lock_file.parent.mkdir(parents=True)
        patcher = patch.multiple(
            dragon,
            STATE_ROOT=str(self.state_root),
            MODE_FILE=str(self.state_root / "wallpaper-mode"),
            MODE_LOCK=str(self.state_root / "wallpaper-mode.lock"),
            DRAGON_LOCK=str(self.lock_file),
            DRAGON_LAUNCHER=str(self.home / "missing-launcher"),
            DRAGON_SCRIPT=str(self.home / "dragon-web-wallpaper.py"),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: setattr(dragon, "_spawned", None))


class TestDragonState(_DragonPathsMixin, unittest.TestCase):
    def test_mode_roundtrip_is_atomic(self):
        self.assertEqual(dragon.read_mode(), "")
        dragon.write_mode("dragon")
        self.assertEqual(dragon.read_mode(), "dragon")
        dragon.write_mode("off")
        self.assertEqual(dragon.read_mode(), "off")
        leftovers = [p.name for p in self.state_root.iterdir() if ".tmp." in p.name]
        self.assertEqual(leftovers, [])

    def test_mode_lock_is_exclusive_across_processes(self):
        child = (
            "import fcntl, sys\n"
            "f = open(sys.argv[1], 'a+')\n"
            "try:\n"
            "    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
            "except OSError:\n"
            "    sys.exit(7)\n"
            "sys.exit(0)\n"
        )
        with dragon.mode_lock():
            held = subprocess.run([sys.executable, "-c", child, dragon.MODE_LOCK])
        after = subprocess.run([sys.executable, "-c", child, dragon.MODE_LOCK])
        self.assertEqual(held.returncode, 7)
        self.assertEqual(after.returncode, 0)

    def test_running_pid_detects_matching_process_and_stop_terminates_it(self):
        fake = self.home / "dragon-web-wallpaper.py"
        _write_fake_dragon(fake, self.lock_file)
        proc = subprocess.Popen([sys.executable, str(fake)])
        try:
            for _ in range(50):
                if dragon.running_pid() == proc.pid:
                    break
                time.sleep(0.02)
            self.assertEqual(dragon.running_pid(), proc.pid)
            self.assertTrue(dragon.is_running())
            self.assertTrue(dragon.stop(timeout=2.0))
            proc.wait(timeout=3)
            self.assertFalse(dragon.is_running())
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3)

    def test_corrupt_lock_pid_falls_back_to_proc_scan_when_flock_held(self):
        fake = self.home / "dragon-web-wallpaper.py"
        _write_fake_dragon(fake, self.lock_file)
        proc = subprocess.Popen([sys.executable, str(fake)])
        try:
            for _ in range(50):
                if dragon.running_pid() == proc.pid:
                    break
                time.sleep(0.02)
            self.lock_file.write_text("not-a-pid", encoding="utf-8")
            self.assertEqual(dragon.running_pid(), proc.pid)
            self.assertTrue(dragon.stop(timeout=2.0))
            proc.wait(timeout=3)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3)

    def test_same_basename_other_script_is_never_treated_as_dragon(self):
        other_dir = self.home / "other"
        other_dir.mkdir()
        other = other_dir / "dragon-web-wallpaper.py"
        _write_fake_dragon(other, self.lock_file)
        proc = subprocess.Popen([sys.executable, str(other)])
        try:
            for _ in range(50):
                if self.lock_file.exists() and self.lock_file.read_text().strip() == str(proc.pid):
                    break
                time.sleep(0.02)
            self.assertEqual(dragon.running_pid(), 0)
            self.assertFalse(dragon.is_running())
            self.assertIsNone(proc.poll(), "unrelated process must not be killed")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3)

    def test_unlocked_stale_or_malformed_lock_is_not_dragon(self):
        self.lock_file.write_text(str(os.getpid()), encoding="utf-8")
        self.assertEqual(dragon.running_pid(), 0)
        self.lock_file.write_text("not-a-pid", encoding="utf-8")
        self.assertEqual(dragon.running_pid(), 0)
        self.lock_file.write_text("999999999", encoding="utf-8")
        self.assertEqual(dragon.running_pid(), 0)

    def test_start_uses_script_fallback_and_waits_for_lock(self):
        real_script = self.home / "dragon-web-wallpaper.py"
        _write_fake_dragon(real_script, self.lock_file)
        with patch.object(dragon, "DRAGON_SCRIPT", str(real_script)):
            self.assertTrue(dragon.start(timeout=2.0))
            try:
                self.assertTrue(dragon.is_running())
                self.assertEqual(dragon.running_pid(), int(self.lock_file.read_text()))
            finally:
                dragon.stop(timeout=2.0)

    def test_start_timeout_cleans_up_stray_child(self):
        script = self.home / "dragon-web-wallpaper.py"
        _write_fake_dragon(script, self.lock_file, register=False)
        pid_file = self.home / "stray.pid"
        with patch.dict(os.environ, {"FAKE_PID_FILE": str(pid_file)}), \
             patch.object(dragon, "DRAGON_SCRIPT", str(script)):
            self.assertFalse(dragon.start(timeout=0.3))
        self.assertIsNone(dragon._spawned)
        stray_pid = int(pid_file.read_text())
        deadline = time.time() + 2.0
        while time.time() < deadline and dragon._pid_is_dragon(stray_pid):
            time.sleep(0.05)
        self.assertFalse(dragon._pid_is_dragon(stray_pid))

    def test_start_fails_cleanly_when_no_launcher_or_script(self):
        self.assertFalse(dragon.start(timeout=0.2))
        self.assertFalse(dragon.is_running())


class TestBackendDispatch(_DragonPathsMixin, unittest.TestCase):
    def test_dispatch_routes_dragon_video_and_static(self):
        item = SimpleNamespace(is_dragon=True, is_video=False, path="dragon://", thumb_path="")
        with patch.object(backend, "apply_dragon_wallpaper", return_value=True) as fn:
            self.assertTrue(backend.apply_wallpaper(item))
            fn.assert_called_once_with("dragon")

        item = SimpleNamespace(is_dragon=True, is_video=False, path="dragon://",
                               thumb_path="", dragon_mode="dragon-interactive")
        with patch.object(backend, "apply_dragon_wallpaper", return_value=True) as fn:
            self.assertTrue(backend.apply_wallpaper(item))
            fn.assert_called_once_with("dragon-interactive")

        item = SimpleNamespace(is_dragon=False, is_video=True, path="/tmp/v.mp4", thumb_path="/tmp/t.jpg")
        with patch.object(backend, "apply_dynamic_wallpaper", return_value=True) as fn:
            self.assertTrue(backend.apply_wallpaper(item))
            fn.assert_called_once_with("/tmp/v.mp4", "/tmp/t.jpg")

        item = SimpleNamespace(is_dragon=False, is_video=False, path="/tmp/a.png", thumb_path="")
        with patch.object(backend, "apply_static_wallpaper", return_value=True) as fn:
            self.assertTrue(backend.apply_wallpaper(item))
            fn.assert_called_once_with("/tmp/a.png")

    def test_apply_dragon_starts_layer_then_records_mode_and_clears_video(self):
        events = []
        real_write = dragon.write_mode

        def record_write(mode):
            events.append(("mode", mode))
            real_write(mode)

        with patch.object(dragon, "is_running", return_value=False), \
             patch.object(dragon, "start", side_effect=lambda **kw: events.append(("start", kw["layer"])) or True) as start, \
             patch.object(backend, "_clear_mpvpaper_state",
                          side_effect=lambda: events.append("clear") or True), \
             patch.object(backend, "_sync_dragon_backdrop",
                          side_effect=lambda: events.append("sync") or True), \
             patch.object(dragon, "write_mode", side_effect=record_write):
            self.assertTrue(backend.apply_dragon_wallpaper())
        self.assertEqual(events, [("start", "background"), ("mode", "dragon"), "clear", "sync"])
        start.assert_called_once_with(layer="background")
        self.assertEqual(dragon.read_mode(), "dragon")

    def test_apply_dragon_interactive_starts_bottom_layer(self):
        events = []
        real_write = dragon.write_mode

        def record_write(mode):
            events.append(("mode", mode))
            real_write(mode)

        with patch.object(dragon, "is_running", return_value=False), \
             patch.object(dragon, "start",
                          side_effect=lambda **kw: events.append(("start", kw["layer"])) or True) as start, \
             patch.object(backend, "_clear_mpvpaper_state", return_value=True), \
             patch.object(backend, "_sync_dragon_backdrop", return_value=True), \
             patch.object(dragon, "write_mode", side_effect=record_write):
            self.assertTrue(backend.apply_dragon_wallpaper("dragon-interactive"))
        self.assertEqual(events, [("start", "bottom"), ("mode", "dragon-interactive")])
        start.assert_called_once_with(layer="bottom")
        self.assertEqual(dragon.read_mode(), "dragon-interactive")

    def test_apply_dragon_switches_layer_by_restarting(self):
        events = []
        with patch.object(dragon, "is_running", side_effect=[True, False]), \
             patch.object(dragon, "running_layer", return_value="bottom"), \
             patch.object(dragon, "stop", side_effect=lambda: events.append("stop") or True), \
             patch.object(dragon, "start",
                          side_effect=lambda **kw: events.append(("start", kw["layer"])) or True), \
             patch.object(backend, "_clear_mpvpaper_state", return_value=True), \
             patch.object(backend, "_sync_dragon_backdrop", return_value=True), \
             patch.object(dragon, "write_mode", side_effect=lambda m: events.append(("mode", m))):
            self.assertTrue(backend.apply_dragon_wallpaper("dragon"))
        self.assertEqual(events, ["stop", ("start", "background"), ("mode", "dragon")])

    def test_apply_dragon_aborts_when_old_layer_cannot_stop(self):
        with patch.object(dragon, "is_running", return_value=True), \
             patch.object(dragon, "running_layer", return_value="background"), \
             patch.object(dragon, "stop", return_value=False), \
             patch.object(dragon, "start") as start, \
             patch.object(dragon, "write_mode") as write_mode:
            self.assertFalse(backend.apply_dragon_wallpaper("dragon-interactive"))
        start.assert_not_called()
        write_mode.assert_not_called()

    def test_apply_dragon_is_idempotent_when_already_running(self):
        dragon.write_mode("off")
        with patch.object(backend, "_clear_mpvpaper_state"), \
             patch.object(backend, "_sync_dragon_backdrop", return_value=True) as sync, \
             patch.object(dragon, "is_running", return_value=True), \
             patch.object(dragon, "running_layer", return_value="background"), \
             patch.object(dragon, "start") as start:
            self.assertTrue(backend.apply_dragon_wallpaper())
        start.assert_not_called()
        sync.assert_called_once_with()
        self.assertEqual(dragon.read_mode(), "dragon")

    def test_apply_dragon_start_failure_leaves_mode_and_video_untouched(self):
        dragon.write_mode("off")
        with patch.object(dragon, "is_running", return_value=False), \
             patch.object(dragon, "start", return_value=False) as start, \
             patch.object(dragon, "write_mode") as write_mode, \
             patch.object(backend, "_clear_mpvpaper_state") as clear, \
             patch.object(backend, "_sync_dragon_backdrop") as sync:
            self.assertFalse(backend.apply_dragon_wallpaper())
        start.assert_called_once_with(layer="background")
        write_mode.assert_not_called()
        clear.assert_not_called()
        sync.assert_not_called()
        self.assertEqual(dragon.read_mode(), "off")

    def _sync_env(self):
        img = self.home / "space.png"
        img.write_bytes(b"png")
        return img

    def test_sync_dragon_backdrop_skips_when_missing_image(self):
        with patch.object(dragon, "DRAGON_BACKDROP_IMAGE", str(self.home / "missing.png")), \
             patch.object(backend.subprocess, "run") as run:
            self.assertTrue(backend._sync_dragon_backdrop())
        run.assert_not_called()

    def test_sync_dragon_backdrop_skips_when_already_matching(self):
        img = self._sync_env()
        calls = []

        def fake_run(argv, **kw):
            calls.append(argv)
            return SimpleNamespace(returncode=0, stdout=f"{img}\n")

        with patch.object(dragon, "DRAGON_BACKDROP_IMAGE", str(img)), \
             patch.object(backend.subprocess, "run", side_effect=fake_run):
            self.assertTrue(backend._sync_dragon_backdrop())
        self.assertEqual(calls, [["noctalia", "msg", "wallpaper-get"]])

    def test_sync_dragon_backdrop_sets_wallpaper_when_different(self):
        img = self._sync_env()
        calls = []

        def fake_run(argv, **kw):
            calls.append(argv)
            if argv[2] == "wallpaper-get":
                return SimpleNamespace(returncode=0, stdout="/tmp/ink-sun.png\n")
            return SimpleNamespace(returncode=0, stdout="")

        with patch.object(dragon, "DRAGON_BACKDROP_IMAGE", str(img)), \
             patch.object(backend.subprocess, "run", side_effect=fake_run) as run_mock:
            self.assertTrue(backend._sync_dragon_backdrop())
        self.assertEqual(calls, [
            ["noctalia", "msg", "wallpaper-get"],
            ["noctalia", "msg", "wallpaper-set", str(img)],
        ])
        self.assertEqual(run_mock.call_args.kwargs.get("timeout"), 2)

    def test_sync_dragon_backdrop_still_sets_when_get_fails(self):
        img = self._sync_env()
        calls = []

        def fake_run(argv, **kw):
            calls.append(argv)
            if argv[2] == "wallpaper-get":
                return SimpleNamespace(returncode=1, stdout="")
            return SimpleNamespace(returncode=0, stdout="")

        with patch.object(dragon, "DRAGON_BACKDROP_IMAGE", str(img)), \
             patch.object(backend.subprocess, "run", side_effect=fake_run):
            self.assertTrue(backend._sync_dragon_backdrop())
        self.assertEqual(calls[-1], ["noctalia", "msg", "wallpaper-set", str(img)])

    def test_sync_dragon_backdrop_reports_failure(self):
        img = self._sync_env()
        with patch.object(dragon, "DRAGON_BACKDROP_IMAGE", str(img)), \
             patch.object(backend.subprocess, "run",
                          side_effect=lambda argv, **kw: SimpleNamespace(
                              returncode=1 if argv[2] == "wallpaper-set" else 0, stdout="")):
            self.assertFalse(backend._sync_dragon_backdrop())

    def test_apply_dragon_succeeds_when_backdrop_sync_fails(self):
        with patch.object(dragon, "is_running", return_value=True), \
             patch.object(backend, "_clear_mpvpaper_state", return_value=True), \
             patch.object(backend, "_sync_dragon_backdrop", return_value=False):
            self.assertTrue(backend.apply_dragon_wallpaper())
        self.assertEqual(dragon.read_mode(), "dragon")

    def test_apply_static_switches_noctalia_before_stopping_dragon(self):
        events = []

        def fake_run(argv, **kw):
            events.append(("run", argv))
            return SimpleNamespace(returncode=0)

        with patch.object(backend, "_clear_mpvpaper_state",
                          side_effect=lambda: events.append("clear") or True), \
             patch.object(backend.subprocess, "run", side_effect=fake_run) as run_mock, \
             patch.object(dragon, "disable", side_effect=lambda: events.append("disable") or True):
            self.assertTrue(backend.apply_static_wallpaper("/tmp/a.png"))
        self.assertEqual(events, [
            "clear",
            ("run", ["noctalia", "msg", "wallpaper-set", "/tmp/a.png"]),
            "disable",
        ])
        self.assertEqual(run_mock.call_args.kwargs.get("timeout"), 2)

    def test_apply_static_reports_failure_when_disable_or_noctalia_fails(self):
        with patch.object(backend, "_clear_mpvpaper_state"), \
             patch.object(backend.subprocess, "run", return_value=SimpleNamespace(returncode=0)), \
             patch.object(dragon, "disable", return_value=False):
            self.assertFalse(backend.apply_static_wallpaper("/tmp/a.png"))
        with patch.object(backend, "_clear_mpvpaper_state"), \
             patch.object(backend.subprocess, "run", return_value=SimpleNamespace(returncode=1)), \
             patch.object(dragon, "disable", return_value=True) as disable:
            self.assertFalse(backend.apply_static_wallpaper("/tmp/a.png"))
        disable.assert_called_once_with()

    def test_apply_static_aborts_when_mpvpaper_cannot_stop(self):
        with patch.object(backend, "_clear_mpvpaper_state", return_value=False), \
             patch.object(backend.subprocess, "run") as run, \
             patch.object(dragon, "disable") as disable:
            self.assertFalse(backend.apply_static_wallpaper("/tmp/a.png"))
        run.assert_not_called()
        disable.assert_not_called()

    def test_apply_video_clears_state_launches_mpvpaper_then_stops_dragon(self):
        events = []
        with patch.object(backend, "_clear_mpvpaper",
                          side_effect=lambda: events.append("clear-mpv") or True), \
             patch.object(backend, "_write_mpvpaper_assignments",
                          side_effect=lambda a: events.append(("assign", a))), \
             patch.object(backend.time, "sleep"), \
             patch.object(backend.subprocess, "Popen",
                          side_effect=lambda cmd, **kw: events.append(("popen", cmd))), \
             patch.object(dragon, "disable", side_effect=lambda: events.append("disable") or True):
            self.assertTrue(backend.apply_dynamic_wallpaper("/tmp/v.mp4"))
        self.assertEqual(events[:2], [
            "clear-mpv",
            ("assign", {"*": "/tmp/v.mp4"}),
        ])
        self.assertEqual(events[-2][0], "popen")
        self.assertEqual(events[-2][1][0], "mpvpaper")
        self.assertEqual(events[-2][1][-1], "/tmp/v.mp4")
        self.assertEqual(events[-1], "disable")

    def test_apply_video_launch_failure_clears_assignments_and_keeps_dragon(self):
        events = []
        with patch.object(backend, "_clear_mpvpaper",
                          side_effect=lambda: events.append("clear-mpv") or True), \
             patch.object(backend, "_write_mpvpaper_assignments", side_effect=lambda a: events.append(a)), \
             patch.object(backend.time, "sleep"), \
             patch.object(backend.subprocess, "Popen", side_effect=OSError("no mpvpaper")), \
             patch.object(dragon, "disable") as disable:
            self.assertFalse(backend.apply_dynamic_wallpaper("/tmp/v.mp4"))
        self.assertEqual(events, [
            "clear-mpv",
            {"*": "/tmp/v.mp4"},
            {},
        ])
        disable.assert_not_called()

    def test_apply_video_aborts_when_old_mpvpaper_cannot_stop(self):
        with patch.object(backend, "_clear_mpvpaper", return_value=False), \
             patch.object(backend, "_write_mpvpaper_assignments") as write, \
             patch.object(backend.subprocess, "Popen") as popen, \
             patch.object(dragon, "disable") as disable:
            self.assertFalse(backend.apply_dynamic_wallpaper("/tmp/v.mp4"))
        write.assert_not_called()
        popen.assert_not_called()
        disable.assert_not_called()

    def test_stop_dynamic_wallpapers_clears_video_and_disables_dragon(self):
        with patch.object(backend, "_clear_mpvpaper_state") as clear, \
             patch.object(dragon, "disable", return_value=True) as disable:
            self.assertTrue(backend.stop_dynamic_wallpapers())
        clear.assert_called_once_with()
        disable.assert_called_once_with()

    def test_clear_mpvpaper_escalates_to_sigkill_when_sigterm_ignored(self):
        commands = []
        killed9 = False

        def fake_run(argv, **kw):
            nonlocal killed9
            commands.append(argv)
            if argv[0] == "pkill" and "-9" in argv:
                killed9 = True
                return SimpleNamespace(returncode=0)
            if argv[0] == "pgrep":
                return SimpleNamespace(returncode=1 if killed9 else 0)
            return SimpleNamespace(returncode=0)

        with patch.object(backend.subprocess, "run", side_effect=fake_run), \
             patch.object(backend.time, "sleep"):
            self.assertTrue(backend._clear_mpvpaper())
        self.assertEqual(commands[0], ["pkill", "-x", "mpvpaper"])
        self.assertIn(["pkill", "-9", "-x", "mpvpaper"], commands)
        self.assertEqual(commands[-1][0], "pgrep")

    def test_clear_mpvpaper_reports_failure_when_process_survives_sigkill(self):
        def fake_run(argv, **kw):
            if argv[0] == "pgrep":
                return SimpleNamespace(returncode=0)
            return SimpleNamespace(returncode=0)

        with patch.object(backend.subprocess, "run", side_effect=fake_run), \
             patch.object(backend.time, "sleep"):
            self.assertFalse(backend._clear_mpvpaper())

    def test_random_wallpaper_clears_dynamic_overlays_then_calls_noctalia(self):
        events = []
        with patch.object(backend, "_clear_mpvpaper_state",
                          side_effect=lambda: events.append("clear") or True), \
             patch.object(dragon, "disable", side_effect=lambda: events.append("disable") or True), \
             patch.object(backend.subprocess, "run",
                          side_effect=lambda argv, **kw: events.append(("run", argv))
                          or SimpleNamespace(returncode=0)):
            self.assertTrue(backend.apply_random_wallpaper())
        self.assertEqual(events, [
            "clear",
            "disable",
            ("run", ["noctalia", "msg", "wallpaper-random"]),
        ])

    def test_random_wallpaper_aborts_without_noctalia_when_stop_fails(self):
        with patch.object(backend, "_clear_mpvpaper_state") as clear, \
             patch.object(dragon, "disable", return_value=False), \
             patch.object(backend.subprocess, "run") as run:
            self.assertFalse(backend.apply_random_wallpaper())
        clear.assert_called_once_with()
        run.assert_not_called()
        with patch.object(backend, "_clear_mpvpaper_state", return_value=False), \
             patch.object(dragon, "disable") as disable, \
             patch.object(backend.subprocess, "run") as run:
            self.assertFalse(backend.apply_random_wallpaper())
        disable.assert_not_called()
        run.assert_not_called()

    def test_random_wallpaper_reports_noctalia_failure(self):
        with patch.object(backend, "_clear_mpvpaper_state"), \
             patch.object(dragon, "disable", return_value=True), \
             patch.object(backend.subprocess, "run", return_value=SimpleNamespace(returncode=2)):
            self.assertFalse(backend.apply_random_wallpaper())


@unittest.skipUnless(scanner_mod is not None, "gi/GdkPixbuf not available")
class TestScannerDragonItem(_TempEnvCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.root = self.home / "Wallpapers"
        self.root.mkdir()
        (self.root / "aaa.jpg").write_bytes(b"")
        (self.root / "bbb.mp4").write_bytes(b"")
        self.cache_patch = patch.object(
            scanner_mod, "CACHE_DIR", str(self.home / ".cache" / "nyxuri" / "thumbnails")
        )
        self.cache_patch.start()
        self.addCleanup(self.cache_patch.stop)

    def _new_scanner(self, available=True):
        with patch.object(scanner_mod, "get_wallpaper_search_roots", return_value=[str(self.root)]), \
             patch.object(scanner_mod.dragon, "available", return_value=available), \
             patch.object(scanner_mod.WallpaperScanner, "_submit_thumb_job"):
            scn = scanner_mod.WallpaperScanner(on_thumb_ready_cb=None)
            items = scn.scan()
        self.addCleanup(scn.executor.shutdown, wait=False)
        return scn, items

    def test_dragon_items_are_pinned_first_live_and_searchable(self):
        scn, items = self._new_scanner()
        self.assertEqual(len(items), 4)
        first, second = items[0], items[1]
        self.assertTrue(first.is_dragon)
        self.assertTrue(first.is_live)
        self.assertFalse(first.is_video)
        self.assertEqual(first.title, "Dragon 星空幕")
        self.assertEqual(first.path, dragon.DRAGON_ITEM_PATH)
        self.assertEqual(first.category, "Live")
        self.assertEqual(first.dragon_mode, "dragon")
        self.assertTrue(second.is_dragon)
        self.assertTrue(second.is_live)
        self.assertEqual(second.title, "Dragon 星空幕 · 交互")
        self.assertEqual(second.path, dragon.DRAGON_INTERACTIVE_ITEM_PATH)
        self.assertEqual(second.category, "Live")
        self.assertEqual(second.dragon_mode, "dragon-interactive")
        self.assertNotEqual(first.hash_id, second.hash_id)
        for kw in ("dragon", "星空幕", "web", "网页"):
            self.assertIn(kw, first.search_key)
            self.assertIn(kw, second.search_key)
        self.assertIn("交互", second.search_key)
        self.assertIn("无缝", first.search_key)
        self.assertEqual(scn.categories, ["All", "Static", "Live"])
        self.assertNotIn(first, [i for i in items if not i.is_live])

    def test_dragon_item_hidden_when_not_installed(self):
        _, items = self._new_scanner(available=False)
        self.assertEqual(len(items), 2)
        self.assertFalse(any(i.is_dragon for i in items))

    def test_current_wallpaper_prefers_running_dragon_layer(self):
        scn, _ = self._new_scanner()
        with patch.object(scanner_mod.dragon, "is_running", return_value=True), \
             patch.object(scanner_mod.dragon, "running_layer", return_value="background"), \
             patch.object(scanner_mod.subprocess, "run") as run_mock:
            self.assertEqual(scn.get_current_wallpaper(), dragon.DRAGON_ITEM_PATH)
            run_mock.assert_not_called()
        with patch.object(scanner_mod.dragon, "is_running", return_value=True), \
             patch.object(scanner_mod.dragon, "running_layer", return_value="bottom"), \
             patch.object(scanner_mod.subprocess, "run") as run_mock:
            self.assertEqual(scn.get_current_wallpaper(), dragon.DRAGON_INTERACTIVE_ITEM_PATH)
            run_mock.assert_not_called()
        with patch.object(scanner_mod.dragon, "is_running", return_value=False), \
             patch.object(scanner_mod.subprocess, "run",
                          return_value=SimpleNamespace(stdout=str(self.root / "aaa.jpg"))):
            self.assertEqual(scn.get_current_wallpaper(), os.path.realpath(self.root / "aaa.jpg"))

    def test_dragon_thumbnail_uses_source_image_not_ffmpeg(self):
        with patch.object(scanner_mod, "get_wallpaper_search_roots", return_value=[]):
            scn = scanner_mod.WallpaperScanner(on_thumb_ready_cb=None)
        self.addCleanup(scn.executor.shutdown, wait=False)
        item = scanner_mod.WallpaperItem(
            dragon.DRAGON_ITEM_PATH, category="Live", kind="dragon"
        )
        src = self.home / "space.png"
        src.write_bytes(b"fake")
        with patch.object(scanner_mod.dragon, "DRAGON_THUMB_SOURCE", str(src)), \
             patch.object(scn, "_save_image_thumb",
                          side_effect=lambda _s, dst: Path(dst).write_bytes(b"jpg")) as save_mock, \
             patch.object(scanner_mod.subprocess, "run") as run_mock, \
             patch.object(scanner_mod.GLib, "idle_add") as idle_mock:
            scn._generate_thumbnail_worker(item)
        save_mock.assert_called_once_with(str(src), item.thumb_path)
        run_mock.assert_not_called()
        idle_mock.assert_called_once()
        self.assertFalse(item.is_loading)

    def test_dragon_thumbnail_missing_source_is_silent_noop(self):
        with patch.object(scanner_mod, "get_wallpaper_search_roots", return_value=[]):
            scn = scanner_mod.WallpaperScanner(on_thumb_ready_cb=None)
        self.addCleanup(scn.executor.shutdown, wait=False)
        item = scanner_mod.WallpaperItem(
            dragon.DRAGON_ITEM_PATH, category="Live", kind="dragon"
        )
        with patch.object(scanner_mod.dragon, "DRAGON_THUMB_SOURCE", str(self.home / "nope.png")), \
             patch.object(scn, "_save_image_thumb") as save_mock, \
             patch.object(scanner_mod.GLib, "idle_add") as idle_mock:
            scn._generate_thumbnail_worker(item)
        save_mock.assert_not_called()
        idle_mock.assert_not_called()
        self.assertFalse(item.is_loading)

    def test_dragon_thumb_cache_key_tracks_source_change(self):
        src = self.home / "space.png"
        src.write_bytes(b"a")
        with patch.object(scanner_mod.dragon, "DRAGON_THUMB_SOURCE", str(src)):
            first = scanner_mod.WallpaperItem(
                dragon.DRAGON_ITEM_PATH, category="Live", kind="dragon"
            )
            src.write_bytes(b"ab")
            second = scanner_mod.WallpaperItem(
                dragon.DRAGON_ITEM_PATH, category="Live", kind="dragon"
            )
        self.assertNotEqual(first.hash_id, second.hash_id)

    def test_save_image_thumb_flattens_alpha_before_jpeg_save(self):
        with patch.object(scanner_mod, "get_wallpaper_search_roots", return_value=[]):
            scn = scanner_mod.WallpaperScanner(on_thumb_ready_cb=None)
        self.addCleanup(scn.executor.shutdown, wait=False)
        mock_pix = MagicMock()
        mock_pix.get_has_alpha.return_value = True
        mock_pix.get_width.return_value = 480
        mock_pix.get_height.return_value = 270
        mock_flat = MagicMock()
        mock_flat.get_width.return_value = 480
        mock_flat.get_height.return_value = 270
        with patch.object(scanner_mod.GdkPixbuf.Pixbuf, "new_from_file_at_scale", return_value=mock_pix), \
             patch.object(scanner_mod.GdkPixbuf.Pixbuf, "new", return_value=mock_flat) as mock_new:
            scn._save_image_thumb("/tmp/a.png", "/tmp/b.jpg")
        mock_new.assert_called_once_with(
            scanner_mod.GdkPixbuf.Colorspace.RGB, False, 8, 480, 270
        )
        mock_flat.fill.assert_called_once_with(0x000000)
        mock_pix.composite.assert_called_once_with(
            mock_flat, 0, 0, 480, 270, 0, 0, 1, 1,
            scanner_mod.GdkPixbuf.InterpType.BILINEAR, 255
        )
        mock_flat.savev.assert_called_once_with("/tmp/b.jpg", "jpeg", ["quality"], ["85"])
        mock_pix.savev.assert_not_called()


class TestWallpaperStartScript(_TempEnvCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.bin_dir = self.home / "bin"
        self.bin_dir.mkdir()
        self.calls = self.home / "calls"
        launcher = self.bin_dir / "dragon-web-wallpaper"
        launcher.write_text('#!/bin/sh\nprintf "launched:%s\\n" "$*" >>"$CALLS"\n', encoding="utf-8")
        launcher.chmod(0o755)

    def _set_mode(self, text):
        d = self.home / ".local" / "state" / "nyxuri"
        d.mkdir(parents=True, exist_ok=True)
        (d / "wallpaper-mode").write_text(text, encoding="utf-8")

    def _run(self):
        return subprocess.run(
            ["/bin/sh", str(_START)],
            capture_output=True, text=True, timeout=10,
            env={
                "PATH": "/usr/bin:/bin",
                "HOME": str(self.home),
                "CALLS": str(self.calls),
            },
        )

    def _calls(self):
        return self.calls.read_text(encoding="utf-8").splitlines() if self.calls.exists() else []

    def test_missing_mode_file_defaults_to_dragon(self):
        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._calls(), ["launched:--layer background"])

    def test_mode_dragon_launches_background_layer(self):
        self._set_mode("dragon\n")
        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._calls(), ["launched:--layer background"])

    def test_mode_dragon_interactive_launches_bottom_layer(self):
        self._set_mode("dragon-interactive\n")
        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._calls(), ["launched:--layer bottom"])

    def test_mode_off_suppresses_launch_even_with_whitespace(self):
        self._set_mode("  off \n")
        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._calls(), [])

    def test_unknown_mode_falls_back_to_dragon(self):
        self._set_mode("nonsense\n")
        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._calls(), ["launched:--layer background"])

    def test_missing_launcher_exits_cleanly(self):
        (self.bin_dir / "dragon-web-wallpaper").unlink()
        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._calls(), [])


class TestShellActionRoutesToCustomPicker(_TempEnvCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.calls = self.home / "calls"
        self.bindir = self.home / "bin"
        self.bindir.mkdir()
        noctalia = self.bindir / "noctalia"
        noctalia.write_text('#!/bin/sh\nprintf "noctalia:%s\\n" "$*" >>"$CALLS"\n')
        noctalia.chmod(0o755)
        tools = self.home / ".config" / "noctalia" / "tools"
        tools.mkdir(parents=True)
        self.picker = tools / "wallpaper-picker__custom__.py"
        self.base_picker = tools / "wallpaper-picker.py"

    def _run(self, action):
        return subprocess.run(
            ["/bin/bash", str(_SHELL_ACTION), action],
            capture_output=True, text=True, timeout=10,
            env={
                "PATH": f"{self.bindir}:/usr/bin:/bin",
                "HOME": str(self.home),
                "CALLS": str(self.calls),
            },
        )

    def _calls(self):
        return self.calls.read_text(encoding="utf-8").splitlines() if self.calls.exists() else []

    def test_wallpaper_random_routes_to_custom_picker_executable(self):
        self.picker.write_text('#!/bin/sh\nprintf "picker:%s\\n" "$*" >>"$CALLS"\n')
        self.picker.chmod(0o755)
        proc = self._run("wallpaper-random")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._calls(), ["picker:--random-wallpaper"])

    def test_wallpaper_random_non_executable_picker_uses_python3(self):
        self.picker.write_text(
            "import os, sys\n"
            "open(os.environ['CALLS'], 'a').write('py-picker:' + ' '.join(sys.argv[1:]) + '\\n')\n"
        )
        self.picker.chmod(0o644)
        proc = self._run("wallpaper-random")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._calls(), ["py-picker:--random-wallpaper"])

    def test_wallpaper_random_propagates_picker_failure_without_noctalia(self):
        self.picker.write_text('#!/bin/sh\nprintf "picker:fail\\n" >>"$CALLS"\nexit 7\n')
        self.picker.chmod(0o755)
        proc = self._run("wallpaper-random")
        self.assertEqual(proc.returncode, 7)
        self.assertEqual(self._calls(), ["picker:fail"])

    def test_wallpaper_random_falls_back_to_noctalia_when_picker_missing(self):
        proc = self._run("wallpaper-random")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._calls(), ["noctalia:msg wallpaper-random"])

    def test_wallpaper_picker_prefers_custom_picker(self):
        self.picker.write_text('#!/bin/sh\nprintf "custom\\n" >>"$CALLS"\n')
        self.picker.chmod(0o755)
        self.base_picker.write_text('#!/bin/sh\nprintf "base\\n" >>"$CALLS"\n')
        self.base_picker.chmod(0o755)
        proc = self._run("wallpaper-picker")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._calls(), ["custom"])

    def test_wallpaper_picker_falls_back_to_base_picker(self):
        self.base_picker.write_text('#!/bin/sh\nprintf "base\\n" >>"$CALLS"\n')
        self.base_picker.chmod(0o755)
        proc = self._run("wallpaper-picker")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._calls(), ["base"])


class TestPickerCli(_TempEnvCase, unittest.TestCase):
    """Run the real picker entrypoint CLI in an isolated HOME/PATH (no GTK, no real mpvpaper)."""

    def setUp(self):
        super().setUp()
        self.calls = self.home / "calls"
        bindir = self.home / "bin"
        bindir.mkdir()
        (bindir / "noctalia").write_text(
            '#!/bin/sh\nprintf "noctalia:%s\\n" "$*" >>"$CALLS"\nexit 0\n'
        )
        (bindir / "noctalia").chmod(0o755)
        for name in ("pkill",):
            (bindir / name).write_text('#!/bin/sh\nexit 0\n')
            (bindir / name).chmod(0o755)
        (bindir / "pgrep").write_text('#!/bin/sh\nexit 1\n')
        (bindir / "pgrep").chmod(0o755)
        self.bindir = bindir
        self.env = {
            "PATH": f"{bindir}:/usr/bin:/bin",
            "HOME": str(self.home),
            "XDG_RUNTIME_DIR": str(self.home / "run"),
            "XDG_STATE_HOME": str(self.home / ".local" / "state"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "CALLS": str(self.calls),
            "WAYLAND_DISPLAY": "nonexistent-wayland",
            "DISPLAY": "",
        }
        (self.home / "run").mkdir(parents=True, exist_ok=True)

    def _run(self, *args):
        return subprocess.run(
            [sys.executable, str(_PICKER), *args],
            capture_output=True, text=True, timeout=10, env=self.env,
        )

    def _mode(self):
        p = self.home / ".local" / "state" / "nyxuri" / "wallpaper-mode"
        return p.read_text(encoding="utf-8") if p.exists() else None

    def test_random_wallpaper_cli_clears_mpvpaper_writes_off_and_calls_noctalia(self):
        proc = self._run("--random-wallpaper")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._mode(), "off\n")
        lines = self.calls.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[-1], "noctalia:msg wallpaper-random")
        self.assertTrue(any("clear-all" in l for l in lines), lines)
        assignments = self.home / ".local" / "state" / "noctalia" / "mpvpaper" / "assignments.json"
        self.assertIn('"assignments": {}', assignments.read_text())

    def test_dragon_off_cli_writes_off_without_noctalia(self):
        proc = self._run("--dragon-off")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._mode(), "off\n")
        self.assertNotIn("wallpaper-random", self.calls.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
