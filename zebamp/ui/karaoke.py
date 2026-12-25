"""Karaoke: the line being sung, big, with a colour wipe that follows the
voice; the next line below it.  Shown in its own window (Ctrl+Shift+Y) or
over MilkDrop (key Y there).

- :class:`KaraokeModel` loads the lyrics of the current song for every view
  that uses it (one lookup, shared).
- :class:`KaraokePainter` draws one frame into any rectangle.  Text outlines
  are cached per line and size, so a frame only clips and fills paths.
- :class:`KaraokeWindow` is the stage: black, full screen with F, keys to
  shift the timing (saved per song) and change the size.

The timing logic is in :mod:`zebamp.lyricsync` (``LyricsState.karaoke_at``).
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QPainter, QPainterPath,
                           QPainterPathStroker, QPen)
from PySide6.QtWidgets import QMenu, QWidget

from .. import lyricsync as S
from ..i18n import tr
from . import lyrics as L

DEFAULT_COLOR = "#46c8ff"


@dataclass
class KaraokeFrame:
    text: str = ""            # line being sung ("" = none)
    sung: float = 0.0         # 0..1 of its characters
    next_text: str = ""
    message: str = ""         # shown instead when there is nothing to sing


class KaraokeModel(QObject):
    """The current song's lyrics for every karaoke view (reference counted)."""

    changed = Signal()

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.state = S.LyricsState()
        self._users: set = set()
        app.player.songChanged.connect(self._load)

    def acquire(self, owner):
        first = not self._users
        self._users.add(owner)
        if first:
            self._load()

    def release(self, owner):
        self._users.discard(owner)

    def _load(self, force=False):
        if not self._users:
            return
        uri = (self.app.player.song or {}).get("file")
        if uri == self.state.uri and not force and (self.state.status or self.state.lyrics.found):
            return
        self.state = L.lookup(self.app, self._done, force=force)
        self.changed.emit()

    def _done(self, state):
        if state.uri == (self.app.player.song or {}).get("file"):
            self.state = state
            self.changed.emit()

    def nudge(self, seconds: float):
        """Lyrics later (+) or earlier (−); remembered for this song."""
        if self.state.lyrics.synced:
            self.state.timing.shift(seconds)
            L.save_timing(self.state)

    def frame(self, song_t: float) -> KaraokeFrame:
        st = self.state
        if not st.lyrics.lines:
            return KaraokeFrame(message=st.status or S.NOT_FOUND)
        if not st.lyrics.synced:
            return KaraokeFrame(message=tr("Esta letra no tiene tiempos: el karaoke necesita una "
                                           "letra sincronizada"))
        idx, sung = st.karaoke_at(song_t)
        lines = st.lyrics.lines
        if idx < 0:                                     # before the first line: show it coming
            return KaraokeFrame(text="", next_text=lines[0][1])
        nxt = lines[idx + 1][1] if idx + 1 < len(lines) else ""
        return KaraokeFrame(text=lines[idx][1], sung=sung, next_text=nxt)


class _Layout:
    """One line broken into rows that fit, with cached outline paths."""

    def __init__(self, text: str, font: QFont, width: float):
        fm = QFontMetricsF(font)
        self.font = font
        self.rows: list[tuple[str, int]] = []           # (row text, first char index)
        for row, start in self._wrap(text, fm, width):
            self.rows.append((row, start))
        self.total = max(1, len(text))     # row starts index into `text`
        self.line_h = fm.height()
        self.ascent = fm.ascent()
        self.widths = [fm.horizontalAdvance(r) for r, _ in self.rows]
        self.fm = fm
        self.paths = []
        stroker = QPainterPathStroker()
        stroker.setWidth(max(2.0, font.pixelSize() / 9))
        stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        for r, _ in self.rows:
            path = QPainterPath()
            path.addText(0, 0, font, r)
            self.paths.append((path, stroker.createStroke(path)))

    @staticmethod
    def _wrap(text: str, fm: QFontMetricsF, width: float):
        words = text.split(" ")
        row, start, pos = "", 0, 0
        for w in words:
            cand = (row + " " + w) if row else w
            if row and fm.horizontalAdvance(cand) > width:
                yield row, start
                start = pos
                row = w
            else:
                row = cand
            pos += len(w) + 1
        yield row, start

    def sung_x(self, row_i: int, sung_chars: float) -> float:
        """Width of the sung part of row `row_i` (fractional characters)."""
        text, start = self.rows[row_i]
        k = sung_chars - start
        if k <= 0:
            return 0.0
        if k >= len(text):
            return self.widths[row_i]
        whole = int(k)
        a = self.fm.horizontalAdvance(text[:whole])
        b = self.fm.horizontalAdvance(text[:whole + 1])
        return a + (b - a) * (k - whole)


class KaraokePainter:
    def __init__(self):
        self._cache: dict = {}

    def _layout(self, text: str, px: int, width: float, bold=True) -> _Layout:
        key = (text, px, int(width), bold)
        lay = self._cache.get(key)
        if lay is None:
            if len(self._cache) > 16:
                self._cache.clear()
            f = QFont()
            f.setPixelSize(px)
            f.setBold(bold)
            lay = self._cache[key] = _Layout(text, f, width)
        return lay

    def paint(self, p: QPainter, rect: QRectF, frame: KaraokeFrame, *, scale: float = 1.0,
              color: str = DEFAULT_COLOR, pulse: float = 0.0, overlay: bool = False):
        """Draw `frame` in `rect`.  overlay: lower part of the picture (over
        MilkDrop) instead of centred on a black stage."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        px = max(14, int(rect.height() * (0.07 if overlay else 0.085) * scale))
        width = rect.width() * 0.9
        sung_color = QColor(color)
        if pulse > 0:                                   # a touch brighter on the beat
            sung_color = _mix(sung_color, QColor(255, 255, 255), 0.35 * min(1.0, pulse))
        base = QColor(255, 255, 255) if not overlay else QColor(255, 255, 255, 235)
        outline = QColor(0, 0, 0, 200)
        if frame.message and not frame.text:
            self._text_block(p, rect, frame.message, max(12, px // 2), QColor(200, 200, 200), outline)
            p.restore()
            return
        cur = self._layout(frame.text, px, width) if frame.text else None
        nxt = self._layout(frame.next_text, max(12, int(px * 0.62)), width, bold=False) \
            if frame.next_text else None
        cur_h = cur.line_h * len(cur.rows) if cur else 0.0
        gap = px * 0.5
        nxt_h = nxt.line_h * len(nxt.rows) if nxt else 0.0
        block = cur_h + (gap + nxt_h if nxt else 0.0)
        top = (rect.bottom() - block - rect.height() * 0.08) if overlay \
            else rect.top() + (rect.height() - block) / 2
        if cur:
            sung_chars = frame.sung * cur.total
            for i, (path, stroke) in enumerate(cur.paths):
                x = rect.left() + (rect.width() - cur.widths[i]) / 2
                y = top + i * cur.line_h + cur.ascent
                p.save()
                p.translate(QPointF(x, y))
                p.fillPath(stroke, outline)
                p.fillPath(path, base)
                w = cur.sung_x(i, sung_chars)
                if w > 0:
                    p.setClipRect(QRectF(-4, -cur.ascent - 4, w + 4, cur.line_h + 8))
                    p.fillPath(path, sung_color)
                p.restore()
        if nxt:
            y0 = top + cur_h + gap
            dim = QColor(220, 220, 220, 170)
            for i, (path, stroke) in enumerate(nxt.paths):
                x = rect.left() + (rect.width() - nxt.widths[i]) / 2
                p.save()
                p.translate(QPointF(x, y0 + i * nxt.line_h + nxt.ascent))
                p.fillPath(stroke, QColor(0, 0, 0, 150))
                p.fillPath(path, dim)
                p.restore()
        p.restore()

    @staticmethod
    def _text_block(p, rect, text, px, color, outline):
        f = QFont()
        f.setPixelSize(px)
        p.setFont(f)
        p.setPen(QPen(color))
        p.drawText(rect.adjusted(rect.width() * 0.08, 0, -rect.width() * 0.08, 0),
                   Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, text)


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    return QColor(int(a.red() + (b.red() - a.red()) * t), int(a.green() + (b.green() - a.green()) * t),
                  int(a.blue() + (b.blue() - a.blue()) * t), a.alpha())


def paint_bpm(p: QPainter, rect: QRectF, beat_state, px: int = 14):
    """"128 BPM" in the top right corner, with a dot that flashes on the beat.

    The reading stays on screen while the tracker has a tempo: an unsure one
    is drawn as "≈ 128 BPM" and dimmed, instead of flipping to "listening"
    each time the confidence wavers (songs with a loose beat hover there)."""
    sure = beat_state.sure
    if beat_state.bpm <= 0:
        text = tr("BPM: escuchando…")
    else:
        text = f"{beat_state.bpm:.0f} BPM" if sure else f"≈ {beat_state.bpm:.0f} BPM"
    f = QFont()
    f.setPixelSize(px)
    f.setBold(True)
    fm = QFontMetricsF(f)
    w = fm.horizontalAdvance(text)
    x = rect.right() - w - px
    y = rect.top() + px + fm.ascent()
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    path = QPainterPath()
    path.addText(x, y, f, text)
    stroke = QPainterPathStroker()
    stroke.setWidth(3)
    p.fillPath(stroke.createStroke(path), QColor(0, 0, 0, 180))
    p.fillPath(path, QColor(255, 255, 255, 230 if sure or beat_state.bpm <= 0 else 150))
    r = px * 0.35
    level = beat_state.pulse if beat_state.bpm > 0 else 0.0
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 80, 60, int(60 + 195 * level)))
    p.drawEllipse(QPointF(x - r * 2.2, y - fm.ascent() / 2 + 1), r, r)
    p.restore()


class KaraokeWindow(QWidget):
    """The karaoke stage (Ctrl+Shift+Y)."""

    def __init__(self, app):
        super().__init__(None, Qt.WindowType.Window)
        self.app = app
        self.setWindowTitle(tr("Karaoke - Zebamp"))
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.resize(960, 540)
        self.painter = KaraokePainter()
        self.model = app.karaoke_model()
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._tick)
        self.model.changed.connect(self.update)
        app.player.statusChanged.connect(self._on_state)
        self._menu = None

    # ----------------------------------------------------------- life
    def showEvent(self, ev):
        super().showEvent(ev)
        self.model.acquire(self)
        self.app.beat.want(self)
        self._on_state()

    def hideEvent(self, ev):
        self.timer.stop()
        self.model.release(self)
        self.app.beat.release(self)
        super().hideEvent(ev)

    def _on_state(self):
        playing = self.isVisible() and self.app.player.state == "play"
        if playing and not self.timer.isActive():
            self.timer.start()
        elif not playing:
            self.timer.stop()        # paused: the last frame stays, no repaints
            self.update()

    def _tick(self):
        self.app.beat.pump()
        self.update()

    # ---------------------------------------------------------- paint
    def paintEvent(self, ev):
        cfg = self.app.cfg
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(8, 8, 12))
        rect = QRectF(self.rect())
        song = self.app.player.song or {}
        artist, title, _album = S.song_query(song)
        if title:
            f = QFont()
            f.setPixelSize(max(12, int(rect.height() * 0.032)))
            p.setFont(f)
            p.setPen(QColor(150, 150, 160))
            head = f"{title} — {artist}" if artist else title
            p.drawText(rect.adjusted(16, 10, -16, 0), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                       head)
        beat = self.app.beat.state
        frame = self.model.frame(self.app.player.elapsed)
        self.painter.paint(p, rect, frame, scale=float(cfg["karaoke_scale"]), color=cfg["karaoke_color"],
                           pulse=beat.pulse if cfg["karaoke_beat"] and beat.sure else 0.0)
        if cfg["karaoke_show_bpm"]:
            paint_bpm(p, rect, beat, max(12, int(rect.height() * 0.03)))
        p.end()

    # ---------------------------------------------------------- input
    def _scale(self, factor):
        cfg = self.app.cfg
        cfg["karaoke_scale"] = max(0.5, min(2.5, round(float(cfg["karaoke_scale"]) * factor, 2)))
        cfg.save()
        self.update()

    def _toggle(self, key):
        self.app.cfg[key] = not self.app.cfg[key]
        self.app.cfg.save()
        self.update()

    def _nudge(self, seconds):
        self.model.nudge(seconds)
        self.update()

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def keyPressEvent(self, ev):
        K = Qt.Key
        k = ev.key()
        if k in (K.Key_F, K.Key_F11, K.Key_Return, K.Key_Enter):
            self.toggle_fullscreen()
        elif k == K.Key_Escape:
            if self.isFullScreen():
                self.showNormal()
            else:
                self.close()
        elif k == K.Key_Right:
            self._nudge(0.25)
        elif k == K.Key_Left:
            self._nudge(-0.25)
        elif k in (K.Key_Plus, K.Key_Equal):
            self._scale(1.1)
        elif k == K.Key_Minus:
            self._scale(1 / 1.1)
        elif k == K.Key_M:
            self._toggle("karaoke_show_bpm")
        elif not self.app.handle_key(ev):
            super().keyPressEvent(ev)

    def mouseDoubleClickEvent(self, ev):
        self.toggle_fullscreen()

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.RightButton:
            self._context(ev.globalPosition().toPoint())

    def _context(self, gp):
        m = QMenu()
        m.setPalette(getattr(self.app, "dialog_palette", m.palette()))
        cfg = self.app.cfg
        if self.model.state.lyrics.synced:
            m.addAction(tr("Letra más tarde (+0,25 s)\t→"), lambda: self._nudge(0.25))
            m.addAction(tr("Letra antes (−0,25 s)\t←"), lambda: self._nudge(-0.25))
            m.addSeparator()
        m.addAction(tr("Letra más grande\t+"), lambda: self._scale(1.1))
        m.addAction(tr("Letra más pequeña\t−"), lambda: self._scale(1 / 1.1))
        colors = m.addMenu(tr("Color del canto"))
        for value, label in ((DEFAULT_COLOR, tr("Celeste")), ("#ffd23c", tr("Amarillo")),
                             ("#ff5ac8", tr("Rosa")), ("#5aff8c", tr("Verde")), ("#ff7a3c", tr("Naranja"))):
            a = colors.addAction(label, lambda v=value: self._set_color(v))
            a.setCheckable(True)
            a.setChecked(cfg["karaoke_color"] == value)
        a = m.addAction(tr("Mostrar BPM\tM"), lambda: self._toggle("karaoke_show_bpm"))
        a.setCheckable(True)
        a.setChecked(bool(cfg["karaoke_show_bpm"]))
        a = m.addAction(tr("Brillo al ritmo"), lambda: self._toggle("karaoke_beat"))
        a.setCheckable(True)
        a.setChecked(bool(cfg["karaoke_beat"]))
        m.addSeparator()
        m.addAction(tr("Volver a buscar la letra"), lambda: self.model._load(force=True))
        m.addAction(tr("Pantalla completa\tF / doble clic"), self.toggle_fullscreen)
        m.addAction(tr("Cerrar\tEsc"), self.close)
        self._menu = m
        m.popup(gp)

    def _set_color(self, value):
        self.app.cfg["karaoke_color"] = value
        self.app.cfg.save()
        self.update()
