"""In-memory index of the MPD library for instant search (100k+ songs).

MPD's own `search` takes ~250-500 ms per query on a 100k song database, too
slow for search-as-you-type.  The library is loaded once (in chunks, ~1 s for
100k songs), cached on disk keyed by MPD's `db_update` stamp, and searched in
memory: every keystroke only filters, and typing more characters narrows the
previous result instead of rescanning everything.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import unicodedata

from PySide6.QtCore import QObject, QTimer, Signal

log = logging.getLogger(__name__)

CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "zebamp")
FIELDS = ("file", "title", "artist", "album", "albumartist", "genre", "duration", "date",
          "format", "range")
CACHE_VERSION = 4      # bump when FIELDS change: older caches are rebuilt
CHUNK = 5000


# a search word that is one of these («.flac», «.mp3») means the type of
# file, matched against the end of the file name: as text, «.flac» would also
# find «DJ.Flacon/…mp3» or a folder called «.flac rips»
AUDIO_EXTENSIONS = frozenset({
    "mp3", "mp2", "mp1", "flac", "oga", "ogg", "opus", "wma", "aac", "m4a", "m4b", "mp4",
    "alac", "wav", "wave", "aif", "aiff", "aifc", "ape", "wv", "tta", "tak", "ofr", "dsf",
    "dff", "mpc", "ac3", "mka", "webm", "spc", "nsf", "nsfe", "gbs", "vgm", "vgz", "mod",
    "xm", "it", "s3m", "mid", "midi"})


def extension_word(word: str) -> str | None:
    """«.FLAC» -> «.flac» when the word names an audio file type, else None."""
    w = word.lower()
    return w if w.startswith(".") and w[1:] in AUDIO_EXTENSIONS else None


def types_table(rows) -> dict[str, set[int]]:
    """Type of file («.flac») -> rows of that type.  A CUE track
    («Album.cue/track0001») has no type of its own."""
    by: dict[str, set[int]] = {}
    for i, r in enumerate(rows):
        name = r[0]
        dot = name.rfind(".")
        if dot > name.rfind("/"):
            by.setdefault(name[dot:].lower(), set()).add(i)
    return by


def fold(text: str) -> str:
    """Lower case without accents: "Canción" matches "cancion"."""
    t = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in t if not unicodedata.combining(ch))


def _first(v):
    if isinstance(v, list):
        return v[0] if v else ""
    return v or ""


def _row(song: dict) -> list:
    dur = song.get("duration") or song.get("time") or ""
    return [song.get("file", ""), _first(song.get("title")), _first(song.get("artist")),
            _first(song.get("album")), _first(song.get("albumartist")), _first(song.get("genre")),
            dur, _first(song.get("date")), _first(song.get("format")), _first(song.get("range"))]


def _hay(row) -> str:
    return fold(" ".join(x for x in row[:6] if x))


class LibraryIndex(QObject):
    ready = Signal()

    def __init__(self, player):
        super().__init__()
        self.player = player
        self.rows: list[list] = []
        self.hay: list[str] = []
        self.stamp = None
        self.loading = False
        self._last_q: tuple[list[str], list[int]] | None = None
        player.databaseChanged.connect(lambda: QTimer.singleShot(3000, self.refresh))

    # --------------------------------------------------------------- load
    def _cache_path(self) -> str:
        key = hashlib.md5(self.player.conn.addr.describe().encode()).hexdigest()[:10]
        return os.path.join(CACHE, f"library-{key}.json")

    def refresh(self):
        """Load from cache if MPD's database is unchanged, else from MPD."""
        if self.loading:
            return
        self.loading = True
        path = self._cache_path()

        def job(client):
            stamp = (client.stats() or {}).get("db_update")
            try:
                with open(path, encoding="utf-8") as fh:
                    data = json.load(fh)
                if data.get("stamp") == stamp and data.get("v") == CACHE_VERSION:
                    return stamp, data["rows"], data["hay"], types_table(data["rows"]), False
            except (OSError, ValueError, KeyError):
                pass
            t = time.monotonic()
            rows, i = [], 0
            while True:
                # windows keep each reply below MPD's output buffer limit
                part = client.find("(file != \"\")", "window", f"{i}:{i + CHUNK}")
                rows.extend(_row(s) for s in part if "file" in s)
                i += CHUNK
                if len(part) < CHUNK:
                    break
            hay = [_hay(r) for r in rows]     # folding is slow: keep it off the GUI thread
            log.info("library index: %d songs in %.2fs", len(rows), time.monotonic() - t)
            return stamp, rows, hay, types_table(rows), True

        self.player.conn.run_async(job, self._loaded)

    def _loaded(self, res):
        self.loading = False
        if not res:
            return
        stamp, rows, hay, types, fresh = res
        self.rows = rows
        self.hay = hay
        self._types = (rows, types)
        self.stamp = stamp
        self._last_q = None
        self.ready.emit()
        if fresh:
            try:
                os.makedirs(CACHE, exist_ok=True)
                tmp = self._cache_path() + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump({"v": CACHE_VERSION, "stamp": stamp, "rows": rows, "hay": hay}, fh,
                              ensure_ascii=False, separators=(",", ":"))
                os.replace(tmp, self._cache_path())
            except OSError as e:
                log.debug("library cache not written: %s", e)

    def by_file(self) -> dict:
        if getattr(self, "_by_file_n", -1) != len(self.rows):
            self._by_file = {r[0]: r for r in self.rows}
            self._by_file_n = len(self.rows)
        return self._by_file

    @property
    def is_ready(self) -> bool:
        return bool(self.rows)

    # ------------------------------------------------------------- search
    def _of_types(self, exts: set[str]) -> set[int]:
        """Rows whose file is of one of these types («.flac»…).  The table
        type -> rows is made with the index, off the GUI thread (~30 ms for
        100k songs), so a type search costs nothing."""
        table = getattr(self, "_types", None)
        if table is None or table[0] is not self.rows:
            table = self._types = (self.rows, types_table(self.rows))
        by = table[1]
        if len(exts) == 1:
            return by.get(next(iter(exts)), set())
        return set().union(*(by.get(e, set()) for e in exts))

    def search(self, text: str) -> list[int]:
        words = fold(text).split()
        if not words:
            return []
        exts = {w for w in words if extension_word(w)}
        texts = [w for w in words if w not in exts]
        cand = None
        if self._last_q is not None:
            pw, pres = self._last_q
            # each previous word still covers its new word -> narrow.  A type
            # word only covers itself (its matches are not all of the text
            # matches of a longer word: «.flac» -> «.flacon»)
            if len(words) >= len(pw) and all(
                    (w == p) if extension_word(p) else (p in w) for p, w in zip(pw, words)):
                cand = pres
        hay = self.hay
        typed = self._of_types(exts) if exts else None

        def keep(i):
            return (typed is None or i in typed) and all(w in hay[i] for w in texts)
        if cand is None:
            if texts:
                # most selective (longest) word first
                first = max(texts, key=len)
                res = [i for i, h in enumerate(hay) if first in h and keep(i)]
            else:
                res = sorted(typed)
        else:
            res = [i for i in cand if keep(i)]
        self._last_q = (words, res)
        return res
