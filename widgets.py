"""Custom widgets for Mission Doctor: mission map, code view, icons."""
import math, re
from PySide6.QtCore import Qt, QPointF, QRectF, QSize, QByteArray, QRect
from PySide6.QtGui import (QColor, QPainter, QPen, QPolygonF, QIcon, QPixmap, QTextFormat, QTextCharFormat, QSyntaxHighlighter, QTextCursor,
                           QFontDatabase, QFont, QFontMetrics, QPainterPath)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QWidget, QPlainTextEdit, QTextEdit, QPushButton
import engine

T = dict(window='#24313b', side='#1e2a33', panel='#2c3b46', raised='#384a57', line='#40525f', text='#eaf0f3', soft='#a9bac5',
         teal='#58c0b0', tealdark='#123b37', deep='#18222a', error='#ff8370', warning='#f4c25a', info='#93bbe0', red='#f0675c', blue='#5fa8f5', grey='#b9c3ca')

ICONS = {
    'open': '<path d="M2.5 13.5v-10h4l1.5 2h5.5v2"/><path d="M2.5 13.5l2-6h10l-2 6z"/>',
    'again': '<path d="M13 5.5A5.5 5.5 0 1 0 13.500 9"/><path d="M13.500 2.500v3.300h-3.300"/>',
    'report': '<path d="M4 1.500h5.500L12.500 4.500v10H4z"/><path d="M9.500 1.500v3h3M6 8h4.500M6 11h4.500"/>',
    'scripts': '<path d="M5.500 4L2 8l3.500 4M10.500 4L14 8l-3.500 4"/>',
    'fine': '<path d="M3 8.500l3.500 3.500L13 4.500"/>',
    'show': '<path d="M1.500 8S4 3.500 8 3.500 14.500 8 14.500 8 12 12.500 8 12.500 1.500 8 1.500 8z"/><circle cx="8" cy="8" r="2"/>',
    'copy': '<path d="M5.500 5.500h8v8h-8z"/><path d="M10.500 5.500v-3h-8v8h3"/>',
    'fit': '<path d="M2.500 6v-3.500H6M10 2.500h3.500V6M13.500 10v3.500H10M6 13.500H2.500V10"/>',
}


def icon(name, color=T['text']):
    ic = QIcon()
    for mode, c in ((QIcon.Normal, color), (QIcon.Disabled, '#71838f')):
        r = QSvgRenderer(QByteArray(('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none" stroke="%s" stroke-width="1.5" '
                                     'stroke-linecap="round" stroke-linejoin="round">%s</svg>' % (c, ICONS[name])).encode()))
        for s in (16, 32, 48):
            pm = QPixmap(s, s)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            r.render(p)
            p.end()
            ic.addPixmap(pm, mode)
    return ic


def app_icon():
    """A cross whose upright is an aircraft seen from above."""
    ic = QIcon()
    for s in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(s, s)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(s / 64, s / 64)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T['teal']))
        p.drawRoundedRect(QRectF(2, 2, 60, 60), 13, 13)
        p.setBrush(QColor(T['tealdark']))
        pts = [(32, 7), (37, 15), (37, 25), (56, 25), (56, 37), (37, 37), (37, 47), (44, 52), (44, 57), (20, 57), (20, 52), (27, 47), (27, 37), (8, 37), (8, 25), (27, 25), (27, 15)]
        p.drawPolygon(QPolygonF([QPointF(*q) for q in pts]))
        p.end()
        ic.addPixmap(pm)
    return ic


class Nav(QPushButton):
    """Sidebar filter: colour mark, name, count."""
    def __init__(self, text, color=None):
        super().__init__(checkable=True)
        self.label, self.color, self.count = text, color, 0
        self.setFixedHeight(36)
        self.setCursor(Qt.PointingHandCursor)

    def set(self, count, label=None):
        self.count, self.label = count, label or self.label
        self.setAccessibleName('%d %s' % (count, self.label))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(8, 1, -8, -1)
        p.setPen(QPen(QColor(T['teal']), 1.5) if self.hasFocus() and not self.isChecked() else Qt.NoPen)
        p.setBrush(QColor(T['raised'] if self.isChecked() else T['panel'] if self.underMouse() and self.isEnabled() else T['side']))
        p.drawRoundedRect(r, 4, 4)
        p.setPen(Qt.NoPen)
        on = self.isEnabled()
        x = 20
        if self.color:
            p.setBrush(QColor(self.color if on else T['line']))
            p.drawRoundedRect(QRectF(x, self.height() / 2 - 7, 4, 14), 2, 2)
            x += 14
        f = p.font()
        f.setWeight(QFont.DemiBold if self.isChecked() else QFont.Medium)
        p.setFont(f)
        p.setPen(QColor(T['text'] if on else '#7b8d99'))
        p.drawText(QRectF(x, 0, self.width() - x - 60, self.height()), Qt.AlignVCenter, self.label)
        p.drawText(QRectF(self.width() - 70, 0, 50, self.height()), Qt.AlignVCenter | Qt.AlignRight, str(self.count))


# ------------------------------------------------------------------- code view

class LuaColors(QSyntaxHighlighter):
    RULES = [(re.compile(r'\b(%s)\b' % '|'.join(sorted(engine.KEYWORDS))), '#8fd0ff'), (re.compile(r'\b\d+(\.\d+)?\b'), '#f0c987'),
             (re.compile(r'(?<=[.:])\w+(?=\s*[({"\'])'), '#8fe0d2'), (re.compile(r'"(\\.|[^"\\])*"|\'(\\.|[^\'\\])*\''), '#f2b8a0'), (re.compile(r'--.*'), '#8799a5')]

    def highlightBlock(self, text):
        for rx, c in self.RULES:
            for m in rx.finditer(text):
                if c == '#8799a5' and text[:m.start()].count('"') % 2:
                    continue
                f = QTextCharFormat()
                f.setForeground(QColor(c))
                self.setFormat(m.start(), m.end() - m.start(), f)


def mono():
    have = set(QFontDatabase.families())
    f = QFont(next((n for n in ('Cascadia Mono', 'Consolas', 'JetBrains Mono', 'DejaVu Sans Mono', 'Menlo') if n in have), 'monospace'))
    f.setStyleHint(QFont.Monospace)
    f.setPixelSize(13)
    return f


class Code(QPlainTextEdit):
    def __init__(self):
        super().__init__(readOnly=True, lineWrapMode=QPlainTextEdit.NoWrap)
        self.setFrameShape(QPlainTextEdit.NoFrame)
        self.f = mono()
        self.setStyleSheet('QPlainTextEdit { font-family: "%s"; font-size: 13px; background: %s; color: %s; border: none; padding: 0; }' % (self.f.family(), T['deep'], T['text']))
        self.lines, self.bad, self.level = [], -1, 'error'
        self.colors = LuaColors(self.document())
        self.gutter = QWidget(self)
        self.gutter.paintEvent = self.paint_gutter
        self.document().setDocumentMargin(0)
        self.updateRequest.connect(lambda *_: self.gutter.update())

    def show_snippet(self, f):
        rows = [re.match(r'([> ])\s*(\d+)  (.*)', x + ' ' * 0) or re.match(r'([> ])\s*(\d+)()', x) for x in f.snippet.split('\n')]
        rows = [r for r in rows if r]
        self.lines, self.level = [int(r[2]) for r in rows], f.level
        self.bad = next((i for i, r in enumerate(rows) if r[1] == '>'), -1)
        self.setPlainText('\n'.join(r[3] for r in rows))
        fm = QFontMetrics(self.f)
        self.gw = fm.horizontalAdvance('9' * max([len(str(n)) for n in self.lines] + [2])) + 30
        self.setViewportMargins(self.gw, 12, 0, 6)
        sel = []
        if self.bad >= 0:
            s = QTextEdit.ExtraSelection()
            c = QColor(T[f.level])
            c.setAlpha(38)
            s.format.setBackground(c)
            s.format.setProperty(QTextFormat.FullWidthSelection, True)
            s.cursor = QTextCursor(self.document().findBlockByNumber(self.bad))
            sel.append(s)
            text = rows[self.bad][3]
            for w in re.findall(r'"([^"]+)"', f.title):
                w = w if w in text else re.split(r'[.:]', w)[-1]
                k = text.find(w)
                if w and k >= 0:
                    u = QTextEdit.ExtraSelection()
                    u.format.setUnderlineStyle(QTextCharFormat.WaveUnderline)
                    u.format.setUnderlineColor(QColor(T[f.level]))
                    u.cursor = QTextCursor(self.document().findBlockByNumber(self.bad))
                    u.cursor.movePosition(QTextCursor.Right, QTextCursor.MoveAnchor, k)
                    u.cursor.movePosition(QTextCursor.Right, QTextCursor.KeepAnchor, len(w))
                    sel.append(u)
                    break
        self.setExtraSelections(sel)
        self.setFixedHeight(int(self.blockBoundingRect(self.firstVisibleBlock()).height() * len(rows)) + 34)
        self.resizeEvent(None)

    def resizeEvent(self, e):
        if e:
            super().resizeEvent(e)
        self.gutter.setGeometry(QRect(0, 0, getattr(self, 'gw', 40), self.height()))

    def paint_gutter(self, _):
        p = QPainter(self.gutter)
        p.fillRect(self.gutter.rect(), QColor(T['deep']))
        p.setFont(self.f)
        b = self.firstVisibleBlock()
        lh, top = self.blockBoundingRect(self.document().firstBlock()).height(), self.viewport().y()
        while b.isValid() and b.blockNumber() < len(self.lines):
            g = QRectF(0, top + self.blockBoundingGeometry(b).translated(self.contentOffset()).top(), 10, lh)
            bad = b.blockNumber() == self.bad
            if bad:
                c = QColor(T[self.level])
                p.fillRect(QRectF(0, g.top(), 3, g.height()), c)
                c.setAlpha(38)
                p.fillRect(QRectF(3, g.top(), self.gutter.width(), g.height()), c)
            p.setPen(QColor(T['text'] if bad else '#8094a1'))
            p.drawText(QRectF(0, g.top(), self.gutter.width() - 12, g.height()), Qt.AlignRight | Qt.AlignVCenter, str(self.lines[b.blockNumber()]))
            b = b.next()


# ----------------------------------------------------------------- mission map

class Map(QWidget):
    """Plots every group and zone from the mission, and rings the ones a message is about."""
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(170)
        self.setMouseTracking(True)
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip('')
        self.things, self.zones, self.fields, self.hot = [], [], [], []
        self.cx = self.cy = 0.0
        self.k = 1.0
        self.auto, self.drag, self.note = True, None, ''
        self.fit = QPushButton(self)
        self.fit.setIcon(icon('fit'))
        self.fit.setToolTip('Show the whole mission')
        self.fit.setAccessibleName('Show the whole mission')
        self.fit.setObjectName('tool')
        self.fit.setFixedSize(32, 30)
        self.fit.clicked.connect(lambda: self.frame(self.all_points()))

    def load(self, mis):
        self.things, self.zones, self.fields = [], [], []
        n = engine.num
        for g in mis.group_list if mis else []:
            us = [u for u in engine.vals(g.get('units')) if isinstance(u, dict)]
            x, y = n(g.get('x', us[0].get('x') if us else None)), n(g.get('y', us[0].get('y') if us else None))
            if x is None or y is None:
                continue
            pts = [(n(w.get('y')), n(w.get('x'))) for w in engine.vals((g.get('route') or {}).get('points')) if isinstance(w, dict)]
            self.things.append(dict(name=g['_name'], units=[u['_name'] for u in us], e=y, n=x, cat=g['_cat'], side=g['_side'], route=[q for q in pts if None not in q], late=bool(g.get('lateActivation'))))
        for z in engine.vals((mis.m.get('triggers') or {}).get('zones')) if mis else []:
            if isinstance(z, dict) and n(z.get('x')) is not None and n(z.get('y')) is not None:
                self.zones.append(dict(name=str(z.get('name', '')), e=n(z['y']), n=n(z['x']), r=n(z.get('radius')) or 0))
        if mis:
            ports = mis.wh.get('airports') or {}
            for i, (name, x, y) in engine.API['airfield_pos'].get(str(mis.m.get('theatre')), {}).items():
                a = ports.get(int(i))
                self.fields.append(dict(name=name, e=y, n=x, side=str((a or {}).get('coalition', '')).lower() if isinstance(a, dict) else ''))
        self.hot, self.auto = [], True

    def all_points(self):
        return [(t['e'], t['n']) for t in self.things] + [(z['e'], z['n']) for z in self.zones]

    def frame(self, pts, tight=False):
        if not pts:
            return
        es, ns = [p[0] for p in pts], [p[1] for p in pts]
        self.cx, self.cy = (min(es) + max(es)) / 2, (min(ns) + max(ns)) / 2
        w, h = max(self.width(), 200) - 120, max(self.height(), 120) - 90
        self.k = min(w / max(max(es) - min(es), 110000), h / max(max(ns) - min(ns), 60000))
        self.pts = pts
        self.update()

    def focus_on(self, f):
        """Highlight whatever the message names. Exact names first, then the suggested one."""
        def find(text):
            names = set(re.findall(r'"([^"]+)"', text))
            return ([('g', t) for t in self.things if t['name'] in names or names & set(t['units'])] + [('z', z) for z in self.zones if z['name'] in names])
        self.hot = find(f.title + ' ' + f.detail) or find(f.fix) or find(f.where)
        self.suggest = bool(self.hot) and not find(f.title + ' ' + f.detail) and bool(find(f.fix))
        self.note = '' if self.hot else 'This message is not about one place on the map'
        self.frame([(t['e'], t['n']) for _, t in self.hot] or self.all_points())

    def pos_of(self, e, n):
        return QPointF(self.width() / 2 + (e - self.cx) * self.k, self.height() / 2 - (n - self.cy) * self.k)

    def resizeEvent(self, _):
        self.fit.move(self.width() - 42, 10)
        if self.auto and getattr(self, 'pts', None):
            self.frame(self.pts)

    def wheelEvent(self, e):
        f = 1.0015 ** e.angleDelta().y()
        k = min(max(self.k * f, 2e-4), .5)
        q = e.position()
        de, dn = (q.x() - self.width() / 2), -(q.y() - self.height() / 2)
        self.cx += de / self.k - de / k
        self.cy += dn / self.k - dn / k
        self.k, self.auto = k, False
        self.update()
        e.accept()

    def mousePressEvent(self, e):
        self.drag = e.position()
        self.setCursor(Qt.ClosedHandCursor)

    def mouseReleaseEvent(self, _):
        self.drag = None
        self.setCursor(Qt.OpenHandCursor)

    def mouseMoveEvent(self, e):
        if self.drag is not None:
            d = e.position() - self.drag
            self.cx -= d.x() / self.k
            self.cy += d.y() / self.k
            self.drag, self.auto = e.position(), False
            return self.update()
        best = min(((self.pos_of(t['e'], t['n']) - e.position()).manhattanLength(), t['name'], t['side']) for t in self.things) if self.things else (99, '', '')
        self.setToolTip('%s, %s' % best[1:] if best[0] < 14 else '')

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), QColor(T['deep']))
        if not self.things and not self.zones:
            p.setPen(QColor(T['soft']))
            p.drawText(self.rect(), Qt.AlignCenter, 'There is no map for this file')
            return
        step = next((s for s in (2000, 5000, 10000, 20000, 50000, 100000, 200000, 500000) if s * self.k > 64), 1000000)
        p.setPen(QPen(QColor('#22303a'), 1))
        e0, n0 = self.cx - W / 2 / self.k, self.cy - H / 2 / self.k
        for i in range(int(W / self.k / step) + 2):
            x = self.pos_of((math.floor(e0 / step) + i) * step, 0).x()
            p.drawLine(QPointF(x, 0), QPointF(x, H))
        for i in range(int(H / self.k / step) + 2):
            y = self.pos_of(0, (math.floor(n0 / step) + i) * step).y()
            p.drawLine(QPointF(0, y), QPointF(W, y))
        small = QFont(p.font())
        small.setPixelSize(13)
        p.setFont(small)
        fm = QFontMetrics(small)
        side = lambda s: QColor({'red': T['red'], 'blue': T['blue']}.get(s, T['grey']))
        # keep names off the symbols
        names = []
        used = [QRectF(q.x() - 8, q.y() - 7, 16, 14) for q in [self.pos_of(a['e'], a['n']) for a in self.fields] if self.rect().contains(q.toPoint())]

        def label(q, text, color, always=False):
            r = QRectF(q.x() + 11, q.y() - 10, fm.horizontalAdvance(text) + 4, 19)
            if r.right() > W - 4:
                r.moveRight(q.x() - 11)
            if not always and any(r.intersects(u) for u in used):
                return
            for _ in range(8):
                if not any(r.intersects(u) for u in (names if always else used)):
                    break
                r.translate(0, 18)
            used.append(r)
            names.append(r)
            path = QPainterPath()
            path.addText(r.left(), r.top() + 14, small, text)
            p.strokePath(path, QPen(QColor(T['deep']), 4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.fillPath(path, color)
        hot = {id(t) for _, t in self.hot}
        for z in self.zones:
            q, r = self.pos_of(z['e'], z['n']), max(z['r'] * self.k, 12 if id(z) in hot else 3)
            c = QColor(T['warning'] if id(z) in hot else T['soft'])
            p.setPen(QPen(c, 2 if id(z) in hot else 1, Qt.SolidLine if id(z) in hot else Qt.DotLine))
            c.setAlpha(40 if id(z) in hot else 0)
            p.setBrush(c)
            p.drawEllipse(q, r, r)
        for kind, t in self.hot:
            if kind == 'g' and len(t['route']) > 1 and len(self.hot) < 6:
                c = side(t['side'])
                c.setAlpha(150)
                p.setPen(QPen(c, 1.5, Qt.DashLine))
                p.setBrush(Qt.NoBrush)
                p.drawPolyline(QPolygonF([self.pos_of(*r) for r in t['route']]))
        for t in self.things:
            q = self.pos_of(t['e'], t['n'])
            if not self.rect().adjusted(-10, -10, 10, 10).contains(q.toPoint()):
                continue
            c = side(t['side'])
            if hot and id(t) not in hot:
                c.setAlpha(120)
            p.setPen(QPen(c, 1.4) if t['late'] else QPen(QColor(T['deep']), 1))
            p.setBrush(Qt.NoBrush if t['late'] else c)
            s = 5 if t['cat'] != 'static' else 2.5
            shape = {'plane': [(0, -1.2), (1, .9), (-1, .9)], 'helicopter': [(0, 1.2), (1, -.9), (-1, -.9)], 'ship': [(0, -1.2), (1.2, 0), (0, 1.2), (-1.2, 0)]}.get(t['cat'], [(-.9, -.9), (.9, -.9), (.9, .9), (-.9, .9)])
            p.drawPolygon(QPolygonF([q + QPointF(a * s, b * s) for a, b in shape]))
        for i, (_, t) in enumerate(self.hot):
            q = self.pos_of(t['e'], t['n'])
            if _ == 'g':
                p.setPen(QPen(QColor(T['warning']), 2))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(q, 11, 11)
            if i < 12:
                label(q + QPointF(5, 0), t['name'] + (' (did you mean this?)' if self.suggest else ''), QColor(T['text']), True)
        for a in self.fields:
            q = self.pos_of(a['e'], a['n'])
            if not self.rect().contains(q.toPoint()):
                continue
            c = side(a['side'])
            p.setPen(QPen(c, 1.5))
            p.setBrush(QColor(T['deep']))
            p.drawEllipse(q, 4.5, 4.5)
            p.drawLine(q + QPointF(-7, 0), q + QPointF(7, 0))
            label(q, a['name'], QColor(T['soft']))
        # scale
        km = step / 1000
        x1 = W - 16
        p.setPen(QPen(QColor(T['soft']), 1.5))
        p.drawLine(QPointF(x1 - step * self.k, H - 14), QPointF(x1, H - 14))
        p.drawText(QRectF(x1 - 120, H - 36, 120, 18), Qt.AlignRight, '%g km' % km)
        if self.note:
            p.drawText(QRectF(14, H - 32, W - 160, 20), Qt.AlignLeft | Qt.AlignVCenter, self.note)
