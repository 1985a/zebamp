"""UI interaction tests: real mouse/keyboard events against a private MPD."""
# Never touch the real user settings/caches from tests.
import os as _os, tempfile as _tempfile  # noqa: E401
_ISO = _tempfile.mkdtemp(prefix="zebamp-test-home-")
_os.environ["ZEBAMP_TESTING"] = "1"
_os.environ["XDG_CONFIG_HOME"] = _os.path.join(_ISO, "config")
_os.environ["XDG_CACHE_HOME"] = _os.path.join(_ISO, "cache")
_os.environ["XDG_DATA_HOME"] = _os.path.join(_ISO, "data")

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PySide6.QtCore import QEventLoop, QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

QAPP = QApplication.instance() or QApplication([])

from test_core import _start_mpd


def wait(ms=300):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


@unittest.skipUnless(shutil.which("mpd") and shutil.which("mpc"), "mpd not installed")
class TestClassicUi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="zebamp-ui-")
        cls.conf = _start_mpd(cls.tmp)
        subprocess.run(["mpc", "-h", f"{cls.tmp}/sock", "-q", "add", "A"])
        os.environ["XDG_CONFIG_HOME"] = os.path.join(cls.tmp, "cfg")
        os.environ["XDG_DATA_HOME"] = os.path.join(cls.tmp, "data")

    @classmethod
    def tearDownClass(cls):
        subprocess.run(["mpd", "--kill", cls.conf], capture_output=True)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_interactions(self):
        import importlib
        import zebamp.config
        importlib.reload(zebamp.config)
        import zebamp.app
        importlib.reload(zebamp.app)
        args = argparse.Namespace(host=f"{self.tmp}/sock", port=0, skin=None, debug=False, files=[])
        app = zebamp.app.ZebampApp(QAPP, args)
        app.show()
        wait(500)
        pl = app.player
        pl.set_volume(70)
        wait()
        fails = []

        def check(name, cond):
            if not cond:
                fails.append(name)
        try:
            mp = app.main_panel
            def click(panel, x, y, dbl=False):
                s = app.scale
                if dbl: QTest.mouseDClick(panel, Qt.MouseButton.LeftButton, pos=QPoint(x*s+1, y*s+1))
                else: QTest.mouseClick(panel, Qt.MouseButton.LeftButton, pos=QPoint(x*s+1, y*s+1))
                wait()
            click(mp, 45, 95); check("play button", pl.state == "play")
            click(mp, 68, 95); check("pause button", pl.state == "pause")
            click(mp, 68, 95); check("pause again resumes", pl.state == "play")
            click(mp, 114, 95); wait(); check("next button", pl.current_pos >= 1)
            click(mp, 90, 95); check("stop button", pl.state == "stop")
            r0 = pl.random; click(mp, 180, 95); check("shuffle toggles", pl.random != r0); click(mp, 180, 95)
            # volume drag to the far left then right
            QTest.mousePress(mp, Qt.MouseButton.LeftButton, pos=QPoint(110, 63))
            QTest.mouseMove(mp, QPoint(108, 63))
            QTest.mouseRelease(mp, Qt.MouseButton.LeftButton, pos=QPoint(108, 63))
            wait(400)
            check("volume to 0", pl.volume <= 3)
            QTest.mousePress(mp, Qt.MouseButton.LeftButton, pos=QPoint(170, 63))
            QTest.mouseRelease(mp, Qt.MouseButton.LeftButton, pos=QPoint(170, 63))
            wait(400)
            check("volume to max", pl.volume >= 95)
            pl.set_volume(70); wait(200)
            eqv = app.cfg["show_eq"]
            click(mp, 225, 62)
            check("EQ toggle hides/shows", app.cfg["show_eq"] != eqv)
            click(mp, 225, 62)
            # playlist: double click 3rd row plays it
            pp = app.pl_panel; r = pp.list_rect()
            click(pp, r.x() + 20, r.y() + 2 + 2 * pp.row_h + 3, dbl=True)
            wait()
            check("playlist dblclick plays row 3", pl.current_pos == 2 and pl.state == "play")
            # time toggle
            tm = app.cfg["time_remaining"]
            click(mp, 60, 30)
            check("time mode toggles", app.cfg["time_remaining"] != tm)
            click(mp, 60, 30)
            # keyboard
            QTest.keyClick(app.shell, Qt.Key.Key_V); wait(); check("key V stops", pl.state == "stop")
            QTest.keyClick(app.shell, Qt.Key.Key_X); wait(); check("key X plays", pl.state == "play")
            QTest.keyClick(app.shell, Qt.Key.Key_C); wait(); check("key C pauses", pl.state == "pause")
            QTest.keyClick(app.shell, Qt.Key.Key_V); wait()
            # shade via double click title
            click(mp, 120, 6, dbl=True)
            check("dblclick title shades", app.cfg["main_shade"])
            click(mp, 120, 6, dbl=True)
            check("unshade", not app.cfg["main_shade"])
            # file info is non-modal: it must survive garbage collection
            import gc
            pl.play(0)
            wait()
            app.show_file_info()
            gc.collect()
            wait(600)
            check("file info window alive", any(w.isVisible() for w in getattr(app, "_windows", [])))
            # repeat: off → whole list → this song → off, said in the title display
            pl.set_repeat_mode("off")
            wait()
            seen = []
            for _ in range(3):
                app.toggle_repeat()
                wait(400)
                seen.append((pl.repeat, pl.single, app.main_panel.marquee.override))
            check("repeat cycles through MPD's modes",
                  [(r, s) for r, s, _t in seen] == [(True, False), (True, True), (False, False)])
            check("repeat mode is announced", [t for _r, _s, t in seen] == [
                "Repetir: toda la lista", "Repetir: esta canción", "Repetir: no"])
            # stop after the current song: MPD's single oneshot, on and off
            app.toggle_stop_after()
            wait(400)
            on = (pl.stop_after, app.main_panel.marquee.override)
            check("stop after is shown in the title",
                  app.main_panel.marquee.text.endswith("[se detiene al terminar]"))
            mmenu = app.build_main_menu()
            check("stop after is in the right-click menu", any(
                a.text() == "Detener después de esta canción" and a.isChecked() for a in mmenu.actions()))
            mmenu.deleteLater()
            pmenu = app.build_playback_menu(None)
            menu_on = any(a.text().startswith("Detener después") and a.isChecked()
                          for a in pmenu.actions())
            pmenu.deleteLater()
            app.toggle_stop_after()
            wait(400)
            check("stop after current song", on == (True, "Detener después de esta canción")
                  and menu_on and not pl.stop_after and pl.status.get("single") == "0")
            # stop after with "repeat the whole list" on: MPD must not replay the
            # song (single+repeat), and repeat comes back once it has stopped
            pl.set_repeat_mode("all")
            subprocess.run(["mpc", "-h", f"{self.tmp}/sock", "-q", "play", "1"])
            wait(400)
            app.toggle_stop_after()
            wait(400)
            armed = (pl.repeat, pl.status.get("repeat"), pl.status.get("single"))
            for _ in range(60):                       # the test songs last 4 s
                wait(200)
                if pl.state != "play":          # MPD pauses on the next song
                    break
            wait(400)
            check("stop after with repeat on stops and gives repeat back",
                  armed == (True, "0", "oneshot") and pl.state in ("stop", "pause")
                  and pl.status.get("repeat") == "1" and pl.status.get("single") == "0")
            pl.set_repeat_mode("off")
            # fade-out stop (Shift+V): the volume falls, MPD stops, volume comes back
            import zebamp.player as P
            P.FADE_S = 0.6
            pl.set_volume(60)
            pl.play(0)
            wait(500)
            QTest.keyClick(app.shell, Qt.Key.Key_V, Qt.KeyboardModifier.ShiftModifier)
            wait(300)
            mid = pl.volume
            wait(900)
            check("fade-out stop", 0 <= mid < 60 and pl.state == "stop" and pl.volume == 60
                  and not pl.fading)
            # karaoke: opens, uses the beat tracker while shown, draws the wipe
            from zebamp import lyricsync as S
            song_t = pl.elapsed
            # lyrics given beforehand: no lookup on lrclib.net from the tests
            app.karaoke_model().state = S.LyricsState(
                uri=(pl.song or {}).get("file"),
                lyrics=S.Lyrics(lines=[(song_t - 1.0, "Una línea de prueba"), (song_t + 30, "la siguiente")],
                                synced=True))
            app.show_karaoke()
            wait()
            kw = app._karaoke
            check("karaoke open", kw.isVisible())
            check("karaoke wants the beat tracker", kw in app.beat._users)
            kw.resize(640, 360)
            img = kw.grab().toImage()
            colors = {img.pixel(x, y) for x in range(0, 640, 4) for y in range(150, 210, 3)}
            check("karaoke draws sung and unsung colours", len(colors) > 5)
            kw.model.nudge(0.5)
            check("karaoke nudge shifts the timing", kw.model.state.timing.offset == -0.5)
            kw.close()
            wait()
            check("karaoke releases the beat tracker", kw not in app.beat._users)
        finally:
            pl.stop()
            wait()
            app.quit()
        self.assertEqual(fails, [])


if __name__ == "__main__":
    unittest.main()
