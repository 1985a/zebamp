"""Tempo (BPM), beat phase and onset detection from the audio Zebamp already
reads for the visualiser.  Pure numpy, no GUI: tested with synthetic tracks
in tests/test_beat.py.

How it works, in three layers:

1. **Onset envelope.**  The audio is cut into hops of 512 samples (~12 ms).
   Each hop's spectrum is compared with the previous one: the positive change
   of log-magnitude ("spectral flux") is large when something new starts (a
   drum hit, a chord).  The same is done for three bands, giving kick
   (< 150 Hz), snare (1-4 kHz, where claps and snare noise live) and hi-hat
   (> 6 kHz).
   The envelope the tempo is read from adds the four fluxes, each scaled by
   its own recent peak: averaged over all frequencies a snare would drown the
   kick (only a handful of low bins), and the kick is what marks every beat.
2. **Tempo.**  Every second, the last ~8 s of that envelope are smoothed and
   autocorrelated: a steady beat makes the envelope repeat every beat period.
   Kick and snare together repeat every *two* beats, so half the tempo always
   scores well too; like DJ software the result is folded into 78-160 BPM
   (doubling or halving only when that octave also has a pulse).  The peak
   is refined with a parabola for fractional BPM, and the reading is smoothed
   so it does not jump between estimates.
3. **Phase.**  A comb of pulses one period apart is slid over the recent
   envelope; the offset that lines up best with the hits says where the
   beats fall.  A clock then ticks beats on its own and is nudged towards
   that offset, so beats keep coming through a quiet bar.  For effects that
   must land exactly on a hit, use the onset values (kick, snare…), not the
   beat clock.

Cost: about 20 µs per 12 ms hop plus one small FFT per second.  It runs only
while something shows the result (see :class:`BeatService` in the app).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

HOP = 512
NFFT = 1024
MIN_BPM, MAX_BPM = 60.0, 200.0     # periods searched
PRIOR_BPM, PRIOR_OCTAVES = 120.0, 0.35   # where beats usually are, and how wide
HISTORY_S = 8.0           # envelope kept for the tempo estimate
ESTIMATE_EVERY_S = 1.0
SURE_ON, SURE_OFF = 0.45, 0.3      # `sure` turns on above, off below
LEVEL_GAIN = 2000.0               # log compression knee, relative to the music's peak level
LEVEL_FALL = 0.5 ** (1 / (10 * 44100 / 512))   # the level reference halves in ~10 s
PULSE_DECAY_S = 0.15      # beat_pulse fades out over this time
ONSET_DECAY_S = 0.10


@dataclass
class BeatState:
    """What the tracker knows right now (the same names MilkDrop 3 uses)."""

    bpm: float = 0.0          # 0 = no steady beat found yet
    conf: float = 0.0         # 0..1: how sure the tracker is about a steady beat
    sure: bool = False        # conf with hysteresis, for displays (no flicker)
    pulse: float = 0.0        # 1 on each beat, fading to 0 in ~0.15 s
    phase: float = 0.0        # 0 on the beat → 1 just before the next
    count: int = 0            # beats since the tracker started
    bar_phase: float = 0.0    # progress through a 4-beat bar
    onset: float = 0.0        # any new hit, fading in ~0.1 s
    kick: float = 0.0
    snare: float = 0.0
    hat: float = 0.0


class BeatTracker:
    def __init__(self, rate: int = 44100):
        self.rate = int(rate) or 44100
        self.env_rate = self.rate / HOP                    # envelope samples per second
        self._window = np.hanning(NFFT).astype(np.float32)
        self._level = 0.0          # loudest recent spectrum bin: the volume reference
        freqs = np.fft.rfftfreq(NFFT, 1.0 / self.rate)
        self._bands = {
            "kick": (freqs >= 30) & (freqs < 150),
            "snare": (freqs >= 1000) & (freqs < 4000),
            "hat": freqs >= 6000,
        }
        self._tail = np.zeros(NFFT - HOP, dtype=np.float32)   # overlap with the next hop
        self._prev_mag: np.ndarray | None = None
        self._prev_band = dict.fromkeys(self._bands, 0.0)
        n = int(HISTORY_S * self.env_rate)
        self._env = np.zeros(n, dtype=np.float32)
        self._env_len = 0                                  # valid samples in _env
        self._since_estimate = 0
        # adaptive scale for the 0..1 onset outputs: a slowly falling peak
        self._peak = {"onset": 1e-3, "kick": 1e-3, "snare": 1e-3, "hat": 1e-3}
        self._candidate: tuple[float, int] | None = None   # (bpm, agreeing estimates)
        self._hops = 0                                     # hops processed (the clock)
        self._next_beat = math.inf                         # hop index of the next beat
        self._last_beat = 0.0
        self.state = BeatState()

    # ------------------------------------------------------------ input
    def reset(self):
        """Forget everything (new song, seek): the old tempo no longer applies."""
        self.__init__(self.rate)

    def feed(self, samples: np.ndarray):
        """Mono float samples in -1..1, any length."""
        if samples is None or len(samples) == 0:
            return
        data = np.concatenate((self._tail, np.asarray(samples, dtype=np.float32)))
        n_hops = (len(data) - (NFFT - HOP)) // HOP
        if n_hops <= 0:
            self._tail = data
            return
        frames = np.lib.stride_tricks.sliding_window_view(data, NFFT)[::HOP][:n_hops]
        self._tail = data[n_hops * HOP:]
        raw = np.abs(np.fft.rfft(frames * self._window, axis=1))
        # Compress relative to the music's own level, not to full scale: MPD's
        # software volume scales the samples, and with a fixed scale a quiet
        # volume reads a different (often octave) tempo than a loud one.
        peaks = raw.max(axis=1)
        mags = np.empty_like(raw)
        for i, (row, peak) in enumerate(zip(raw, peaks, strict=True)):
            self._level = max(float(peak), self._level * LEVEL_FALL)
            mags[i] = np.log1p(LEVEL_GAIN * row / max(self._level, 1e-9))
        for mag in mags:
            self._hop(mag)

    def _hop(self, mag: np.ndarray):
        prev = self._prev_mag if self._prev_mag is not None else mag
        flux = float(np.maximum(mag - prev, 0.0).mean())
        self._prev_mag = mag
        bands = {}
        for name, mask in self._bands.items():
            level = float(mag[mask].mean())
            bands[name] = max(0.0, level - self._prev_band[name])
            self._prev_band[name] = level
        self._update_outputs(flux, bands)
        pk = self._peak
        self._push_env(flux / pk["onset"] + bands["kick"] / pk["kick"]
                       + bands["snare"] / pk["snare"] + 0.5 * bands["hat"] / pk["hat"])
        self._hops += 1
        self._since_estimate += 1
        if self._since_estimate >= ESTIMATE_EVERY_S * self.env_rate:
            self._since_estimate = 0
            self._estimate()
            self._set_sure()
        self._tick()

    def _push_env(self, value: float):
        env = self._env
        env[:-1] = env[1:]
        env[-1] = value
        self._env_len = min(len(env), self._env_len + 1)

    # ---------------------------------------------------------- outputs
    def _update_outputs(self, flux: float, bands: dict):
        s = self.state
        hop_s = 1.0 / self.env_rate
        onset_fade = math.exp(-hop_s / ONSET_DECAY_S * 3)     # ~5 % left after the decay time
        for name, value in (("onset", flux), *bands.items()):
            peak = max(value, self._peak[name] * (1 - hop_s / 10.0), 1e-3)
            self._peak[name] = peak
            level = value / peak
            level = level if level > 0.3 else 0.0             # ignore the noise floor
            setattr(s, name, max(level, getattr(s, name) * onset_fade))
        s.pulse *= math.exp(-hop_s / PULSE_DECAY_S * 3)

    def _tick(self):
        s = self.state
        if s.bpm <= 0:
            s.phase = s.bar_phase = 0.0
            return
        period = self.env_rate * 60.0 / s.bpm
        if self._hops >= self._next_beat:
            self._last_beat = self._next_beat
            self._next_beat += period
            if self._next_beat <= self._hops:                  # fell far behind: realign
                self._next_beat = self._hops + period
            s.count += 1
            s.pulse = 1.0
        s.phase = min(1.0, max(0.0, (self._hops - self._last_beat) / period))
        s.bar_phase = ((s.count - 1) % 4 + s.phase) / 4.0 if s.count else 0.0

    # ------------------------------------------------------------ tempo
    _SMOOTH = np.hanning(9) / np.hanning(9).sum()     # ~100 ms: peaks meet between hops

    def _estimate(self):
        n = self._env_len
        if n < 4 * self.env_rate:                 # need a few seconds first
            return
        env = np.convolve(self._env[-n:].astype(np.float64), self._SMOOTH, "same")
        local = max(3, int(0.5 * self.env_rate))  # remove the slow loudness swell
        env = env - np.convolve(env, np.ones(local) / local, "same")
        energy = float((env * env).sum())
        if energy <= 1e-12:                       # silence
            self._decay_confidence()
            return
        size = 1 << int(math.ceil(math.log2(2 * n)))
        spec = np.fft.rfft(env, size)
        acf = np.fft.irfft(spec * np.conj(spec), size)[:n] / energy
        lo = int(self.env_rate * 60.0 / MAX_BPM)
        hi = min(n // 2 - 2, int(math.ceil(self.env_rate * 60.0 / MIN_BPM)))
        lags = np.arange(lo, hi + 1)
        lag, height = self._refine(acf, self._pick(acf, lags))
        bpm = self.env_rate * 60.0 / lag
        conf = float(np.clip(height / 0.35, 0.0, 1.0))
        if conf < 0.15:
            self._decay_confidence()
            return
        current = 0.0
        if self.state.bpm:
            current = self._refine(acf, self.env_rate * 60.0 / self.state.bpm)[1]
        self._accept(bpm, conf, clearly_better=height > 1.15 * current)
        self._align_phase()

    def _pick(self, acf: np.ndarray, lags: np.ndarray) -> float:
        """The beat period among the autocorrelation's peaks.

        Music repeats at many periods at once: the bar, the beat, its halves
        and, with a swing or triplet feel, its thirds, so the highest peak is
        often 3/2, 3/4 or 2x the beat.  Each peak is weighed by how usual its
        tempo is (a log-normal prior around PRIOR_BPM), as standard trackers
        do; plain octave folding cannot fix a 3:4 reading."""
        a = acf[lags]
        peak = (a[1:-1] >= a[:-2]) & (a[1:-1] >= a[2:]) & (a[1:-1] > 0.1)
        cand = lags[1:-1][peak]
        if len(cand) == 0:
            return float(lags[int(np.argmax(a))])
        bpm = self.env_rate * 60.0 / cand
        prior = np.exp(-0.5 * (np.log2(bpm / PRIOR_BPM) / PRIOR_OCTAVES) ** 2)
        return float(cand[int(np.argmax(acf[cand] * prior))])

    @staticmethod
    def _refine(acf: np.ndarray, lag: float) -> tuple[float, float]:
        """Exact peak near `lag`: the highest of ±2 lags, then a parabola."""
        i0 = int(round(lag))
        lo, hi = max(1, i0 - 2), min(len(acf) - 2, i0 + 2)
        i = lo + int(np.argmax(acf[lo:hi + 1]))
        a, b, c = acf[i - 1], acf[i], acf[i + 1]
        denom = a - 2 * b + c
        frac = 0.5 * (a - c) / denom if denom < 0 else 0.0
        return i + max(-0.5, min(0.5, frac)), float(b)

    def _set_sure(self):
        s = self.state
        s.sure = s.bpm > 0 and (s.conf >= SURE_ON or (s.sure and s.conf >= SURE_OFF))

    def _decay_confidence(self):
        s = self.state
        s.conf *= 0.6
        if s.conf < 0.1:
            s.bpm = 0.0
            self._next_beat = math.inf
            self._candidate = None

    def _accept(self, bpm: float, conf: float, clearly_better: bool = True):
        """Smooth the reading: small changes blend in; a new tempo must beat
        the current one clearly in three estimates in a row (rhythms with a
        3:4 feel would otherwise flip between two readings)."""
        s = self.state
        s.conf = 0.7 * s.conf + 0.3 * conf if s.bpm else conf
        if s.bpm and abs(bpm - s.bpm) / s.bpm < 0.04:
            s.bpm = 0.8 * s.bpm + 0.2 * bpm
            self._candidate = None
            return
        if not clearly_better:
            self._candidate = None
            return
        if self._candidate and abs(bpm - self._candidate[0]) / self._candidate[0] < 0.04:
            agree = self._candidate[1] + 1
        else:
            agree = 1
        self._candidate = (bpm, agree)
        if not s.bpm or agree >= 3:
            s.bpm = bpm
            self._candidate = None

    def _align_phase(self):
        """Slide a comb of beats over the last 8 s of (smoothed) envelope;
        move the beat clock most of the way to the offset that matches the
        hits best.  Compared on real songs with aubio's beat tracker, this
        did as well as a phase-locked loop on single onsets, and is simpler."""
        s = self.state
        if s.bpm <= 0:
            return
        period = self.env_rate * 60.0 / s.bpm
        span = int(min(self._env_len, 8 * self.env_rate))
        recent = np.convolve(self._env[-span:], self._SMOOTH, "same")
        teeth = int(span // period)
        if teeth < 2:
            return
        offsets = np.arange(int(period))
        # positions (counted back from the newest sample) of every tooth for every offset
        pos = span - 1 - np.round(offsets[:, None] + np.arange(teeth)[None, :] * period).astype(int)
        pos = np.clip(pos, 0, span - 1)
        best = int(np.argmax(recent[pos].sum(axis=1)))
        last_hit = self._hops - 1 - best                    # hop index of the newest beat
        target = last_hit + period
        while target <= self._hops:
            target += period
        if not math.isfinite(self._next_beat):
            self._next_beat = target
            self._last_beat = target - period
            return
        # error in (-period/2, period/2]; correct 70 % per estimate
        err = (target - self._next_beat + period / 2) % period - period / 2
        self._next_beat += 0.7 * err
