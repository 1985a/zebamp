"""Beat tracker against synthetic tracks whose tempo and beat times are known."""
import time
import unittest

import numpy as np

from zebamp.beat import BeatTracker

RATE = 44100


def drum_track(bpm: float, seconds: float, seed=0, noise=0.02, hats=True, offset=0.0):
    """Kick on every beat, snare on 2 and 4, hi-hats on the off-beats, over noise.
    Returns (samples, beat times in s)."""
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    out = rng.standard_normal(n).astype(np.float32) * noise
    period = 60.0 / bpm
    t = np.arange(int(0.25 * RATE)) / RATE
    kick = (np.sin(2 * np.pi * 55 * t) * np.exp(-t * 18)).astype(np.float32)
    snare = (rng.standard_normal(len(t)) * np.exp(-t * 30)).astype(np.float32) * 0.5
    hat = np.diff(rng.standard_normal(len(t) + 1)).astype(np.float32) * np.exp(-t * 80) * 0.15
    beats = []
    k = 0
    while offset + k * period < seconds - 0.3:
        at = offset + k * period
        beats.append(at)
        i = int(at * RATE)
        out[i:i + len(t)] += kick
        if k % 2 == 1:
            out[i:i + len(t)] += snare
        if hats:
            j = int((at + period / 2) * RATE)
            out[j:j + len(t)] += hat[:max(0, min(len(t), n - j))]
        k += 1
    return np.clip(out, -1, 1), np.array(beats)


def triplet_track(bpm: float, seconds: float, seed=0, kick=0.3):
    """A ride on every triplet and a soft kick on the beat: the music repeats
    every third of a beat, so the autocorrelation peaks at 2/3 and 4/3 of the
    beat about as high as at the beat (shuffle, swing, 12/8 feels)."""
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    out = rng.standard_normal(n).astype(np.float32) * 0.02
    period = 60.0 / bpm
    t = np.arange(int(0.2 * RATE)) / RATE
    kick_s = (np.sin(2 * np.pi * 55 * t) * np.exp(-t * 18)).astype(np.float32)
    ride = np.diff(rng.standard_normal(len(t) + 1)).astype(np.float32) * np.exp(-t * 40) * 0.5
    k = 0
    while k * period / 3 < seconds - 0.3:
        i = int(k * period / 3 * RATE)
        out[i:i + len(t)] += ride
        if k % 3 == 0:
            out[i:i + len(t)] += kick_s * kick
        k += 1
    return np.clip(out, -1, 1)


def feed_in_bursts(tracker: BeatTracker, samples, burst=1024, on_hop=None):
    """Feed like the visualiser does (MPD writes ~1000 frames at a time)."""
    beats = []
    count = tracker.state.count
    for i in range(0, len(samples), burst):
        tracker.feed(samples[i:i + burst])
        if tracker.state.count != count:
            count = tracker.state.count
            beats.append((i + burst) / RATE)
    return beats


class TempoTest(unittest.TestCase):
    def test_volume_does_not_change_the_reading(self):
        # MPD's software volume scales the samples: 100 %, 25 % and 5 % must
        # agree (with a held chord under the drums a fixed log scale read 65)
        drums, _ = drum_track(98, 14, seed=4)
        t = np.arange(len(drums)) / RATE
        chord = 0.3 * np.sin(2 * np.pi * 110 * t) + 0.2 * np.sin(2 * np.pi * 165 * t)
        samples = np.clip(drums * 0.7 + chord, -1, 1).astype(np.float32)
        readings = []
        for gain in (1.0, 0.25, 0.05):
            tr = BeatTracker(RATE)
            feed_in_bursts(tr, samples * gain)
            readings.append(round(tr.state.bpm))
        self.assertEqual(len(set(readings)), 1, readings)
        self.assertAlmostEqual(readings[0], 98, delta=2)

    def test_sure_does_not_flicker_around_the_threshold(self):
        tr = BeatTracker(RATE)
        st = tr.state
        st.bpm = 100.0
        seen = []
        for conf in (0.2, 0.5, 0.38, 0.42, 0.36, 0.41, 0.25, 0.4):
            st.conf = conf
            tr._set_sure()
            seen.append(st.sure)
        self.assertEqual(seen, [False, True, True, True, True, True, False, False])

    def test_triplet_feel_is_not_read_as_three_quarters(self):
        for bpm, kick in ((112, 0.2), (116, 0.4), (120, 0.3)):
            tr = BeatTracker(RATE)
            feed_in_bursts(tr, triplet_track(bpm, 16, seed=bpm, kick=kick))
            self.assertAlmostEqual(tr.state.bpm, bpm, delta=bpm * 0.03,
                                   msg=f"{bpm} BPM in triplets read as {tr.state.bpm:.1f}")

    def check_tempo(self, bpm, seconds=12, **kw):
        tr = BeatTracker(RATE)
        samples, _ = drum_track(bpm, seconds, **kw)
        feed_in_bursts(tr, samples)
        self.assertAlmostEqual(tr.state.bpm, bpm, delta=bpm * 0.015,
                               msg=f"expected {bpm}, got {tr.state.bpm:.2f}")
        self.assertGreater(tr.state.conf, 0.5)
        return tr

    def test_common_tempos(self):
        for bpm in (90, 100, 120, 128, 140, 150):
            with self.subTest(bpm=bpm):
                self.check_tempo(bpm)

    def test_fractional_tempo(self):
        tr = self.check_tempo(127.8, seconds=16)
        self.assertAlmostEqual(tr.state.bpm, 127.8, delta=0.8)

    def test_kick_only(self):
        self.check_tempo(110, hats=False)

    def test_noisy_track(self):
        self.check_tempo(124, noise=0.15)

    def test_silence_has_no_tempo(self):
        tr = BeatTracker(RATE)
        feed_in_bursts(tr, np.zeros(RATE * 10, dtype=np.float32))
        self.assertEqual(tr.state.bpm, 0.0)
        self.assertEqual(tr.state.count, 0)

    def test_white_noise_has_no_confident_tempo(self):
        tr = BeatTracker(RATE)
        rng = np.random.default_rng(5)
        feed_in_bursts(tr, (rng.standard_normal(RATE * 10) * 0.3).astype(np.float32))
        self.assertTrue(tr.state.bpm == 0.0 or tr.state.conf < 0.5,
                        f"bpm {tr.state.bpm:.1f} conf {tr.state.conf:.2f}")

    def test_follows_a_tempo_change(self):
        tr = BeatTracker(RATE)
        a, _ = drum_track(128, 12)
        b, _ = drum_track(100, 14, seed=1)
        feed_in_bursts(tr, np.concatenate((a, b)))
        self.assertAlmostEqual(tr.state.bpm, 100, delta=1.5)


class PhaseTest(unittest.TestCase):
    def test_beats_land_on_the_kicks(self):
        bpm = 120
        tr = BeatTracker(RATE)
        samples, truth = drum_track(bpm, 20, offset=0.13)
        ticks = np.array(feed_in_bursts(tr, samples, burst=512))
        late = ticks[ticks > 12]                      # once it has settled
        self.assertGreater(len(late), 10)
        period = 60.0 / bpm
        # distance from each tick to the nearest real beat, wrapped to ±period/2
        err = np.array([((t - truth[np.argmin(abs(truth - t))]) + period / 2) % period - period / 2
                        for t in late])
        # ticks come at hop resolution plus the burst size: allow ~60 ms
        self.assertLess(np.median(np.abs(err)), 0.06, f"errors {np.round(err, 3)}")

    def test_bar_phase_and_pulse(self):
        tr = BeatTracker(RATE)
        samples, _ = drum_track(120, 12)
        feed_in_bursts(tr, samples)
        s = tr.state
        self.assertGreater(s.count, 4)
        self.assertTrue(0.0 <= s.phase <= 1.0 and 0.0 <= s.bar_phase <= 1.0)
        self.assertTrue(0.0 <= s.pulse <= 1.0)

    def test_onsets_by_band(self):
        tr = BeatTracker(RATE)
        samples, _ = drum_track(120, 6)
        kicks = snares = hats = 0.0
        for i in range(0, len(samples), 512):
            tr.feed(samples[i:i + 512])
            kicks = max(kicks, tr.state.kick)
            snares = max(snares, tr.state.snare)
            hats = max(hats, tr.state.hat)
        self.assertGreater(kicks, 0.5)
        self.assertGreater(snares, 0.5)
        self.assertGreater(hats, 0.5)


class CostTest(unittest.TestCase):
    def test_cheap_enough_for_any_machine(self):
        tr = BeatTracker(RATE)
        samples, _ = drum_track(120, 10)
        t = time.perf_counter()
        feed_in_bursts(tr, samples)
        spent = time.perf_counter() - t
        # 10 s of audio must take well under 1 % of that on this machine;
        # a slow machine (10x) then stays under ~5 %.
        self.assertLess(spent, 0.5, f"{spent * 1000:.0f} ms for 10 s of audio")


if __name__ == "__main__":
    unittest.main()
