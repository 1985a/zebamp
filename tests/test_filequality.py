"""Tests for the quality column of the search (codec, bitrate, level read
from the files' headers) and for the smooth equalizer curve of HD skins."""
# Never touch the real user settings/caches from tests.
import os as _os, tempfile as _tempfile  # noqa: E401
_ISO = _tempfile.mkdtemp(prefix="zebamp-test-home-")
_os.environ["ZEBAMP_TESTING"] = "1"
_os.environ["XDG_CONFIG_HOME"] = _os.path.join(_ISO, "config")
_os.environ["XDG_CACHE_HOME"] = _os.path.join(_ISO, "cache")
_os.environ["XDG_DATA_HOME"] = _os.path.join(_ISO, "data")

import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

QAPP = QApplication.instance() or QApplication([])

from zebamp import filequality as F


def info(**kw):
    return types.SimpleNamespace(**kw)


class TestGrades(unittest.TestCase):
    def test_mp3_levels(self):
        def g(kbps, mode="BitrateMode.CBR"):
            return F.grade_from_info("MP3", info(bitrate=kbps * 1000, bitrate_mode=mode, layer=3,
                                                 sample_rate=44100, channels=2, length=200))
        self.assertEqual((g(128).text, g(128).tier), ("MP3 128 kbps", F.LOW))
        self.assertEqual(g(160).tier, F.MEDIUM)
        self.assertEqual(g(192).tier, F.MEDIUM)
        self.assertEqual(g(320).tier, F.HIGH)
        v0 = g(245, "BitrateMode.VBR")
        self.assertEqual((v0.text, v0.tier, v0.vbr), ("MP3 245 kbps VBR", F.HIGH, True))
        self.assertIn("44,1 kHz", g(128).detail)
        self.assertIn(F.TIER_NAMES[F.LOW], g(128).detail)

    def test_slightly_under_nominal_rate_keeps_its_level(self):
        aac = F.grade_from_info("MP4", info(codec="mp4a.40.2", bitrate=127400, sample_rate=44100,
                                            bits_per_sample=16, channels=2, length=200))
        self.assertEqual((aac.codec, aac.kbps, aac.tier), ("AAC", 127, F.MEDIUM))
        self.assertEqual(aac.bits, 0)                 # «16 bits» means nothing in AAC
        self.assertNotIn("bits", aac.detail)
        self.assertEqual(F.tier_of("AAC", 120, 0, 44100), F.LOW)

    def test_lossless_and_hires(self):
        flac = F.grade_from_info("FLAC", info(bitrate=912000, sample_rate=44100, bits_per_sample=16,
                                              channels=2, length=100))
        self.assertEqual((flac.text, flac.tier, flac.kbps), ("FLAC 16/44,1 kHz", F.LOSSLESS, 0))
        hires = F.grade_from_info("FLAC", info(sample_rate=96000, bits_per_sample=24, channels=2, length=1))
        self.assertEqual((hires.text, hires.tier), ("FLAC 24/96 kHz", F.HIRES))
        alac = F.grade_from_info("MP4", info(codec="alac", bitrate=738800, sample_rate=44100,
                                             bits_per_sample=16, channels=2, length=17))
        self.assertEqual((alac.text, alac.tier), ("ALAC 16/44,1 kHz", F.LOSSLESS))
        wmal = F.grade_from_info("ASF", info(codec_name="Windows Media Audio 9 Lossless",
                                             bitrate=800000, sample_rate=44100, channels=2, length=9))
        self.assertEqual(wmal.tier, F.LOSSLESS)
        dsd = F.grade_from_info("DSF", info(sample_rate=2822400, bits_per_sample=1, channels=2, length=9))
        self.assertEqual((dsd.text, dsd.tier), ("DSD64", F.HIRES))

    def test_other_codecs(self):
        wma = F.grade_from_info("ASF", info(codec_name="Windows Media Audio 9.2", bitrate=128016,
                                            sample_rate=44100, channels=2, length=9))
        self.assertEqual((wma.text, wma.tier), ("WMA 128 kbps", F.LOW))
        opus = F.grade_from_info("OggOpus", info(bitrate=133115, channels=2, length=217))
        self.assertEqual((opus.codec, opus.tier), ("OPUS", F.HIGH))
        ogg = F.grade_from_info("OggVorbis", info(bitrate=128003, sample_rate=44100, channels=2, length=9))
        self.assertEqual((ogg.text, ogg.tier), ("OGG 128 kbps", F.MEDIUM))    # no size known: the header
        mp2 = F.grade_from_info("MP3", info(bitrate=192000, layer=2, sample_rate=48000, channels=2, length=9))
        self.assertEqual(mp2.codec, "MP2")
        self.assertIsNone(F.grade_from_info("SMF", info(length=60)))

    def test_bitrate_from_size_when_headers_do_not_say(self):
        # 2 MB of audio in 100 s = 160 kbps; 1 MB of pictures does not count
        g = F.grade_from_info("OggOpus", info(channels=2, length=100.0),
                              file_size=3_000_000, tag_bytes=1_000_000)
        self.assertEqual((g.kbps, g.approx, g.text), (160, True, "OPUS ≈160 kbps"))
        self.assertEqual(F.grade_from_info("OggOpus", info(length=0), file_size=10).kbps, 0)

    def test_vorbis_uses_the_real_average_not_the_nominal_rate(self):
        # header says 128 kbps; 0.8 MB of audio in 221 s is ~29 kbps
        g = F.grade_from_info("OggVorbis", info(bitrate=128000, sample_rate=44100, channels=2, length=221.0),
                              file_size=800_000)
        self.assertEqual((g.kbps, g.tier, g.approx), (29, F.LOW, False))
        # pictures in the comments do not count as audio
        g = F.grade_from_info("OggVorbis", info(bitrate=128000, length=100.0),
                              file_size=2_600_000, tag_bytes=1_000_000)
        self.assertEqual(g.kbps, 128)

    def test_without_the_file(self):
        self.assertEqual(F.parse_mpd_format("44100:16:2"), (44100, 16, 2))
        self.assertEqual(F.parse_mpd_format("48000:f:2"), (48000, 32, 2))
        self.assertEqual(F.parse_mpd_format("dsd64:2"), (2822400, 1, 2))
        self.assertEqual(F.parse_mpd_format(""), (0, 0, 0))
        self.assertEqual(F.parse_mpd_format("rubbish"), (0, 0, 0))
        flac = F.grade_from_mpd("a/b.flac", "96000:24:2")
        self.assertEqual((flac.text, flac.tier), ("FLAC 24/96 kHz", F.HIRES))
        mp3 = F.grade_from_mpd("a/b.MP3", "44100:24:2")
        self.assertEqual((mp3.text, mp3.tier), ("MP3", ""))     # no bitrate: no level
        self.assertIsNone(F.grade_from_mpd("game.spc", ""))

    def test_unreadable_file(self):
        self.assertIsNone(F.read_grade("/nonexistent/x.mp3"))
        with tempfile.NamedTemporaryFile(suffix=".mp3") as fh:
            fh.write(b"not audio at all" * 10)
            fh.flush()
            self.assertIsNone(F.read_grade(fh.name))


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
class TestRealFiles(unittest.TestCase):
    """Files made here with ffmpeg, read back with mutagen."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="zebamp-fq-")

        def make(name, *args):
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                            "anoisesrc=d=4:c=pink:r=44100:a=0.3", "-ac", "2", *args, name],
                           check=True, cwd=cls.dir)
        make("low.mp3", "-c:a", "libmp3lame", "-b:a", "128k")
        make("high.mp3", "-c:a", "libmp3lame", "-b:a", "320k")
        make("cd.flac", "-c:a", "flac", "-sample_fmt", "s16")
        make("hires.flac", "-c:a", "flac", "-sample_fmt", "s32", "-ar", "96000")
        make("song.m4a", "-c:a", "alac", "-sample_fmt", "s16p")
        make("song.ogg", "-c:a", "libvorbis", "-b:a", "192k")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def grade(self, name):
        return F.read_grade(os.path.join(self.dir, name))

    def test_copies_of_one_song_are_told_apart(self):
        low, high = self.grade("low.mp3"), self.grade("high.mp3")
        self.assertEqual((low.codec, low.kbps, low.tier), ("MP3", 128, F.LOW))
        self.assertEqual((high.codec, high.kbps, high.tier), ("MP3", 320, F.HIGH))
        cd, hires = self.grade("cd.flac"), self.grade("hires.flac")
        self.assertEqual((cd.text, cd.tier), ("FLAC 16/44,1 kHz", F.LOSSLESS))
        self.assertEqual(hires.tier, F.HIRES)
        self.assertEqual(hires.sample_rate, 96000)
        alac = self.grade("song.m4a")
        self.assertEqual((alac.codec, alac.tier), ("ALAC", F.LOSSLESS))
        ogg = self.grade("song.ogg")
        self.assertEqual(ogg.codec, "OGG")
        ranks = [F.TIER_ORDER[g.tier] for g in (low, ogg, high, cd, hires)]
        self.assertEqual(ranks, sorted(ranks))

    def test_reader_in_the_background(self):
        reader = F.QualityReader(lambda uri: os.path.join(self.dir, uri) if uri != "far.flac" else None,
                                 lambda uri: "96000:24:2" if uri == "far.flac" else "")
        hits = []

        class Sink(QObject):            # a QObject: the signal is queued to this thread
            def got(self):
                hits.append(1)
        sink = Sink()
        reader.ready.connect(sink.got)
        uris = ["low.mp3", "cd.flac", "far.flac", "missing.mp3"]
        self.assertTrue(all(reader.get(u) is None for u in uris))   # asked, not read yet
        deadline = time.monotonic() + 10
        while any(u not in reader.cache for u in uris) and time.monotonic() < deadline:
            QAPP.processEvents()
            time.sleep(0.01)
        QAPP.processEvents()
        self.assertEqual(reader.get("low.mp3").text, "MP3 128 kbps")
        self.assertEqual(reader.get("cd.flac").tier, F.LOSSLESS)
        self.assertEqual(reader.get("far.flac").text, "FLAC 24/96 kHz")   # from MPD's format
        self.assertIs(reader.get("missing.mp3"), F.QualityReader.NOT_AUDIO)
        self.assertTrue(hits)
        reader.close()

    def test_new_search_drops_old_requests(self):
        reader = F.QualityReader(lambda uri: None, workers=0)
        reader.get("a.mp3")
        reader.get("b.mp3")
        self.assertEqual(reader._queue, ["a.mp3", "b.mp3"])
        reader.want()
        self.assertEqual(reader._queue, [])
        reader.get("b.mp3")
        self.assertEqual(reader._queue, ["b.mp3"])
        reader.close()


class TestResultColumn(unittest.TestCase):
    def test_quality_column(self):
        from zebamp.ui.dialogs import _ResultModel

        class Reader(F.QualityReader):
            def __init__(self):
                super().__init__(lambda uri: None, workers=0)
                self.cache["hq.flac"] = F.make_grade("FLAC", sample_rate=44100, bits=16, channels=2)
        model = _ResultModel(Reader())
        rows = [["hq.flac", "Song", "Artist", "", "", "", "200", "", "", ""],
                ["lq.mp3", "Song", "Artist", "", "", "", "200", "", "", ""]]
        model.set(rows, [0, 1])
        self.assertEqual(model.columnCount(), 5)
        self.assertEqual(model.headerData(4, Qt.Orientation.Horizontal), "Calidad")
        self.assertEqual(model.data(model.index(0, 4)), "FLAC 16/44,1 kHz")
        self.assertIsNotNone(model.data(model.index(0, 4), Qt.ItemDataRole.DecorationRole))
        tip = model.data(model.index(0, 4), Qt.ItemDataRole.ToolTipRole)
        self.assertIn("Sin pérdida", tip)
        self.assertIn("hq.flac", tip)
        self.assertEqual(model.data(model.index(1, 4)), "…")        # not read yet: asked for
        self.assertEqual(model.quality._queue, ["lq.mp3"])
        model.quality.close()
        # without a reader the old four columns stay
        self.assertEqual(_ResultModel().columnCount(), 4)


class TestEqCurve(unittest.TestCase):
    """At 1x the curve is the classic pixel line; when the skin is drawn at
    more pixels (HD skins), the curve is a smooth line at that resolution."""

    def render(self, res, scale=2):
        from PySide6.QtGui import QColor
        from zebamp.skin.classic import ClassicSkin
        from zebamp.ui import eqwin
        eq = QImage(275 * res, 315 * res, QImage.Format.Format_ARGB32)
        eq.fill(QColor(0, 0, 0))
        for y in range(19 * res):            # the colour strip of the curve
            for x in range(115 * res, 116 * res):
                eq.setPixel(x, 294 * res + y, 0xFF00FF00)
        skin = ClassicSkin({"EQMAIN": eq}, res=res)
        fake = types.SimpleNamespace(skin=skin,
                                     app=types.SimpleNamespace(eq=types.SimpleNamespace(
                                         preamp=0.0, bands=[12, 6, -3, -12, -6, 0, 6, 12, 3, -9])))
        fake._paint_smooth_curve = lambda *a: eqwin.EqPanel._paint_smooth_curve(fake, *a)
        img = QImage(275 * scale, 116 * scale, QImage.Format.Format_ARGB32)
        img.fill(0xFF000000)
        p = QPainter(img)
        p.scale(scale, scale)
        eqwin.EqPanel._paint_graph(fake, p)
        p.end()
        g = eqwin.GRAPH
        return img, [(x, y) for x in range((g.left() + 2) * scale, (g.left() + 111) * scale)
                     for y in range(g.top() * scale, g.bottom() * scale)]

    def green(self, img, x, y):
        return (img.pixel(x, y) >> 8) & 0xFF

    def test_classic_skin_keeps_pixel_line(self):
        img, area = self.render(res=1)
        levels = {self.green(img, x, y) for x, y in area}
        self.assertEqual(levels, {0, 255})                        # hard pixels, no blending
        # every classic pixel is a whole 2x2 block
        for x, y in area:
            if x % 2 == 0 and y % 2 == 0:
                block = {self.green(img, x + dx, y + dy) for dx in (0, 1) for dy in (0, 1)}
                self.assertEqual(len(block), 1)

    def test_hd_skin_draws_a_smooth_curve(self):
        img, area = self.render(res=2)
        levels = {self.green(img, x, y) for x, y in area}
        self.assertTrue(any(0 < v < 255 for v in levels))       # antialiased edges
        split = sum(1 for x, y in area if x % 2 == 0 and y % 2 == 0 and
                    len({self.green(img, x + dx, y + dy) for dx in (0, 1) for dy in (0, 1)}) > 1)
        self.assertGreater(split, 50)                            # finer than classic pixels
        # the curve stays inside the graph
        g = __import__("zebamp.ui.eqwin", fromlist=["GRAPH"]).GRAPH
        for x in range(img.width()):
            for y in list(range(g.top() * 2)) + list(range((g.bottom() + 1) * 2, img.height())):
                self.assertEqual(self.green(img, x, y), 0)


if __name__ == "__main__":
    unittest.main()
