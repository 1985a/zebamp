"""Speed-related logic: MilkDrop's automatic quality and the analyser's
vectorised column reduction."""
import unittest

import numpy as np

from zebamp.milkdrop import AutoQuality
from zebamp.vis import Analyzer


def run(aq: AutoQuality, cost: float, seconds: float, start: float = 0.0, fps=None) -> float:
    """Feed `seconds` of frames at the controller's current rate."""
    t = start
    end = start + seconds
    while t < end:
        t += 1.0 / (fps or aq.fps)
        aq.frame(cost, t)
    return t


class AutoQualityTest(unittest.TestCase):
    def test_slow_machine_lowers_pixels_then_fps(self):
        aq = AutoQuality(60)
        start = aq.pixels
        run(aq, cost=0.030, seconds=60)        # 30 ms per frame: hopeless at 60 fps
        self.assertLess(aq.pixels, start)
        self.assertEqual(aq.pixels, AutoQuality.MIN_PIXELS)
        self.assertEqual(aq.fps, 30)

    def test_fast_machine_raises_to_the_cap(self):
        aq = AutoQuality(60, pixels=400_000)
        run(aq, cost=0.001, seconds=120)
        self.assertEqual(aq.pixels, AutoQuality.MAX_PIXELS)
        self.assertEqual(aq.fps, 60)

    def test_comfortable_load_is_left_alone(self):
        aq = AutoQuality(60)
        start = aq.pixels
        run(aq, cost=0.008, seconds=60)        # ~half of a 16.7 ms frame
        self.assertEqual((aq.pixels, aq.fps), (start, 60))

    def test_frames_arriving_late_count_as_overload(self):
        # cheap frames but the timer only manages 40 of 60 fps (busy compositor…)
        aq = AutoQuality(60)
        start = aq.pixels
        run(aq, cost=0.002, seconds=10, fps=40)
        self.assertLess(aq.pixels, start)

    def test_recovers_fps_before_pixels(self):
        aq = AutoQuality(60)
        t = run(aq, cost=0.030, seconds=60)
        self.assertEqual(aq.fps, 30)
        run(aq, cost=0.001, seconds=20, start=t)
        self.assertEqual(aq.fps, 60)
        self.assertLess(aq.pixels, 400_000)    # only a step or two of pixels back so far

    def test_small_window_caps_the_budget(self):
        aq = AutoQuality(60)
        aq.cap = 300_000                        # a 640x480 window
        run(aq, cost=0.030, seconds=8)
        self.assertLess(aq.pixels, 300_000)     # the first step already shows
        aq2 = AutoQuality(60, pixels=200_000)
        aq2.cap = 300_000
        run(aq2, cost=0.001, seconds=120)
        self.assertEqual(aq2.pixels, 300_000)   # no endless "raises" past the window

    def test_waits_between_changes(self):
        aq = AutoQuality(60)
        changes = 0
        t = 0.0
        while t < 10:
            t += 1 / 60
            changes += aq.frame(0.030, t)
        # 3 s settle, then one verdict every ≥2 s, each followed by 3 s settle
        self.assertLessEqual(changes, 2)


class AnalyzerTest(unittest.TestCase):
    def test_column_max_matches_the_plain_loop(self):
        a = Analyzer()
        rng = np.random.default_rng(3)
        spec = np.abs(rng.standard_normal(512)).astype(np.float32)
        e = a._edges
        expected = np.array([spec[int(e[i]):max(int(e[i]) + 1, int(np.ceil(e[i + 1])))].max()
                             for i in range(a.width)], dtype=np.float32)
        np.testing.assert_array_equal(spec[a._bin_idx].max(axis=1), expected)

    def test_short_input_still_works(self):
        a = Analyzer()
        a.process(np.zeros(300, dtype=np.float32))
        self.assertEqual(a.scope.shape, (a.width,))


if __name__ == "__main__":
    unittest.main()


class PausedFreezeTest(unittest.TestCase):
    """MilkDrop keeps the last frame while MPD is paused or stopped (projectM
    animates by the clock, so it would go on moving without sound)."""

    def tick_draws(self, state, ops=(), wake=0.0):
        from types import SimpleNamespace

        from zebamp.milkdrop import MilkdropWindow
        drew = []
        win = SimpleNamespace(
            isVisible=lambda: True, isMinimized=lambda: False,
            app=SimpleNamespace(vis=SimpleNamespace(reader=None), player=SimpleNamespace(state=state)),
            _img=object(), _gl_ops=list(ops), _wake_until=wake,
            _init_gl=lambda: drew.append(True) and False,   # stop right after the decision
            timer=SimpleNamespace(stop=lambda: None), update=lambda: None)
        MilkdropWindow._tick(win)
        return bool(drew)

    def test_frozen_while_paused_or_stopped(self):
        self.assertFalse(self.tick_draws("pause"))
        self.assertFalse(self.tick_draws("stop"))
        self.assertTrue(self.tick_draws("play"))

    def test_a_preset_change_while_paused_is_still_drawn(self):
        import time
        self.assertTrue(self.tick_draws("pause", ops=[lambda: None]))
        self.assertTrue(self.tick_draws("pause", wake=time.monotonic() + 2))
