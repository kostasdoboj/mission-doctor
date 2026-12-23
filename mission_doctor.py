"""Mission Doctor - checks DCS World missions and their scripts. Run: python mission_doctor.py [mission.miz]"""
import hashlib, html, json, os, re, shutil, sys, time, traceback
from PySide6.QtCore import Qt, QThread, Signal, QFileSystemWatcher, QTimer, QSettings, QSize, QRectF, QStandardPaths
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetrics, QKeySequence, QShortcut, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMainWindow,
                               QPushButton, QSplitter, QStackedWidget, QVBoxLayout, QWidget, QCheckBox, QStyledItemDelegate, QStyle, QButtonGroup,
                               QDialog, QComboBox, QScrollArea, QGridLayout, QSizePolicy)
import engine
from widgets import T, icon, app_icon, Nav, Code, Map

COL = {k: T[k] for k in ('error', 'warning', 'info')}
WORD = {'error': ('error', 'errors'), 'warning': ('warning', 'warnings'), 'info': ('note', 'notes')}
CSS = '''
* { font-family: "Barlow Semi Condensed", "Segoe UI", sans-serif; font-size: 15px; color: @text; }
QMainWindow, QDialog, QWidget#root { background: @window; }
QToolTip { background: @raised; color: @text; border: 1px solid @line; padding: 4px 6px; }
QFrame#bar { background: @panel; border-bottom: 1px solid @deep; }
QFrame#side, QFrame#side QScrollArea, QWidget#sidein { background: @side; }
QScrollArea { background: transparent; border: none; }
QLabel#name { font-size: 19px; font-weight: 600; }
QLabel#meta, QLabel#where, QLabel#status, QLabel#soft { color: @soft; }
QLabel#verdict { font-size: 22px; font-weight: 600; }
QLabel#big { font-size: 30px; font-weight: 600; }
QLabel#title { font-size: 24px; font-weight: 600; }
QLabel#head { font-weight: 600; }
QLabel#detail { font-size: 16px; }
QLabel#fix { font-size: 17px; font-weight: 500; }
QFrame#fixbox { background: @panel; border-left: 3px solid @teal; }
QFrame#drop { background: @side; border: 2px dashed @line; border-radius: 8px; }
QFrame#drop[over="true"] { border-color: @teal; background: @panel; }
QPushButton { background: @raised; border: 1px solid @raised; border-radius: 4px; padding: 7px 14px; font-weight: 500; }
QPushButton:hover { background: #435766; }
QPushButton:pressed { background: @panel; }
QPushButton:focus { border-color: @teal; }
QPushButton:disabled { color: #82949f; background: @panel; border-color: @panel; }
QPushButton#main { background: @teal; color: #0c2622; border-color: @teal; font-weight: 600; }
QPushButton#main:hover { background: #74d3c4; }
QPushButton#main:focus { border: 2px solid @text; padding: 6px 13px; }
QPushButton#main:disabled { background: #47706b; border-color: #47706b; }
QPushButton#flat { background: transparent; border-color: transparent; }
QPushButton#flat:hover { background: @raised; } QPushButton#flat:focus { border-color: @teal; } QPushButton#flat:disabled { color: #82949f; }
QPushButton#tool { padding: 0; background: @panel; }
QPushButton#recent { text-align: left; background: transparent; border-color: transparent; padding: 8px 12px; }
QPushButton#recent:hover { background: @panel; } QPushButton#recent:focus { border-color: @teal; }
QPushButton#link { background: transparent; border-color: transparent; color: @teal; padding: 4px 6px; }
QPushButton#link:hover { background: @panel; } QPushButton#link:focus { border-color: @teal; }
QCheckBox { spacing: 8px; }
QCheckBox::indicator { width: 15px; height: 15px; border: 1px solid #7f93a0; border-radius: 3px; background: @side; }
QCheckBox::indicator:checked { background: @teal; border-color: @teal; image: url(CHECK); }
QCheckBox::indicator:focus { border: 2px solid @text; }
QComboBox { background: @raised; border: 1px solid @raised; border-radius: 4px; padding: 6px 10px; min-width: 200px; }
QComboBox:focus { border-color: @teal; } QComboBox QAbstractItemView { background: @raised; selection-background-color: #4b6272; border: 1px solid @line; }
QListWidget { background: @window; border: none; outline: none; }
QSplitter::handle { background: @deep; }
QScrollBar:vertical { background: transparent; width: 11px; } QScrollBar::handle:vertical { background: #4a5f6d; border-radius: 3px; min-height: 34px; margin: 0 3px; }
QScrollBar:horizontal { background: transparent; height: 11px; } QScrollBar::handle:horizontal { background: #4a5f6d; border-radius: 3px; min-width: 34px; margin: 3px 0; }
QScrollBar::handle:hover { background: #6a8292; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; } QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
'''


def css():
    s = CSS.replace('CHECK', os.path.join(engine.HERE, 'assets', 'check.png').replace('\\', '/'))
    for k in sorted(T, key=len, reverse=True):
        s = s.replace('@' + k, T[k])
    return s


def dress(app):
    """Fonts, colours and icon for the whole app."""
    for n in (400, 500, 600):
        QFontDatabase.addApplicationFont(os.path.join(engine.HERE, 'assets', 'barlow-semi-condensed-latin-%d-normal.ttf' % n))
    app.setStyle('Fusion')
    if hasattr(app.styleHints(), 'setColorScheme'):
        app.styleHints().setColorScheme(Qt.ColorScheme.Dark)       # dark window frame on Windows
    app.setStyleSheet(css())
    app.setWindowIcon(app_icon())


class Worker(QThread):
    done = Signal(object, str, float)
    step = Signal(str)

    def __init__(self, path, choices, library):
        super().__init__()
        self.path, self.choices, self.library = path, choices, library

    def run(self):
        t = time.time()
        d = engine.Doctor(self.path, self.step.emit, self.choices, self.library)
        try:
            d.run()
            self.done.emit(d, '', time.time() - t)
        except engine.BadMission as e:
            self.done.emit(None, str(e), 0)
        except OSError as e:
            self.done.emit(None, 'The file can not be read: %s' % (e.strerror or e), 0)
        except Exception:
            self.done.emit(None, 'Mission Doctor itself failed on this file. Please send this text to its author:\n\n' + traceback.format_exc()[-1200:], 0)


def source_of(f):
    """Heading a message is filed under, and its title without repeating that heading."""
    if f.area == 'Scripts':
        head, sep, rest = f.title.partition(': ')
        if sep and f.where.startswith(head):
            return head, rest[:1].upper() + rest[1:]
        return 'Loading scripts', f.title
    if f.title.startswith('Trigger ') and '": ' in f.title:
        return 'Triggers', f.title
    return f.area, f.title


class Row(QStyledItemDelegate):
    PAD = 34

    def sizeHint(self, o, i):
        if i.data(Qt.UserRole + 1):
            return QSize(100, 38)
        w = max(120, o.widget.width() - self.PAD - 26)      # leaves room for the scroll bar, shown or not
        r = o.fontMetrics.boundingRect(0, 0, w, 1000, Qt.TextWordWrap, i.data(Qt.UserRole + 2))
        return QSize(100, r.height() + 20)

    def paint(self, p, o, i):
        r, head = o.rect, i.data(Qt.UserRole + 1)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        if head:
            f = QFont(o.font)
            f.setWeight(QFont.DemiBold)
            p.setFont(f)
            p.setPen(QColor(T['soft']))
            box = r.adjusted(16, 10, -14, 0)
            p.drawText(box, Qt.AlignRight | Qt.AlignVCenter, str(head[1]))
            p.drawText(box, Qt.AlignLeft | Qt.AlignVCenter, QFontMetrics(f).elidedText(head[0], Qt.ElideMiddle, box.width() - 40))
            return p.restore()
        f = i.data(Qt.UserRole)
        sel = o.state & QStyle.State_Selected
        if sel or o.state & QStyle.State_MouseOver:
            p.fillRect(r, QColor(T['raised'] if sel else T['panel']))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(COL[f.level]))
        p.drawRoundedRect(QRectF(16, r.top() + 12, 4, r.height() - 24), 2, 2)
        p.setPen(QColor(T['text']))
        p.drawText(QRectF(self.PAD, r.top() + 9, o.widget.width() - self.PAD - 26, r.height() - 17), Qt.TextWordWrap | Qt.AlignVCenter, i.data(Qt.UserRole + 2))
        p.restore()


class Libraries(QDialog):
    """The user's own library collection, and which scripts in the open mission are libraries."""
    USES = (('missing', 'When the mission has no copy'), ('always', 'Always, instead of the mission\'s copy'), ('off', 'Not used'))

    def __init__(self, parent, mylibs, files):
        super().__init__(parent)
        self.setWindowTitle('Libraries')
        self.setAcceptDrops(True)
        self.libs, self.files, self.boxes = [dict(x) for x in mylibs], files, []
        self.resize(760, 640 if files else 460)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(6)
        top = QHBoxLayout()
        top.addWidget(QLabel('My libraries', objectName='verdict'), 1)
        self.addb = QPushButton('Add library', clicked=self.browse)
        top.addWidget(self.addb)
        v.addLayout(top)
        v.addWidget(QLabel('Add a script library, or the version of MOOSE you use, and your scripts are checked against it. '
                           'The app keeps its own copy, so add the file again after you update it.', wordWrap=True, objectName='soft'))
        self.note = QLabel(wordWrap=True)
        self.note.setTextFormat(Qt.PlainText)
        self.note.hide()
        v.addWidget(self.note)
        v.addSpacing(6)
        self.mine = self.table(v)
        self.fill()
        if files:
            v.addSpacing(12)
            v.addWidget(QLabel('Scripts in this mission', objectName='verdict'))
            v.addWidget(QLabel('Your own scripts are checked line by line. In a library, only syntax errors, load order and missing parts are reported.',
                               wordWrap=True, objectName='soft'))
            v.addSpacing(6)
            grid = self.table(v)
            for r, (name, fw, _, outside) in enumerate(sorted(files, key=lambda f: (bool(f[1]), f[0].lower()))):
                box = QComboBox()
                box.addItem('My script', 'mine')
                box.addItem('Library' + (': ' + fw if fw and fw != name else ''), 'library')
                box.setCurrentIndex(1 if fw else 0)
                self.row(grid, r, name + (' (from a folder on this PC)' if outside else ''), box)
                self.boxes.append((name, box, 'library' if fw else 'mine'))
            grid.setRowStretch(len(files), 1)
        v.addSpacing(8)
        bb = QHBoxLayout()
        bb.addStretch()
        bb.addWidget(QPushButton('Cancel', clicked=self.reject))
        ok = QPushButton('Save and check again' if parent.path else 'Save', objectName='main', clicked=self.accept)
        ok.setDefault(True)
        bb.addWidget(ok)
        v.addLayout(bb)

    def table(self, v):
        area, inner = QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame), QWidget(objectName='root')
        grid = QGridLayout(inner)
        grid.setContentsMargins(0, 0, 10, 0)
        grid.setHorizontalSpacing(10)
        grid.setColumnStretch(0, 1)
        area.setWidget(inner)
        v.addWidget(area, 1)
        return grid

    def row(self, grid, r, text, box):
        lab = QLabel(text)
        lab.setTextFormat(Qt.PlainText)
        lab.setToolTip(text)
        lab.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        box.setAccessibleName(text)
        box.setMinimumWidth(270)
        grid.addWidget(lab, r, 0)
        grid.addWidget(box, r, 1)

    def fill(self):
        while self.mine.count():
            old = self.mine.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        for r, x in enumerate(self.libs):
            box = QComboBox()
            for key, text in self.USES:
                box.addItem(text, key)
            box.setCurrentIndex([k for k, _ in self.USES].index(x['use']))
            box.currentIndexChanged.connect(lambda _, x=x, box=box: self.use(x, box.currentData()))
            self.row(self.mine, r, ' '.join(t for t in (x['framework'], x['version']) if t) + '  (%s)' % x['name'], box)
            rm = QPushButton('Remove', objectName='flat', clicked=lambda _=0, x=x: (self.libs.remove(x), self.fill()))
            rm.setAccessibleName('Remove ' + x['name'])
            self.mine.addWidget(rm, r, 2)
        if not self.libs:
            self.mine.addWidget(QLabel('Nothing added yet. You can also drop .lua files here.', objectName='soft'), 0, 0, 1, 3)
        self.mine.setRowStretch(max(1, len(self.libs)), 1)

    def use(self, x, use):
        x['use'] = use
        if use != 'off':       # one version of a library at a time
            for y in self.libs:
                if y is not x and y['framework'] == x['framework']:
                    y['use'] = 'off'
        QTimer.singleShot(0, self.fill)

    def browse(self):
        ps, _ = QFileDialog.getOpenFileNames(self, 'Add library', os.path.expanduser('~'), 'Lua scripts (*.lua)')
        self.add_files(ps)

    def dragEnterEvent(self, e):
        if any(u.toLocalFile().lower().endswith('.lua') for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.add_files([u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile().lower().endswith('.lua')])

    def add_files(self, paths):
        said = []
        for p in paths:
            name = os.path.basename(p)
            try:
                with open(p, 'rb') as fh:
                    data = fh.read()
                x = engine.read_library(p)
                bad = engine.L.syntax_error(x.src)
                if bad:
                    said.append('%s was not added: it has a syntax error on line %d.' % (name, bad[0]))
                    continue
                if len(engine.FrameworkApi.of(x.src).globals) == 0:
                    said.append('%s was not added: it does not define anything other scripts could use.' % name)
                    continue
                d = os.path.join(library_dir(), hashlib.sha1(data).hexdigest()[:12])
                os.makedirs(d, exist_ok=True)
                shutil.copyfile(p, os.path.join(d, name))
            except OSError as e:
                said.append('%s could not be added: %s' % (name, e.strerror or e))
                continue
            new = dict(name=name, framework=x.framework, version=x.version, path=os.path.join(d, name), use='missing')
            # the same library and version again is an update
            old = [y for y in self.libs if y['path'] == new['path'] or (y['framework'], y['version'], y['name'].lower()) == (new['framework'], new['version'], name.lower())]
            if old:
                new['use'] = old[0]['use']
                self.libs = [y for y in self.libs if y not in old]
            self.libs.append(new)
            if new['use'] != 'off':
                for y in self.libs[:-1]:
                    if y['framework'] == new['framework']:
                        y['use'] = 'off'
            said.append('%s %s.' % (' '.join(t for t in (x.framework, x.version) if t), 'updated' if old else 'added'))
        self.note.setText('\n'.join(said))
        self.note.setVisible(bool(said))
        self.fill()


def library_dir():
    return os.path.join(QStandardPaths.writableLocation(QStandardPaths.GenericDataLocation), 'MissionDoctor', 'libraries')


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('Mission Doctor ' + engine.VERSION)
        self.resize(1320, 840)
        self.setAcceptDrops(True)
        self.path, self.doc, self.worker, self.shown = None, None, None, 'all'
        self.cfg = QSettings('MissionDoctor', 'MissionDoctor')
        try:
            self.choices = dict(json.loads(self.cfg.value('choices', '{}')))
        except (ValueError, TypeError):
            self.choices = {}
        try:
            self.mylibs = [x for x in json.loads(self.cfg.value('mylibs', '[]')) if {'name', 'framework', 'version', 'path', 'use'} <= set(x) and os.path.exists(x['path'])]
        except (ValueError, TypeError):
            self.mylibs = []
        self.next = None
        try:
            self.fines = {k: set(v) for k, v in json.loads(self.cfg.value('fine', '{}')).items()}
        except (ValueError, TypeError, AttributeError):
            self.fines = {}
        root = QWidget(objectName='root')
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(self.build_bar())
        self.stack = QStackedWidget()
        self.stack.addWidget(self.build_start())
        self.stack.addWidget(self.build_results())
        v.addWidget(self.stack, 1)
        self.setCentralWidget(root)
        self.setMinimumSize(980, 600)
        self.start_page()
        QShortcut(QKeySequence.Open, self, self.browse)
        QShortcut(QKeySequence('F5'), self, lambda: self.path and self.open(self.path))
        self.fs = QFileSystemWatcher(self)
        self.wait = QTimer(self, singleShot=True, interval=900, timeout=self.changed)
        self.fs.fileChanged.connect(lambda _: self.wait.start())
        self.fs.directoryChanged.connect(lambda _: self.wait.start())
        self.stamp = None

    def build_bar(self):
        bar = QFrame(objectName='bar')
        h = QHBoxLayout(bar)
        h.setContentsMargins(16, 10, 14, 10)
        h.setSpacing(6)
        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(34, 34))
        h.addWidget(logo)
        h.addSpacing(8)
        names = QVBoxLayout()
        names.setSpacing(0)
        self.name = QLabel('Mission Doctor', objectName='name')
        self.meta = QLabel('Checks missions and their scripts before you fly', objectName='meta')
        for w in (self.name, self.meta):
            w.setTextFormat(Qt.PlainText)
            w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            names.addWidget(w)
        h.addLayout(names, 1)
        self.auto = QCheckBox('Check again when I save')
        self.auto.setChecked(self.cfg.value('auto', 'true') == 'true')
        self.auto.toggled.connect(lambda on: (self.cfg.setValue('auto', 'true' if on else 'false'), self.watch()))
        self.again = QPushButton('Check again', objectName='flat', clicked=lambda: self.open(self.path), enabled=False, icon=icon('again'))
        self.again.setToolTip('F5')
        self.save = QPushButton('Save report', objectName='flat', clicked=self.report, enabled=False, icon=icon('report'))
        self.libs = QPushButton('Libraries', objectName='flat', clicked=self.pick_libraries, icon=icon('scripts'))
        self.libs.setToolTip('Add your own libraries, and choose which scripts are libraries')
        self.openb = QPushButton('Open mission', objectName='main', clicked=self.browse, icon=icon('open', '#0c2622'))
        self.openb.setToolTip('Ctrl+O')
        h.addWidget(self.auto)
        h.addSpacing(8)
        for w in (self.libs, self.again, self.save, self.openb):
            h.addWidget(w)
        return bar

    def build_start(self):
        page = QWidget()
        o = QVBoxLayout(page)
        o.setContentsMargins(60, 40, 60, 40)
        o.addStretch(1)
        self.drop = QFrame(objectName='drop')
        self.drop.setMaximumWidth(760)
        self.drop.setMinimumWidth(620)
        dv = QVBoxLayout(self.drop)
        dv.setContentsMargins(44, 44, 44, 44)
        dv.setSpacing(8)
        self.msg = QLabel(wordWrap=True, objectName='big', alignment=Qt.AlignCenter)
        self.sub = QLabel(wordWrap=True, objectName='soft', alignment=Qt.AlignCenter)
        self.sub.setTextInteractionFlags(Qt.TextSelectableByMouse)
        for w in (self.msg, self.sub):
            w.setTextFormat(Qt.PlainText)
            dv.addWidget(w)
        o.addWidget(self.drop, 0, Qt.AlignHCenter)
        o.addSpacing(26)
        self.recent = QWidget()
        self.recent.setFixedWidth(620)
        self.rl = QVBoxLayout(self.recent)
        self.rl.setContentsMargins(0, 0, 0, 0)
        self.rl.setSpacing(2)
        o.addWidget(self.recent, 0, Qt.AlignHCenter)
        o.addStretch(2)
        return page

    def build_results(self):
        split = QSplitter()
        split.setHandleWidth(1)
        side = QFrame(objectName='side')
        side.setFixedWidth(232)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(0, 18, 0, 12)
        sv.setSpacing(2)
        self.verdict = QLabel(objectName='verdict', wordWrap=True)
        self.verdict.setContentsMargins(20, 0, 14, 12)
        sv.addWidget(self.verdict)
        self.filters, self.group = {}, QButtonGroup(self)
        for k, t in (('all', 'Everything'), ('error', 'Errors'), ('warning', 'Warnings'), ('info', 'Notes'), ('fine', 'Hidden')):
            b = Nav(t, COL.get(k))
            b.clicked.connect(lambda _, k=k: self.filter(k))
            self.group.addButton(b)
            self.filters[k] = b
            sv.addWidget(b)
        sv.addSpacing(18)
        head = QLabel('Libraries used', objectName='head')
        head.setContentsMargins(20, 0, 0, 2)
        sv.addWidget(head)
        area = QScrollArea(widgetResizable=True)
        inner = QWidget(objectName='sidein')
        iv = QVBoxLayout(inner)
        iv.setContentsMargins(20, 2, 10, 0)
        self.liblist = QLabel(objectName='soft', wordWrap=True, alignment=Qt.AlignTop)
        self.liblist.setTextFormat(Qt.PlainText)
        iv.addWidget(self.liblist)
        iv.addStretch()
        area.setWidget(inner)
        sv.addWidget(area, 1)
        self.status = QLabel(objectName='status', wordWrap=True)
        self.status.setContentsMargins(20, 6, 12, 0)
        sv.addWidget(self.status)
        split.addWidget(side)

        self.list = QListWidget()
        self.list.setItemDelegate(Row(self.list))
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setMinimumWidth(290)
        self.list.currentItemChanged.connect(self.show_item)
        split.addWidget(self.list)

        right = QSplitter(Qt.Vertical)
        right.setHandleWidth(1)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget(objectName='root')
        rv = QVBoxLayout(body)
        rv.setContentsMargins(28, 22, 24, 20)
        rv.setSpacing(6)
        self.title = QLabel(wordWrap=True, objectName='title')
        self.where = QLabel(wordWrap=True, objectName='where')
        self.detail = QLabel(wordWrap=True, objectName='detail')
        self.fix = QLabel(wordWrap=True, objectName='fix')
        for w in (self.title, self.where, self.detail, self.fix):
            w.setTextInteractionFlags(Qt.TextSelectableByMouse)
            w.setTextFormat(Qt.PlainText)
        self.fixbox = QFrame(objectName='fixbox')
        fb = QVBoxLayout(self.fixbox)
        fb.setContentsMargins(16, 11, 16, 12)
        fb.setSpacing(2)
        fb.addWidget(QLabel('How to fix it', objectName='soft'))
        fb.addWidget(self.fix)
        self.code = Code()
        for w, gap in ((self.title, 0), (self.where, 10), (self.detail, 10), (self.fixbox, 10), (self.code, 10)):
            rv.addWidget(w)
            rv.addSpacing(gap)
        self.fine = QPushButton('This is fine', clicked=self.toggle_fine)
        self.fine.setToolTip('Hide this message for this mission')
        self.copy = QPushButton('Copy', objectName='flat', clicked=self.copy_text, icon=icon('copy'))
        self.copy.setToolTip('Copy this message as text')
        fl = QHBoxLayout()
        fl.addWidget(self.fine)
        fl.addWidget(self.copy)
        fl.addStretch()
        rv.addLayout(fl)
        rv.addStretch(1)
        scroll.setWidget(body)
        right.addWidget(scroll)
        self.map = Map()
        right.addWidget(self.map)
        right.setSizes([470, 260])
        right.setStretchFactor(0, 2)
        right.setStretchFactor(1, 1)
        right.setChildrenCollapsible(False)
        split.addWidget(right)
        split.setSizes([232, 360, 700])
        split.setStretchFactor(2, 1)
        split.setChildrenCollapsible(False)
        return split

    # start page
    def recents(self):
        try:
            r = json.loads(self.cfg.value('recent', '[]'))
        except ValueError:
            r = []
        return [p for p in r if isinstance(p, str) and os.path.exists(p)][:5]

    def start_page(self):
        self.message('Drop a mission here', 'A .miz, or a single .lua script. Your file is only read, never changed.', True)

    # opening
    def message(self, big, small='', recent=False):
        self.msg.setText(big)
        self.sub.setText(small)
        self.sub.setVisible(bool(small))
        while self.rl.count():
            self.rl.takeAt(0).widget().deleteLater()
        paths = self.recents() if recent else []
        if paths:
            self.rl.addWidget(QLabel('Recent', objectName='head'))
        for p in paths:
            b = QPushButton(objectName='recent', clicked=lambda _=0, p=p: self.open(p))
            b.setText(QFontMetrics(b.font()).elidedText(os.path.basename(p) + '   ' + os.path.dirname(p), Qt.ElideRight, 560).replace('&', '&&'))
            b.setToolTip(p)
            self.rl.addWidget(b)
        self.stack.setCurrentIndex(0)

    def dragEnterEvent(self, e):
        if any(u.toLocalFile().lower().endswith(('.miz', '.lua')) for u in e.mimeData().urls()):
            e.acceptProposedAction()
            self.glow(True)

    def dragLeaveEvent(self, _):
        self.glow(False)

    def glow(self, on):
        self.drop.setProperty('over', on)
        self.drop.style().unpolish(self.drop)
        self.drop.style().polish(self.drop)

    def dropEvent(self, e):
        self.glow(False)
        for u in e.mimeData().urls():
            if u.toLocalFile().lower().endswith(('.miz', '.lua')):
                return self.open(u.toLocalFile())

    def browse(self):
        start = self.cfg.value('dir', '') or os.path.join(os.path.expanduser('~'), 'Saved Games', 'DCS', 'Missions')
        p, _ = QFileDialog.getOpenFileName(self, 'Open mission', start, 'DCS missions and scripts (*.miz *.lua)')
        if p:
            self.open(p)

    def open(self, path):
        if not path:
            return
        if self.worker and self.worker.isRunning():
            self.next = path        # finish the current one quietly, then do this
            if path != self.path:
                self.clear(path)
            return
        if path != self.path or not self.doc:
            self.clear(path)
        self.path = path
        self.cfg.setValue('dir', os.path.dirname(path))
        self.cfg.setValue('recent', json.dumps([path] + [p for p in self.recents() if p != path]))
        self.stamp = self.mtime()
        self.name.setText(os.path.basename(path))
        self.meta.setText('Checking')
        self.libs.setEnabled(False)
        self.save.setEnabled(False)
        self.again.setEnabled(False)
        self.worker = Worker(path, self.choices, [(x['path'], x['use']) for x in self.mylibs if x['use'] != 'off'])
        self.worker.step.connect(self.meta.setText)
        self.worker.done.connect(self.finished)
        self.worker.start()

    def clear(self, path):
        """Take the previous mission off the screen."""
        self.doc, self.shown = None, 'all'
        self.list.clear()
        self.map.load(None)
        self.name.setText(os.path.basename(path))
        self.meta.setText('Checking')
        self.save.setEnabled(False)
        self.message('Checking ' + os.path.basename(path))

    def mtime(self):
        try:
            s = os.stat(self.path)
            return s.st_mtime_ns, s.st_size
        except OSError:
            return None

    def watch(self):
        old = self.fs.files() + self.fs.directories()
        if old:
            self.fs.removePaths(old)
        if self.path and self.auto.isChecked() and os.path.exists(self.path):
            self.fs.addPaths([self.path, os.path.dirname(os.path.abspath(self.path))])

    def changed(self):
        m = self.mtime()
        if self.auto.isChecked() and m and m != self.stamp:
            self.open(self.path)

    def finished(self, doc, err, secs):
        if self.next:
            p, self.next = self.next, None
            self.worker.wait()
            return self.open(p)
        self.again.setEnabled(True)
        keep = self.list.currentItem().data(Qt.UserRole).title if self.list.currentItem() else None
        self.doc = doc
        self.save.setEnabled(bool(doc))
        self.libs.setEnabled(True)
        self.watch()
        if not doc:
            self.meta.setText('Could not be checked')
            return self.message('This file could not be checked', err)
        fw, dml = [], 0
        for n, v, _, yours in doc.stats['frameworks']:
            if n.startswith('DML '):
                dml += 1
            else:
                fw.append((n + ' ' + v).strip() + (' (yours)' if yours else ''))
        fw = list(dict.fromkeys(fw)) + (['DML (%d module%s)' % (dml, '' if dml == 1 else 's')] if dml else [])
        self.liblist.setText('\n'.join(fw) or 'None')
        n = doc.stats['scripts']
        info = []
        if doc.mis:
            m = doc.mis
            info = [str(m.m.get('theatre', '')), '%d groups' % len(m.group_list), '%d triggers' % len(doc.trig)]
        self.meta.setText(', '.join([x for x in info if x] + ['%d script%s checked' % (n, '' if n == 1 else 's')]))
        dyn = getattr(doc, 'stats_dynamic', 0)
        self.status.setText(('%d name%s built while a script runs could not be checked.\n' % (dyn, '' if dyn == 1 else 's') if dyn else '') + 'Checked in %.1f s' % secs)
        self.map.load(doc.mis)
        self.map.setVisible(bool(doc.mis))
        self.refresh(keep)

    # messages the user has said are fine
    def slot(self):
        return os.path.normcase(os.path.abspath(self.path))

    def is_fine(self, f):
        return set(f.ids()) <= self.fines.get(self.slot(), set())

    def toggle_fine(self):
        it = self.list.currentItem()
        if not it:
            return
        f, row = it.data(Qt.UserRole), self.list.currentRow()
        known = self.fines.setdefault(self.slot(), set())
        if self.is_fine(f):
            known -= set(f.ids())
        else:
            known |= set(f.ids())
        self.cfg.setValue('fine', json.dumps({k: sorted(v) for k, v in self.fines.items() if v}))
        self.refresh(row=row)

    def refresh(self, keep=None, row=0):
        out = self.doc.out
        fine = [f for f in out if self.is_fine(f)]
        c = {k: sum(f.level == k and not self.is_fine(f) for f in out) for k in COL}
        self.filters['all'].set(len(out) - len(fine))
        for k in COL:
            self.filters[k].set(c[k])
            self.filters[k].setEnabled(c[k] > 0)
        self.filters['fine'].set(len(fine))
        self.filters['fine'].setVisible(bool(fine))
        e, w = c['error'], c['warning']
        self.verdict.setText('%d error%s to fix' % (e, '' if e == 1 else 's') if e else 'No errors, %d warning%s' % (w, '' if w == 1 else 's') if w else 'No errors')
        c['fine'] = len(fine)
        if not out:
            return self.message('No problems found', 'Everything I can check looks right. Fly it once to be sure.')
        shown = self.shown
        if shown != 'all' and not c.get(shown):
            shown = 'all'
        if shown == 'all' and len(fine) == len(out):
            shown = 'fine'
        self.filter(shown, keep, row)
        self.stack.setCurrentIndex(1)

    def pick_libraries(self):
        d = Libraries(self, self.mylibs, self.doc.stats['files'] if self.doc else [])
        if d.exec() != QDialog.Accepted:
            return
        for name, box, was in d.boxes:
            if box.currentData() != was:
                self.choices[name.lower()] = box.currentData()
        self.mylibs = d.libs
        self.cfg.setValue('choices', json.dumps(self.choices))
        self.cfg.setValue('mylibs', json.dumps(self.mylibs))
        if self.path:
            self.open(self.path)

    # results
    def filter(self, k, keep=None, row=0):
        self.shown = k
        self.filters[k].setChecked(True)
        self.list.clear()
        groups = {}
        for f in self.doc.out:
            if self.is_fine(f) == (k == 'fine') and k in ('all', 'fine', f.level):
                groups.setdefault(source_of(f)[0], []).append(f)
        rows, pick = [], None
        for head, fs in groups.items():
            h = QListWidgetItem()
            h.setFlags(Qt.NoItemFlags)
            h.setData(Qt.UserRole + 1, (head, len(fs)))
            h.setData(Qt.AccessibleTextRole, '%s, %d' % (head, len(fs)))
            self.list.addItem(h)
            titles = [source_of(f)[1] for f in fs]
            for f, t in zip(fs, titles):
                it = QListWidgetItem()
                it.setData(Qt.UserRole, f)
                line = re.search(r', line (\d+)', f.where)
                it.setData(Qt.UserRole + 2, t + ' (line %s)' % line[1] if line and titles.count(t) > 1 else t)
                it.setData(Qt.AccessibleTextRole, WORD[f.level][0] + ': ' + f.title)
                self.list.addItem(it)
                rows.append(it)
                if keep == f.title and pick is None:
                    pick = it
        if rows:
            self.list.setCurrentItem(pick or min(rows, key=lambda it: abs(self.list.row(it) - row) if row else 0))
        if not row and not pick:
            self.list.scrollToTop()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.list.doItemsLayout()

    def show_item(self, it, _=None):
        if not it:
            return
        f = it.data(Qt.UserRole)
        if f is None:
            return
        t = source_of(f)[1] if f.area == 'Scripts' else f.title
        for w, t in ((self.title, t), (self.where, f.where), (self.detail, f.detail), (self.fix, f.fix)):
            w.setText(t)
            w.setVisible(bool(t))
        self.fixbox.setVisible(bool(f.fix))
        back = self.is_fine(f)
        self.fine.setText('Show this again' if back else 'This is fine')
        self.fine.setIcon(icon('show' if back else 'fine'))
        self.code.setVisible(bool(f.snippet))
        if f.snippet:
            self.code.show_snippet(f)
        self.map.auto = True
        self.map.focus_on(f)

    def copy_text(self):
        f = self.list.currentItem().data(Qt.UserRole) if self.list.currentItem() else None
        if f:
            QGuiApplication.clipboard().setText('\n'.join(x for x in (f.title, f.where, f.detail, f.fix and 'Fix: ' + f.fix, f.snippet) if x))
            self.copy.setText('Copied')
            QTimer.singleShot(1500, lambda: self.copy.setText('Copy'))

    def report(self):
        p, _ = QFileDialog.getSaveFileName(self, 'Save report', os.path.splitext(self.path)[0] + ' report.html', 'Web page (*.html)')
        if p:
            with open(p, 'w', encoding='utf8') as fh:
                fh.write(report_html(self.doc))


def report_html(doc):
    e = html.escape
    rows = ''.join('<article class="%s"><h2>%s</h2><p class="m">%s%s</p><p>%s</p>%s%s</article>' % (
        f.level, e(f.title), WORD[f.level][0].capitalize(), e(' in ' + f.where) if f.where else '', e(f.detail),
        '<p><b>Fix:</b> %s</p>' % e(f.fix) if f.fix else '', '<pre>%s</pre>' % e(f.snippet) if f.snippet else '') for f in doc.out) or '<p>No problems found.</p>'
    c = ', '.join('%d %s' % (n, WORD[k][n != 1]) for k in COL for n in [sum(f.level == k for f in doc.out)])
    return ('<!DOCTYPE html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>%s</title><style>'
            'body{font:16px/1.5 system-ui,sans-serif;background:#24313b;color:#eaf0f3;max-width:820px;margin:40px auto;padding:0 20px}h1{font-size:26px;margin:0}'
            'h2{font-size:18px;margin:0}article{border-top:1px solid #40525f;padding:18px 0}.m{margin:2px 0 8px}.error .m{color:#ff8370}.warning .m{color:#f4c25a}.info .m{color:#93bbe0}'
            'p{margin:6px 0}pre{background:#18222a;padding:12px;border-radius:5px;overflow:auto;font-size:13px}</style><h1>%s</h1><p>%s</p>%s</html>'
            % (e(os.path.basename(doc.path)), e(os.path.basename(doc.path)), c, rows))


if __name__ == '__main__':
    app = QApplication(sys.argv)
    if sys.platform == 'win32':      # own taskbar icon instead of Python's
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('MissionDoctor')
    dress(app)
    w = Window()
    w.show()
    if len(sys.argv) > 1 and os.path.exists(sys.argv[1]):
        w.open(sys.argv[1])
    sys.exit(app.exec())
