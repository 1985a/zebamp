"""The quality a music file says it has: codec, bitrate, bits and sample rate.

Read from the file's own headers with mutagen (a few ms, no decoding), so the
search can tell apart the copies of one song: «MP3 128 kbps» from
«MP3 320 kbps» or «FLAC 16/44,1 kHz».  Each gets a level (low, medium, high,
lossless, hi-res) for a coloured mark.  What a file *says* is not always the
truth (a FLAC made from an MP3 says «FLAC»): the spectrogram (Alt+Q,
audioquality.py) tells that.

`grade_from_info()` and `grade_from_mpd()` are pure and tested;
`read_grade()` opens the file; `QualityReader` reads in the background, only
the files asked for (the rows on screen), newest first.
"""
from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

from .i18n import tr

log = logging.getLogger(__name__)

LOW, MEDIUM, HIGH, LOSSLESS, HIRES = "low", "medium", "high", "lossless", "hires"
TIER_NAMES = {LOW: tr("Calidad baja"), MEDIUM: tr("Calidad media"), HIGH: tr("Calidad alta"),
              LOSSLESS: tr("Sin pérdida"), HIRES: tr("Alta resolución")}
TIER_COLORS = {LOW: "#e04848", MEDIUM: "#e0a020", HIGH: "#3cb043",
               LOSSLESS: "#3c8ce0", HIRES: "#a060e0"}
TIER_ORDER = {"": 0, LOW: 1, MEDIUM: 2, HIGH: 3, LOSSLESS: 4, HIRES: 5}

LOSSLESS_CODECS = {"FLAC", "ALAC", "WAV", "AIFF", "APE", "WV", "TTA", "TAK", "OFR", "DSD", "WMA LOSSLESS"}
# kbps from which a lossy codec is (high, medium); below is low.  Efficient
# codecs sound as good with fewer kbps.  MP3 VBR V0 averages ~230-260 kbps.
LOSSY_LEVELS = {"MP3": (224, 160), "MP2": (256, 192), "WMA": (256, 160), "AC3": (384, 224),
                "AAC": (192, 128), "OGG": (192, 128), "MPC": (192, 128), "OPUS": (128, 80)}
DEFAULT_LEVELS = (256, 160)
# encoders land a little under the nominal rate (a «128 kbps» AAC measures
# 127): a file within this fraction below a threshold still reaches it
LEVEL_SLACK = 0.03

EXTENSION_CODECS = {
    "mp3": "MP3", "mp2": "MP2", "flac": "FLAC", "oga": "OGG", "ogg": "OGG", "opus": "OPUS",
    "wma": "WMA", "aac": "AAC", "wav": "WAV", "aif": "AIFF", "aiff": "AIFF", "ape": "APE",
    "wv": "WV", "tta": "TTA", "tak": "TAK", "ofr": "OFR", "dsf": "DSD", "dff": "DSD",
    "mpc": "MPC", "ac3": "AC3", "m4a": "M4A", "mp4": "M4A", "m4b": "M4A",
}


@dataclass(frozen=True)
class Grade:
    codec: str = ""             # «MP3», «FLAC», «AAC»… ("" = not known)
    kbps: int = 0
    vbr: bool = False
    sample_rate: int = 0        # Hz
    bits: int = 0               # bits per sample (lossless and PCM)
    channels: int = 0
    approx: bool = False        # kbps worked out from the file size
    tier: str = ""              # LOW … HIRES, "" = no judgement possible

    @property
    def lossless(self) -> bool:
        return self.codec in LOSSLESS_CODECS

    @property
    def text(self) -> str:
        """Short form for a list column: «MP3 128 kbps», «FLAC 24/96 kHz»."""
        if self.lossless:
            if self.codec == "DSD" and self.sample_rate:
                return f"DSD{self.sample_rate // 44100}"
            rate = khz(self.sample_rate)
            if self.bits and rate:
                return f"{self.codec} {self.bits}/{rate} kHz"
            return f"{self.codec} {rate} kHz" if rate else self.codec
        if self.kbps:
            return f"{self.codec} {'≈' if self.approx else ''}{self.kbps} kbps{' VBR' if self.vbr else ''}"
        return self.codec

    @property
    def detail(self) -> str:
        """Long form for a tooltip: everything known, then the level."""
        parts = [self.codec]
        if self.sample_rate:
            parts.append(f"{khz(self.sample_rate)} kHz")
        if self.bits and self.codec != "DSD":
            parts.append(f"{self.bits} bits")
        if self.channels:
            parts.append({1: "mono", 2: tr("estéreo")}.get(self.channels,
                                                           tr("{0} canales").format(self.channels)))
        if self.kbps:
            mode = tr(" (variable)") if self.vbr else ""
            parts.append(f"{'≈' if self.approx else ''}{self.kbps} kbps{mode}")
        line = " · ".join(p for p in parts if p)
        if self.tier:
            line += " — " + TIER_NAMES[self.tier]
        return line


def khz(rate: int) -> str:
    """44100 -> «44,1»; 48000 -> «48»."""
    return f"{rate / 1000:g}".replace(".", tr(",")) if rate else ""


def tier_of(codec: str, kbps: int, bits: int, sample_rate: int) -> str:
    if codec in LOSSLESS_CODECS:
        if codec == "DSD" or bits > 16 or sample_rate > 48000:
            return HIRES
        return LOSSLESS
    if not codec or kbps <= 0:
        return ""
    high, medium = (t * (1 - LEVEL_SLACK) for t in LOSSY_LEVELS.get(codec, DEFAULT_LEVELS))
    return HIGH if kbps >= high else MEDIUM if kbps >= medium else LOW


def make_grade(codec: str, kbps: int = 0, vbr: bool = False, sample_rate: int = 0, bits: int = 0,
               channels: int = 0, approx: bool = False) -> Grade:
    lossless = codec in LOSSLESS_CODECS
    # bits per sample mean nothing in a lossy file (mutagen says 16 for AAC)
    return Grade(codec=codec, kbps=0 if lossless else max(0, int(kbps)), vbr=vbr and not lossless,
                 sample_rate=sample_rate, bits=bits if lossless else 0, channels=channels,
                 approx=approx and not lossless,
                 tier=tier_of(codec, 0 if lossless else kbps, bits, sample_rate))


def _mp4_codec(codec: str) -> str:
    codec = (codec or "").lower()
    if codec == "alac":
        return "ALAC"
    if codec.startswith("mp4a.40") or codec == "mp4a":
        return "AAC"
    if codec in ("mp4a.69", "mp4a.6b"):
        return "MP3"
    if codec == "ac-3":
        return "AC3"
    return codec.upper()


def codec_of(kind: str, info) -> str:
    """Codec name from mutagen's file class name and its info object."""
    if kind in ("MP3", "EasyMP3"):
        return {1: "MP1", 2: "MP2"}.get(getattr(info, "layer", 3), "MP3")
    if kind in ("MP4", "EasyMP4"):
        return _mp4_codec(getattr(info, "codec", ""))
    if kind == "ASF":
        return "WMA LOSSLESS" if "lossless" in (getattr(info, "codec_name", "") or "").lower() else "WMA"
    return {"FLAC": "FLAC", "OggFLAC": "FLAC", "OggVorbis": "OGG", "OggOpus": "OPUS",
            "OggSpeex": "SPEEX", "WAVE": "WAV", "AIFF": "AIFF", "MonkeysAudio": "APE",
            "WavPack": "WV", "TrueAudio": "TTA", "TAK": "TAK", "OptimFROG": "OFR",
            "Musepack": "MPC", "AAC": "AAC", "AC3": "AC3", "DSF": "DSD", "DSDIFF": "DSD"}.get(kind, "")


def grade_from_info(kind: str, info, file_size: int = 0, tag_bytes: int = 0) -> Grade | None:
    """Grade from what mutagen read.  `file_size` and `tag_bytes` (embedded
    pictures and such) give an estimate of the bitrate when the headers do
    not say it."""
    codec = codec_of(kind, info)
    if not codec:
        return None
    length = float(getattr(info, "length", 0) or 0)
    bps = int(getattr(info, "bitrate", 0) or 0)
    approx = False
    if kind == "OggVorbis" and length > 0 and file_size > tag_bytes:
        # Vorbis headers carry the *nominal* rate the encoder aimed at; the
        # real average (VBR) can be far from it.  The file size tells it
        # (Ogg framing is ~1 %, pictures are left out).
        bps = int((file_size - tag_bytes) * 8 / length)
    elif bps <= 0 and length > 0 and file_size > tag_bytes:
        bps = int((file_size - tag_bytes) * 8 / length)
        approx = True
    mode = str(getattr(info, "bitrate_mode", "") or "")
    return make_grade(codec, kbps=round(bps / 1000), vbr=mode.endswith(("VBR", "ABR")),
                      sample_rate=int(getattr(info, "sample_rate", 0) or 0),
                      bits=int(getattr(info, "bits_per_sample", 0) or 0),
                      channels=int(getattr(info, "channels", 0) or 0), approx=approx)


def parse_mpd_format(fmt: str) -> tuple[int, int, int]:
    """MPD's «44100:16:2» -> (44100, 16, 2); «f» (float) is 32 bits; zeros
    for what is missing or unreadable (DSD «dsd64:2» gives its rate)."""
    parts = (fmt or "").split(":")
    if len(parts) < 2:
        return 0, 0, 0
    if len(parts) >= 3:
        rate_s, bits_s, chans_s = parts[:3]
    else:                                   # «dsd64:2»: no bits field
        rate_s, bits_s, chans_s = parts[0], "", parts[1]
    if rate_s.lower().startswith("dsd"):
        try:
            return int(rate_s[3:]) * 44100, 1, int(chans_s or 0)
        except ValueError:
            return 0, 0, 0
    try:
        rate = int(rate_s)
    except ValueError:
        return 0, 0, 0
    bits = 32 if bits_s == "f" else int(bits_s) if bits_s.isdigit() else 0
    chans = int(chans_s) if chans_s.isdigit() else 0
    return rate, bits, chans


def grade_from_mpd(uri: str, fmt: str = "") -> Grade | None:
    """What can be said without the file (MPD on another computer): the
    codec from the extension and, for lossless files, MPD's audio format.
    A lossy file gets no level: its bitrate is not known."""
    ext = os.path.splitext(uri.split("?")[0])[1].lstrip(".").lower()
    codec = EXTENSION_CODECS.get(ext, "")
    if not codec:
        return None
    rate, bits, chans = parse_mpd_format(fmt)
    if codec in LOSSLESS_CODECS:
        return make_grade(codec, sample_rate=rate, bits=bits, channels=chans)
    return Grade(codec=codec, sample_rate=rate, channels=chans)


def _picture_bytes(tags) -> int:
    """Bytes of pictures in Vorbis comments (Ogg): they count in the file
    size, not in the audio."""
    try:
        return sum(len(v) for v in (tags.get("metadata_block_picture") or []))
    except Exception:       # any odd tag object: no correction
        return 0


def read_grade(path: str) -> Grade | None:
    """Grade of a file on this computer; None if it is not audio mutagen
    knows (chiptunes, MIDI…) or cannot be read."""
    try:
        import mutagen
        f = mutagen.File(path)
        if f is None or getattr(f, "info", None) is None:
            return None
        size = os.path.getsize(path)
        return grade_from_info(type(f).__name__, f.info, size, _picture_bytes(f.tags) if f.tags else 0)
    except Exception as e:      # mutagen raises many kinds on broken files
        log.debug("quality of %s: %s", path, e)
        return None


class QualityReader(QObject):
    """Reads grades in background threads and remembers them.

    `get(uri)` answers from memory (None = not read yet) and asks for the
    file to be read; `ready` is emitted when some answers arrived.  `want()`
    forgets what was asked before (a new search): requests not started yet
    are dropped, the newest are read first.
    """
    ready = Signal()

    NOT_AUDIO = Grade()

    def __init__(self, locate, fallback_format=lambda uri: "", workers: int = 3):
        """`locate(uri)` -> local path or None; `fallback_format(uri)` ->
        MPD's audio format, used when the file is not on this computer."""
        super().__init__()
        self.locate = locate
        self.fallback_format = fallback_format
        self.cache: dict[str, Grade] = {}
        self._queue: list[str] = []
        self._queued: set[str] = set()
        self._lock = threading.Condition()
        self._closed = False
        self._threads = [threading.Thread(target=self._work, daemon=True, name=f"zebamp-quality-{i}")
                         for i in range(workers)]
        for t in self._threads:
            t.start()

    def get(self, uri: str) -> Grade | None:
        g = self.cache.get(uri)
        if g is not None:
            return g
        with self._lock:
            if uri not in self._queued:
                self._queued.add(uri)
                self._queue.append(uri)
                self._lock.notify()
        return None

    def want(self):
        """Drop requests not started yet."""
        with self._lock:
            self._queue.clear()
            self._queued.clear()

    def close(self):
        with self._lock:
            self._closed = True
            self._queue.clear()
            self._lock.notify_all()

    def grade(self, uri: str) -> Grade:
        """Blocking: the grade of one file (NOT_AUDIO when none)."""
        path = self.locate(uri)
        g = read_grade(path) if path else None
        if g is None:
            g = grade_from_mpd(uri, self.fallback_format(uri) or "") if not path else None
        return g or self.NOT_AUDIO

    def _work(self):
        while True:
            with self._lock:
                while not self._queue and not self._closed:
                    self._lock.wait()
                if self._closed:
                    return
                uri = self._queue.pop()           # newest first: what is on screen now
            g = self.grade(uri)
            with self._lock:
                self.cache[uri] = g
                self._queued.discard(uri)
            try:
                self.ready.emit()
            except RuntimeError:
                return                            # the reader was deleted
