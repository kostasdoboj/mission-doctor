"""Mission Doctor engine: opens a .miz (or a .lua) and reports what is broken."""
import collections, difflib, hashlib, io, json, os, re, sys, zipfile
from dataclasses import dataclass, field
import luatools as L

VERSION = '0.6.1'
ERROR, WARNING, INFO = 'error', 'warning', 'info'
HERE = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
API = json.load(open(os.path.join(HERE, 'api.json')))
MAX_FILE = 200 * 1024 * 1024


@dataclass
class Finding:
    level: str
    area: str          # Scripts, Triggers, Radios, Mission
    title: str
    detail: str = ''
    fix: str = ''
    where: str = ''
    snippet: str = ''
    items: list = field(default_factory=list)     # when set, "this is fine" is remembered for each of these

    def ids(self):
        """What to remember when the user says this is fine. Line numbers are left out, because they move."""
        if self.items:
            return list(self.items)
        code = next((x[8:].strip() for x in self.snippet.split('\n') if x.startswith('>')), '')
        return ['|'.join((re.sub(r'\bline \d+', 'line', self.title), re.sub(r'\bline \d+', 'line', self.where), code))]


@dataclass
class Script:
    name: str
    src: str
    phase: float = None     # seconds after start; -1 before start; None = unknown
    order: tuple = (0, 0)
    where: str = ''
    loaded: bool = True
    framework: str = None
    version: str = ''
    toks: list = None
    broken: bool = False
    gate: bool = False      # the trigger also has other conditions
    inline: bool = False
    generic: bool = False   # recognised by its shape, not by name
    outside: bool = False   # read from a folder on this PC
    mine: bool = False      # from the user's own library collection


class BadMission(Exception):
    pass


def vals(t):
    """Lua array/table values in key order."""
    if not isinstance(t, dict):
        return []
    try:
        return [t[k] for k in sorted(t)]
    except TypeError:
        return list(t.values())


def close(name, names, cutoff=.72):
    norm = lambda s: re.sub(r'[\W_]+', '', str(s)).lower()
    same = [n for n in names if norm(n) == norm(name) and norm(name)]
    if same:
        return same[0]
    m = difflib.get_close_matches(str(name), [str(n) for n in names], 1, cutoff)
    return m[0] if m else None


# ---------------------------------------------------------------- mission file

class Mission:
    def __init__(self, path):
        self.path, self.damaged = path, []
        try:
            # read it all at once: Windows locks a file for as long as it is open, and DCS must be able to save it
            with open(path, 'rb') as fh:
                z = zipfile.ZipFile(io.BytesIO(fh.read()))
        except Exception:
            raise BadMission('This file is not a valid .miz (a .miz is a ZIP file, and this one can not be opened).')
        self.files, self.raw = {}, z
        for i in z.infolist():
            if i.is_dir():
                continue
            n = i.filename.replace('\\', '/')
            if not i.flag_bits & 0x800:
                try:
                    n = i.filename.encode('cp437').decode('utf8').replace('\\', '/')
                except (UnicodeEncodeError, UnicodeDecodeError):
                    pass
            self.files[n] = i
        if 'mission' not in self.files:
            raise BadMission('There is no "mission" file inside this .miz, so DCS can not open it either.')
        try:
            self.m = L.parse_data(self.text('mission')).get('mission')
        except L.DataError as e:
            raise BadMission('The "mission" file inside is damaged: %s.' % e)
        if not isinstance(self.m, dict):
            raise BadMission('The "mission" file inside is empty or damaged.')
        self.dict = self.data('l10n/DEFAULT/dictionary', 'dictionary')
        self.res = self.data('l10n/DEFAULT/mapResource', 'mapResource')
        self.wh = self.data('warehouses', 'warehouses')
        self.lower = {n.lower(): n for n in self.files}
        self.index()

    def text(self, name):
        i = self.files[name]
        if i.file_size > MAX_FILE:
            raise BadMission('"%s" inside the mission is unreasonably large.' % name)
        try:
            b = self.raw.read(i)
        except Exception:
            raise BadMission('"%s" inside the mission is corrupted.' % name)
        try:
            return b.decode('utf8')
        except UnicodeDecodeError:
            return b.decode('cp1252', 'replace')

    def data(self, name, key):
        if name not in self.files:
            return {}
        try:
            d = L.parse_data(self.text(name)).get(key)
        except L.DataError as e:
            self.damaged.append((name, str(e)))
            return {}
        return d if isinstance(d, dict) else {}

    def tr(self, s):
        return self.dict.get(s, s) if isinstance(s, str) else s

    def index(self):
        self.groups, self.units, self.zones = {}, {}, {}          # by id
        self.group_list, self.unit_list, self.static_names = [], [], []
        for side, c in (self.m.get('coalition') or {}).items():
            for co in vals((c or {}).get('country')):
                for cat in ('plane', 'helicopter', 'vehicle', 'ship', 'static'):
                    for g in vals((co.get(cat) or {}).get('group')):
                        if not isinstance(g, dict):
                            continue
                        g['_side'], g['_cat'] = side, cat
                        g['_name'] = str(self.tr(g.get('name', '')))
                        self.groups[g.get('groupId')] = g
                        self.group_list.append(g)
                        for u in vals(g.get('units')):
                            if not isinstance(u, dict):
                                continue
                            u['_group'] = g
                            u['_name'] = str(self.tr(u.get('name', '')))
                            self.units[u.get('unitId')] = u
                            self.unit_list.append(u)
                            if cat == 'static':
                                self.static_names.append(u['_name'])
        for z in vals((self.m.get('triggers') or {}).get('zones')):
            if isinstance(z, dict):
                self.zones[z.get('zoneId')] = str(z.get('name', ''))
        self.zone_words = set()
        for z in vals((self.m.get('triggers') or {}).get('zones')):
            for p in vals(z.get('properties')) if isinstance(z, dict) else []:
                if isinstance(p, dict):
                    self.zone_words |= {w.strip() for w in re.split(r'[,;|\s]+', str(p.get('value', ''))) + str(p.get('value', '')).split(',')}
        self.drawings = []
        for lay in vals((self.m.get('drawings') or {}).get('layers')):
            self.drawings += [str(o.get('name')) for o in vals((lay or {}).get('objects')) if isinstance(o, dict)]
        self.names = {
            'group': {g['_name'] for g in self.group_list if g['_cat'] != 'static'},
            'unit': {u['_name'] for u in self.unit_list if u['_group']['_cat'] != 'static'},
            'static': set(self.static_names) | {g['_name'] for g in self.group_list if g['_cat'] == 'static'},
            'zone': set(self.zones.values()),
        }

    def resource(self, key):
        """(file name, exists) for a ResKey or a plain file name."""
        f = self.res.get(key, key)
        for d in ('l10n/DEFAULT/', ''):
            hit = self.lower.get((d + str(f)).lower())
            if hit:
                return f, hit
        for n in self.files:
            if n.lower().startswith('l10n/') and n.lower().endswith('/' + str(f).lower()):
                return f, n
        return f, None


# -------------------------------------------------------------------- scripts

FRAMEWORKS = [
    ('MOOSE', re.compile(r'MOOSE GITHUB Commit|(?m:^function BASE:Inherit\b)')),
    ('MIST', re.compile(r'(?m)^\s*mist\.majorVersion\s*=')),
    ('Skynet IADS', re.compile(r'(?m)^\s*SkynetIADS\s*=\s*\{')),
    ('CTLD', re.compile(r'(?m)^\s*(ctld\.Version\s*=|function ctld\.initialize\b|function ctld\.spawnGroupAtTrigger\b)')),
    ('CSAR', re.compile(r'(?m)^\s*function csar\.\w+')),
    ('STTS', re.compile(r'(?m)^\s*function STTS\.\w+')),
    ('Hound ELINT', re.compile(r'(?m)^\s*HOUND\s*=\s*\{')),
    ('SPGG', re.compile(r'(?m)^\s*spgg\s*=\s*(spgg\s+or\s*)?\{')),
    ('Simple Group Saving', re.compile(r'(?mi)^\s*(local\s+)?SaveScheduleUnits\s*=|^[-\s]*Simple Group Saving by Pikey')),
    ('Simple Static Saving', re.compile(r'(?m)^\s*SaveScheduleStatics\s*=')),
    ('Simple Warehouse Saving', re.compile(r'Simple Warehouse Saving by Pikey')),
    ('EWRS', re.compile(r'(?m)^\s*ewrs\s*=\s*\{')),
    ('Splash Damage', re.compile(r'(?m)^\s*(splash_damage_options|explTable)\s*=\s*\{')),
    ('RotorOps', re.compile(r'(?m)^\s*RotorOps\s*=\s*\{')),
    ('VEAF', re.compile(r'(?m)^\s*veaf\s*=\s*\{')),
    ('AIEN', re.compile(r'(?m)^\s*AIEN\s*=\s*\{')),
    ('DSMC', re.compile(r'(?m)^\s*(DSMC|EMBD)\s*=\s*\{')),
]
DML_MODULE = re.compile(r'(?m)^[ \t]*(\w+)\.requiredLibs\s*=\s*\{(.*?)\}', re.S)
MARKS = re.compile(r'(?i)\bversion\b|\blicen[sc]e\b|copyright|github\.com|\bauthors?\b|\bwritten by\b|forums?\.(eagle\.ru|dcs\.world)')


def namespace(src):
    """The global table a script keeps most of its functions in, and how many are there."""
    c = collections.Counter(re.findall(r'(?m)^[ \t]*function\s+([A-Za-z_]\w*)[.:]\w', src))
    c.update(re.findall(r'(?m)^[ \t]*([A-Za-z_]\w*)\.\w+\s*=\s*function\b', src))
    own = set(re.findall(r'(?m)^[ \t]*local[ \t]+(\w+)', src))
    for name in list(c):
        if name in API['dcs'] or name in LUA_GLOBALS or name == 'self' or name in own:
            del c[name]
    return c.most_common(1)[0] if c else (None, 0)
LUA_GLOBALS = set('''assert collectgarbage dofile error getfenv getmetatable ipairs load loadfile loadstring next pairs pcall
 print rawequal rawget rawset select setfenv setmetatable tonumber tostring type unpack xpcall _G _VERSION coroutine debug
 math string table os io lfs require package module newproxy loadlib self arg
 Object SceneryObject Unit Group Airbase Weapon StaticObject Controller Spot Warehouse CoalitionObject timer land atmosphere world coalition
 trigger coord env missionCommands country AI radio net log VoiceChat Export DCS a_out_text_delay getValueDictByKey getValueResourceByKey
 Disposition Scenery socket Tacview worker mission dcs'''.split())
KEYWORDS = set('and break do else elseif end false for function if in local nil not or repeat return then true until while'.split())

# function -> [(argument number, kind)]. '*' in a kind: a table of names is fine too.
REFS = {
    'Group.getByName': [(1, 'group')], 'Unit.getByName': [(1, 'unit')], 'StaticObject.getByName': [(1, 'static')],
    'trigger.misc.getZone': [(1, 'zone')],
    'GROUP:FindByName': [(1, 'group')], 'UNIT:FindByName': [(1, 'unit')], 'CLIENT:FindByName': [(1, 'unit')],
    'STATIC:FindByName': [(1, 'static')],
    'ZONE:New': [(1, 'zone')], 'ZONE:FindByName': [(1, 'zone')], 'ZONE_POLYGON:FindByName': [(1, 'zone')],
    'ZONE_POLYGON:NewFromGroupName': [(1, 'group')],
    'SPAWN:New': [(1, 'group')], 'SPAWN:NewWithAlias': [(1, 'group')], 'SPAWNSTATIC:NewFromStatic': [(1, 'static')],
    'SQUADRON:New': [(1, 'group')], 'PLATOON:New': [(1, 'group')], 'FLOTILLA:New': [(1, 'group')],
    'FLIGHTGROUP:New': [(1, 'group')], 'ARMYGROUP:New': [(1, 'group')], 'NAVYGROUP:New': [(1, 'group')],
    'AIRBOSS:New': [(1, 'unit')], 'RESCUEHELO:New': [(1, 'unit'), (2, 'group')],
    'RECOVERYTANKER:New': [(1, 'unit'), (2, 'group')], 'CARGO_GROUP:New': [],
    'AIRWING:New': [(1, 'any')], 'BRIGADE:New': [(1, 'any')], 'FLEET:New': [(1, 'any')], 'WAREHOUSE:New': [(1, 'any')],
    'mist.getLeadPos': [(1, 'group')], 'mist.respawnGroup': [(1, 'group')], 'mist.cloneGroup': [(1, 'group')],
    'mist.teleportGroup': [(1, 'group')], 'mist.getGroupRoute': [(1, 'group')], 'mist.getGroupData': [(1, 'group')],
    'mist.groupToRandomZone': [(1, 'group'), (2, 'zone')], 'mist.getRandomPointInZone': [(1, 'zone')],
    'mist.cloneInZone': [(1, 'group'), (2, 'zone')], 'mist.respawnInZone': [(1, 'group'), (2, 'zone')],
    'mist.teleportInZone': [(1, 'group'), (2, 'zone')], 'mist.getUnitsInZones': [(2, 'zone')],
    'ctld.spawnGroupAtTrigger': [(3, 'zone')], 'ctld.preLoadTransport': [(1, 'unit')], 'ctld.createExtractZone': [(1, 'zone')],
    'ctld.createRadioBeaconAtZone': [(1, 'zone')], 'ctld.activatePickupZone': [(1, 'zone')],
    'ctld.deactivatePickupZone': [(1, 'zone')], 'ctld.spawnCrateAtZone': [(3, 'zone')],
    'ctld.countDroppedGroupsInZone': [(1, 'zone')], 'ctld.cratesInZone': [(1, 'zone')],
}
METHOD_REFS = {
    'addSAMSite': [(1, 'group')], 'getSAMSiteByGroupName': [(1, 'group')],
    'addEarlyWarningRadar': [(1, 'unit')], 'getEarlyWarningRadarByUnitName': [(1, 'unit')],
    'addSAMSitesByPrefix': [(1, 'group^')], 'addEarlyWarningRadarsByPrefix': [(1, 'unit^')],
}
SET_KINDS = {'SET_GROUP': 'group~', 'SET_UNIT': 'unit~', 'SET_CLIENT': 'unit~', 'SET_STATIC': 'static~', 'SET_ZONE': 'zone~',
             'SET_OPSGROUP': 'group~'}
FLAG_READ = {'trigger.misc.getUserFlag': 1}
FLAG_SET = {'trigger.action.setUserFlag': 1}
SOUND_FN = {'trigger.action.outSound': 1, 'trigger.action.outSoundForCoalition': 2, 'trigger.action.outSoundForGroup': 2,
            'trigger.action.outSoundForCountry': 2, 'trigger.action.outSoundForUnit': 2, 'trigger.action.radioTransmission': 1,
            'USERSOUND:New': 1}
KIND_TEXT = {'group': 'group', 'unit': 'unit', 'static': 'static object', 'zone': 'trigger zone', 'any': 'unit, group or static'}


class FrameworkApi:
    """What a framework file defines, read from the copy inside the mission so it always matches its version."""
    cache = {}

    def __init__(self, src):
        self.functions = set(re.findall(r'(?m)^\s*function\s+([\w.]+)\s*\(', src))
        self.functions |= {a for a in re.findall(r'(?m)^\s*([A-Za-z_][\w.]*)\s*=\s*function\b', src)}
        self.globals = set(re.findall(r'(?m)^(?:do\s+)?\s*([A-Za-z_]\w*)\s*=[^=]', src))
        self.globals |= set(re.findall(r'(?m)^\s*function\s+([A-Za-z_]\w*)', src))
        self.fields = set(re.findall(r'(?m)^\s*([A-Za-z_]\w*\.\w+)\s*=[^=]', src))
        self.src = src
        self.open = set(re.findall(r'(?m)^[ \t]*([A-Za-z_]\w*)\s*\[[^\]\n]*\]\s*=[^=]', src))      # tables filled while running
        self.colon = collections.defaultdict(set)
        for c, m in re.findall(r'(?m)^\s*function\s+([\w.]+):(\w+)\s*\(', src):
            self.colon[c].add(m)
        for c, m in re.findall(r'@function \[parent=#?([\w.]+)\]\s*(\w+)', src):
            self.colon[c].add(m)
        self.dot = collections.defaultdict(set)
        for c, m in re.findall(r'(?m)^\s*function\s+([A-Z]\w*)\.(\w+)\s*\(', src):
            self.dot[c].add(m)
        self.methods = set().union(*self.colon.values()) if self.colon else set()
        self.methods |= set(re.findall(r'[.](\w+)\s*=\s*function\b', src))
        self.methods |= set(re.findall(r'[.](\w+)\s*=\s*[A-Za-z_][\w.]*\s*(?:--.*)?$', src, re.M))
        for args in re.findall(r':AddTransition\(([^)\n]*)\)', src):
            ev = re.findall(r'["\'](\w+)["\']', args)
            self.methods |= set(ev)
        self.parents = {}
        body = re.compile(r'(?m)^\s*function\s+([A-Z]\w*):New\w*\s*\(')
        for m in body.finditer(src):
            i = re.search(r':Inherit\(\s*self\s*,\s*([A-Z]\w*)', src[m.end():m.end() + 4000])
            nxt = body.search(src, m.end())
            if i and (not nxt or m.end() + i.start() < nxt.start()):
                self.parents.setdefault(m[1], i[1])

    @classmethod
    def of(cls, src):
        k = hashlib.sha1(src.encode('utf8', 'replace')).digest()
        if k not in cls.cache:
            cls.cache[k] = cls(src)
        return cls.cache[k]


def identify(s, choice=None):
    """Decide whether a script is a library. choice: the user's own answer, 'library' or 'mine'."""
    if choice == 'mine':
        return
    for name, rx in FRAMEWORKS:
        if rx.search(s.src):
            s.framework = name
            break
    root, count = namespace(s.src)
    if not s.framework:
        d = DML_MODULE.search(s.src)
        if re.search(r'(?m)^\s*dcsCommon\s*=\s*\{', s.src):
            s.framework = 'DML dcsCommon'
        elif d or (root and 'dcsCommon.' in s.src and re.search(r'(?m)^\s*%s\.version\s*=' % root, s.src)):
            s.framework = 'DML ' + (d[1] if d else root)
        elif not s.inline and root and (count >= 8 and MARKS.search(s.src[:6000]) or count >= 40):
            s.framework, s.generic = root, True
        elif choice == 'library':
            s.framework, s.generic = root or s.name, True
        else:
            return
    identify_version(s, root)


def identify_version(s, root):
    if s.framework == 'MOOSE':
        m = re.search(r'Commit Hash ID: (\d{4}-\d\d-\d\d)', s.src)
        s.version = m[1] if m else ''
    elif s.framework == 'MIST':
        p = [re.search(r'mist\.%s\s*=\s*"?(\w+)' % k, s.src) for k in ('majorVersion', 'minorVersion', 'build')]
        s.version = '.'.join(m[1] for m in p if m)
    elif root:
        m = re.search(r'(?im)^\s*%s\.version\s*=\s*["\']([^"\'\n]{1,20})["\']' % root, s.src)
        s.version = m[1] if m else ''


_libs = {}


def read_library(path):
    """A script from the user's collection, always treated as a library."""
    st = os.stat(path)
    k = (path, st.st_mtime_ns, st.st_size)
    if k not in _libs:
        with open(path, 'rb') as fh:
            b = fh.read(MAX_FILE)
        try:
            src = b.decode('utf8')
        except UnicodeDecodeError:
            src = b.decode('cp1252', 'replace')
        name = os.path.basename(path)
        _libs[k] = (name, src)
    x = Script(*_libs[k])
    identify(x)
    if not x.framework:
        identify(x, 'library')
        if x.framework == x.name:
            x.framework = os.path.splitext(x.name)[0]
    return x


def required(src):
    """Library tables a DML module asks for in its requiredLibs list."""
    m = DML_MODULE.search(src)
    if not m:
        return None, []
    body = re.sub(r'--\[\[.*?\]\]', '', m[2], flags=re.S)
    return m[1], re.findall(r'["\'](\w+)["\']', re.sub(r'--[^\n]*', '', body))


class Doctor:
    def __init__(self, path, progress=None, choices=None, library=None):
        self.path, self.out = path, []
        _guards.clear()
        _ns.clear()
        self.choices = choices or {}
        self.library, self.ref = library or [], {}      # [(path, 'missing' or 'always')]
        self.dyn_ids = None
        self.progress = progress or (lambda t: None)
        self.mis, self.scripts = None, []
        self.stats = {}

    def add(self, level, area, title, detail='', fix='', where='', snippet=''):
        f = Finding(level, area, title, detail, fix, where, snippet)
        if not any(g.title == f.title and g.where == f.where for g in self.out):
            self.out.append(f)

    def run(self):
        if self.path.lower().endswith('.lua'):
            b = open(self.path, 'rb').read()
            try:
                src = b.decode('utf8')
            except UnicodeDecodeError:
                src = b.decode('cp1252', 'replace')
            self.scripts = [Script(os.path.basename(self.path), src, 0, where=os.path.basename(self.path))]
        else:
            self.progress('Opening the mission')
            self.mis = Mission(self.path)
            self.progress('Checking triggers')
            self.collect_scripts()
            self.check_triggers()
            self.check_files()
            self.check_mission()
            self.check_radios()
        self.check_scripts()
        self.check_flags()
        rank = {ERROR: 0, WARNING: 1, INFO: 2}
        area = {'Scripts': 0, 'Triggers': 1, 'Mission': 2, 'Radios': 3}
        self.out.sort(key=lambda f: (rank[f.level], area.get(f.area, 9)))
        return self.out

    # ------------------------------------------------------------ gathering

    def trig_name(self, i, t):
        return 'Trigger %d "%s"' % (i, self.mis.tr(t.get('comment', '')) or 'no name')

    def phase(self, t):
        rules = [r for r in vals(t.get('rules')) if isinstance(r, dict)]
        gate = [r for r in rules if pred(r) not in ('c_time_after', 'or')]
        secs = [num(r.get('seconds')) for r in rules if pred(r) == 'c_time_after']
        if pred(t) == 'triggerStart':
            return 0, bool(rules)
        if gate and not all(pred(r) == 'c_flag_is_false' for r in gate):
            return None, True
        return max(secs) if secs else 0.5, bool(gate)

    def collect_scripts(self):
        M, m, S = self.mis, self.mis.m, self.scripts
        self.trig = [(i, t) for i, t in enumerate(vals(m.get('trigrules')), 1) if isinstance(t, dict)]

        def add_file(key, where, phase, order, gate=False):
            f, hit = M.resource(key)
            if hit:
                S.append(Script(str(f), M.text(hit), phase, order, where, gate=gate))

        if str(m.get('initScript') or '').strip():
            S.append(Script('Initialization script', str(M.tr(m['initScript'])), -1, (0, 0), 'Mission options', inline=True))
        if m.get('initScriptFile'):
            add_file(m['initScriptFile'], 'Mission options', -1, (0, 1))
        for i, t in self.trig:
            ph, gate = self.phase(t)
            for j, a in enumerate(vals(t.get('actions')), 1):
                if not isinstance(a, dict):
                    continue
                w = self.trig_name(i, t)
                if pred(a) == 'a_do_script':
                    txt = M.tr(a.get('text') or '')
                    if isinstance(txt, str) and txt.strip() and not re.fullmatch(r'DictKey_\w+', txt):
                        S.append(Script('DO SCRIPT in trigger %d' % i, txt, ph, (i, j), w, gate=gate, inline=True))
                elif pred(a) == 'a_do_script_file' and a.get('file'):
                    add_file(a['file'], w, ph, (i, j), gate)
            for r in vals(t.get('rules')):
                if isinstance(r, dict) and pred(r) == 'c_predicate':
                    txt = M.tr(r.get('text') or '')
                    if isinstance(txt, str) and txt.strip():
                        S.append(Script('LUA PREDICATE in trigger %d' % i, txt, None, (i, 0), self.trig_name(i, t), inline=True))
        self.waypoint_refs = []
        self.beacons = []
        for g in M.group_list:
            for wi, w in enumerate(vals((g.get('route') or {}).get('points'))):
                self.walk_task((w or {}).get('task'), g, wi)
            for t in vals(g.get('tasks')):
                self.walk_task(t, g, None)

    def walk_task(self, t, g, wi):
        M = self.mis
        if not isinstance(t, dict):
            return
        idn, p = t.get('id'), t.get('params')
        where = 'Group "%s"%s' % (g['_name'], '' if wi is None else ', waypoint %d' % wi)
        if isinstance(idn, str) and isinstance(p, dict):
            if idn == 'Script' and isinstance(p.get('command'), str) and p['command'].strip():
                self.scripts.append(Script('Script on ' + where[0].lower() + where[1:], str(M.tr(p['command'])), None, (9999, 0), where, inline=True))
            elif idn == 'ScriptFile' and p.get('file'):
                f, hit = M.resource(p['file'])
                if hit:
                    self.scripts.append(Script(str(f), M.text(hit), None, (9999, 0), where))
            elif idn == 'SetFrequency' and num(p.get('frequency')) and '_freq' not in g:
                g['_freq'] = num(p['frequency']) / 1e6
            elif idn in ('ActivateBeacon', 'ActivateICLS'):
                self.beacons.append((idn, p, g, where))
            if idn in ('AttackGroup', 'EngageGroup', 'Follow', 'Escort', 'FollowBigFormation', 'FAC_AttackGroup', 'FAC_EngageGroup',
                       'GroundEscort') and p.get('groupId'):
                self.waypoint_refs.append((idn, 'group', p['groupId'], where, t))
            if idn in ('AttackUnit', 'EngageUnit') and p.get('unitId'):
                self.waypoint_refs.append((idn, 'unit', p['unitId'], where, t))
        for k, v in t.items():
            if isinstance(v, dict) and k != '_group':
                self.walk_task(v, g, wi)
        c = t.get('condition') if isinstance(t.get('condition'), dict) else {}
        for cond in (c, t.get('stopCondition') if isinstance(t.get('stopCondition'), dict) else {}):
            if isinstance(cond.get('condition'), str) and cond['condition'].strip():
                self.scripts.append(Script('Condition on ' + where[0].lower() + where[1:], str(M.tr(cond['condition'])), None, (9999, 0), where, inline=True))

    # ------------------------------------------------------------- triggers

    def check_triggers(self):
        M = self.mis
        self.flag_sets, self.flag_reads = collections.defaultdict(list), collections.defaultdict(list)
        for i, t in self.trig:
            w = self.trig_name(i, t)
            acts = [a for a in vals(t.get('actions')) if isinstance(a, dict)]
            if not acts:
                self.add(WARNING, 'Triggers', '%s does nothing' % w, 'It has no actions.', 'Add an action or delete the trigger.', w)
            for part, items in (('condition', vals(t.get('rules'))), ('action', acts)):
                for r in items:
                    if isinstance(r, dict):
                        self.check_part(r, part, w)
        for g in vals((M.m.get('goals'))):
            for r in vals((g or {}).get('rules')) if isinstance(g, dict) else []:
                if isinstance(r, dict):
                    self.check_part(r, 'condition', 'Mission goal "%s"' % M.tr(g.get('comment', '')))
        for idn, kind, ident, where, t in self.waypoint_refs:
            if ident not in (M.groups if kind == 'group' else M.units):
                self.add(ERROR, 'Mission', '%s: the "%s" task points at a deleted %s' % (where, idn, kind),
                         'The target no longer exists, so the AI ignores this task.', 'Open the task and choose a target again.', where)

    def check_part(self, r, part, w):
        M, p = self.mis, pred(r)
        nice = p[2:].replace('_', ' ').upper() if p[:2] in ('a_', 'c_') else p.upper()
        need = set()
        if p in ('a_activate_group', 'a_deactivate_group', 'a_group_on', 'a_group_off', 'a_group_stop', 'a_group_resume', 'a_mark_to_group',
                 'a_out_text_delay_g', 'a_out_sound_g', 'a_out_picture_g', 'a_add_radio_item_for_group', 'a_remove_radio_item_for_group',
                 'c_group_dead', 'c_group_alive', 'c_group_life_less', 'c_part_of_group_in_zone', 'c_part_of_group_out_zone',
                 'c_all_of_group_in_zone', 'c_all_of_group_out_zone'):
            need.add('group')
        if (p.startswith('c_unit_') and p != 'c_unit_in_zone_unit') or p in ('a_out_text_delay_u', 'a_out_picture_u', 'a_out_sound_u'):
            need.add('unit')
        if p == 'c_unit_in_zone_unit':
            need |= {'unit', 'zone', 'zoneunit'}
        if '_in_zone' in p or '_out_zone' in p or p in ('a_explosion', 'a_signal_flare', 'a_illumination_bomb', 'a_effect_smoke',
                                                       'a_mark_to_all', 'a_mark_to_coalition', 'a_mark_to_group', 'a_shelling_zone'):
            need.add('zone')
        for k in sorted(need):
            v = r.get(k)
            table = {'group': M.groups, 'zone': M.zones}.get(k, M.units)
            what = {'group': 'group', 'zone': 'zone'}.get(k, 'unit')
            if v in (None, '', -1, 0):
                self.add(ERROR, 'Triggers', '%s: "%s" has no %s chosen' % (w, nice, what), 'This %s can not work without one.' % part,
                         'Open the trigger and choose the %s.' % what, w)
            elif v not in table and num(v) is not None and num(v) not in table:
                self.add(ERROR, 'Triggers', '%s: "%s" uses a %s that was deleted' % (w, nice, what),
                         'The trigger still points at %s number %s, which is not in the mission.' % (what, v),
                         'Open the trigger and choose the %s again.' % what, w)
        if p in ('a_do_script_file', 'a_out_sound', 'a_out_sound_s', 'a_out_sound_c', 'a_out_sound_g', 'a_out_sound_u') or p.startswith('a_out_picture'):
            f = r.get('file')
            if not f:
                self.add(ERROR if p == 'a_do_script_file' else WARNING, 'Triggers', '%s: "%s" has no file chosen' % (w, nice), '',
                         'Open the trigger and choose the file.', w)
            else:
                name, hit = M.resource(f)
                if not hit:
                    lost = f not in M.res and str(f).startswith('ResKey')
                    self.add(ERROR, 'Scripts' if p == 'a_do_script_file' else 'Triggers',
                             '%s: %s is missing from the mission' % (w, 'its file' if lost else '"%s"' % name),
                             'The trigger loads a file that is not inside the .miz.', 'Choose the file again in the trigger, then save.', w)
        if p == 'a_do_script':
            txt = M.tr(r.get('text') or '')
            if re.fullmatch(r'DictKey_\w+', str(txt)):
                self.add(ERROR, 'Scripts', '%s: the text of its DO SCRIPT is missing' % w, 'The mission file only holds an empty reference to it.', 'Paste the script into the trigger again.', w)
            elif not str(txt).strip():
                self.add(WARNING, 'Triggers', '%s: DO SCRIPT is empty' % w, '', 'Add the script or delete the action.', w)
        fl = r.get('flag')
        if fl not in (None, ''):
            fl = str(fl)
            if p in ('a_set_flag', 'a_inc_flag', 'a_dec_flag', 'a_set_flag_random', 'a_set_flag_value') or p.startswith('a_add_radio_item'):
                self.flag_sets[fl].append(w)
            elif p.startswith('c_') and 'flag' in p:
                never_ok = p in ('c_flag_is_false', 'c_flag_less') or (p == 'c_flag_equals' and num(r.get('value')) == 0)
                self.flag_reads[fl].append((w, nice, never_ok))
            f2 = r.get('flag2')
            if p.startswith('c_') and f2 not in (None, '') and 'flags' in p:
                self.flag_reads[str(f2)].append((w, nice, True))

    def check_flags(self):
        if not self.mis:
            return
        self.has_dml = any((s.framework or '').startswith('DML') for s in self.scripts)
        # scripts are only a good witness if every flag name in them could be read
        for fl, uses in self.flag_reads.items():
            if fl in self.flag_sets or fl in self.script_flags_set or self.has_dml and fl in self.mis.zone_words:
                continue
            for w, nice, ok in uses:
                if ok:
                    continue
                seen = any(re.search(r'(?<![\w])%s(?![\w])' % re.escape(fl), s.src) for s in self.scripts if not s.framework) \
                    if not fl.isdigit() or len(fl) > 2 else False
                if self.dynamic_flags or seen:
                    self.add(WARNING, 'Triggers', '%s waits for flag %s, and I can not see what sets it' % (w, fl),
                             'No trigger sets it. A script here builds flag names while it runs, so it may be set there.' if self.dynamic_flags
                             else 'No trigger sets it, but the flag is mentioned in a script.', 'Check that the script really sets flag %s.' % fl, w)
                else:
                    self.add(WARNING, 'Triggers', '%s waits for flag %s, but nothing sets it' % (w, fl),
                             '"%s" can never become true, so this trigger will not fire. If you did that on purpose to switch it off, ignore this.' % nice,
                             self.flag_hint(fl), w)
        for fl, ws in self.flag_sets.items():
            if self.has_dml and any(fl in w for w in self.mis.zone_words):
                continue
            if fl not in self.flag_reads and fl not in self.script_flags_read and not any(fl in s.src for s in self.scripts if not s.framework):
                self.add(INFO, 'Triggers', 'Flag %s is set, but nothing uses it' % fl, 'Set by ' + ', '.join(sorted(set(ws))[:4]) + '.', '', ws[0])

    def flag_hint(self, fl):
        c = close(fl, [k for k in list(self.flag_sets) + list(self.script_flags_set) if k != fl], .75) if len(fl) > 2 else None
        return 'Did you mean flag %s?' % c if c else 'Set flag %s somewhere, or remove the condition.' % fl

    # ------------------------------------------------- files, mission, radios

    def check_files(self):
        M, used = self.mis, set()
        for n, e in M.damaged:
            self.add(ERROR, 'Mission', '"%s" inside the mission is damaged' % n, sentence(e), 'Open the mission in the editor and save it again. If it does not open, go back to a backup.')

        def walk(t, depth=0):
            for v in t.values():
                if isinstance(v, dict) and depth < 60:
                    walk(v, depth + 1) if '_group' not in t or v is not t.get('_group') else None
                elif isinstance(v, str) and v in M.res:
                    used.add(v)
        walk(M.m)
        for k in used:
            f, hit = M.resource(k)
            if not hit:
                if not any('"%s"' % f in x.title for x in self.out):
                    self.add(ERROR, 'Mission', '"%s" is missing from the mission' % f, 'Something in the mission uses it, but the file is not inside the .miz.',
                             'Add the file again where it is used, then save.')
        loaded = {s.name.lower() for s in self.scripts}
        alltext = '\n'.join(s.src for s in self.scripts if not s.framework)
        for n in M.files:
            b = n.split('/')[-1]
            if n.lower().startswith('l10n/default/') and n.lower().endswith('.lua') and b.lower() not in loaded and b not in alltext:
                self.add(INFO, 'Scripts', '"%s" is in the mission but nothing loads it' % b, 'It is probably left over from an older version.',
                         'If you expected it to run, add a DO SCRIPT FILE action.', b)

    def check_mission(self):
        M, m = self.mis, self.mis.m
        mods = [str(k) for k in (m.get('requiredModules') or {})]
        if mods:
            self.add(INFO, 'Mission', 'Needs mods: ' + ', '.join(sorted(mods)), 'Players without them may not be able to join, or will see missing units.')
        for label, items, idk in (('group', [g for g in M.group_list if g['_cat'] != 'static'], 'groupId'),
                                  ('unit', [u for u in M.unit_list if u['_group']['_cat'] != 'static'], 'unitId')):
            for n, c in collections.Counter(x['_name'] for x in items).items():
                if c > 1 and n:
                    self.add(WARNING, 'Mission', '%d %ss are all called "%s"' % (c, label, n), 'Scripts can only find one of them.', 'Give each one its own name.')
            for n, c in collections.Counter(x.get(idk) for x in items).items():
                if c > 1 and n is not None:
                    who = ', '.join('"%s"' % x['_name'] for x in items if x.get(idk) == n)
                    self.add(ERROR, 'Mission', '%d %ss share the same internal ID (%s)' % (c, label, n), 'They are: %s. Triggers can pick the wrong one.' % who,
                             'Delete one, then copy and paste it again in the editor.')
        players = [u for u in M.unit_list if u.get('skill') in ('Client', 'Player')]
        dyn = any(isinstance(a, dict) and a.get('dynamicSpawn') for k in ('airports', 'warehouses') for a in (M.wh.get(k) or {}).values())
        if not players and not dyn:
            self.add(WARNING, 'Mission', 'There are no player or client slots', 'Nobody can fly in this mission.', 'Set a unit\'s skill to Player or Client.')
        if sum(u.get('skill') == 'Player' for u in players) > 1:
            self.add(WARNING, 'Mission', 'More than one unit is set to "Player"', 'Only one Player is allowed.', 'Use Client for the others.')
        ports, spots = M.wh.get('airports') or {}, collections.defaultdict(list)
        locked = collections.defaultdict(list)
        for g in M.group_list:
            pts = vals((g.get('route') or {}).get('points'))
            p0 = pts[0] if pts and isinstance(pts[0], dict) else {}
            if g['_cat'] in ('plane', 'helicopter'):
                aid = p0.get('airdromeId')
                a = ports.get(aid) if aid is not None else None
                if isinstance(a, dict) and str(p0.get('type', '')).startswith('TakeOff') and a.get('coalition'):
                    side = str(a['coalition']).upper()
                    if side in ('RED', 'BLUE', 'NEUTRAL') and not g['_side'].upper().startswith(side[:4]) and not self.is_template(g) \
                            and (g.get('lateActivation') or any(u.get('skill') in ('Client', 'Player') for u in vals(g.get('units')))):
                        locked[(aid, g['_side'], side.lower())].append(g)
                    # late-activated groups and dynamic slot templates wait on purpose, so they are fine here
                    if side in ('RED', 'BLUE', 'NEUTRAL') and not g['_side'].upper().startswith(side[:4]) and not g.get('lateActivation') and not self.is_template(g):
                        if not any(u.get('skill') in ('Client', 'Player') for u in vals(g.get('units'))):
                            self.add(WARNING, 'Mission', '"%s" is %s but starts at a %s airfield' % (g['_name'], g['_side'], side.lower()),
                                     'It is not late activated, so it tries to spawn at mission start, while the airfield is still %s.' % side.lower(),
                                     'If it should wait for the airfield to be captured, turn on late activation. Otherwise move the group or change the airfield\'s side.')
                if aid is not None and not g.get('lateActivation') and not self.is_template(g) and str(p0.get('type')).startswith('TakeOffPark'):
                    for u in vals(g.get('units')):
                        if u.get('parking') not in (None, ''):
                            spots[(aid, str(u['parking']))].append((g.get('start_time') or 0, g['_name']))
            if not str(g['_name']).strip():
                self.add(WARNING, 'Mission', 'A group has no name', '', 'Give it a name so triggers and scripts can use it.')
        self.ask_enemy_bases(locked)
        for (aid, sp), gs in spots.items():
            by = collections.Counter(t for t, _ in gs)
            if len({n for _, n in gs}) > 1 and max(by.values()) > 1:
                names = sorted({n for _, n in gs})
                self.add(WARNING, 'Mission', 'Same parking spot: ' + ' and '.join('"%s"' % n for n in names), 'They start at the same time on spot %s of airfield %s.' % (sp, aid),
                         'Move one of them to a free spot.')

    def check_radios(self):
        M = self.mis
        freq, tac = collections.defaultdict(list), collections.defaultdict(list)
        for g in M.group_list:
            us = vals(g.get('units'))
            if any(u.get('skill') in ('Client', 'Player') for u in us):
                continue
            f = None
            if g['_cat'] == 'plane' and g.get('task') in ('Refueling', 'AWACS'):
                f = g.get('_freq') or num(g.get('frequency'))
            elif g['_cat'] == 'ship' and us and re.search(r'CVN|Stennis|VINSON|Forrestal|LHA|KUZNE|hms_invincible|Essex', str(us[0].get('type')), re.I):
                f = num(us[0].get('frequency'))
                f = g.get('_freq') or (f / 1e6 if f and f > 1e5 else f)
            if f:
                freq[(round(f, 3), g['_side'])].append(g['_name'])
        for (f, side), names in freq.items():
            if len(set(names)) > 1:
                self.add(WARNING, 'Radios', '%.3f MHz is shared by %s' % (f, ' and '.join('"%s"' % n for n in sorted(set(names)))),
                         'These %s tankers, AWACS or carriers will talk over each other.' % side, 'Give each one its own frequency.')
        for idn, p, g, where in self.beacons:
            ch = p.get('channel')
            if ch is None:
                continue
            k = ('ICLS', ch, '') if idn == 'ActivateICLS' else ('TACAN', ch, p.get('modeChannel') or '')
            tac[k].append('"%s"' % g['_name'])
        self.me_tacan = tac

    # ------------------------------------------------------------- scripts

    def check_scripts(self):
        self.script_flags_set, self.script_flags_read, self.dynamic_flags = set(), set(), False
        S = self.scripts
        S.sort(key=key)
        self.load_outside()
        for s in S:
            identify(s, self.choices.get(s.name.lower()))
        self.apis, mains = {}, []
        self.use_library()
        for s in S:
            if s.framework:
                self.progress('Reading %s' % s.framework)
                self.apis.setdefault(s.framework, FrameworkApi.of(self.text_of(s)))
        # everything any loaded script defines exists, also when it is added to DCS's own tables
        self.defs = set()
        for s in S:
            self.defs |= definitions(self.text_of(s))
        self.progress('Checking script syntax')
        checked = {}
        for s in S:
            k = hash(s.src)
            if k not in checked:
                checked[k] = L.syntax_error(s.src if not s.name.startswith(('LUA PREDICATE', 'Condition on')) else s.src)
            err = checked[k]
            if err is False:
                self.add(INFO, 'Scripts', 'Syntax checking is off', 'The "lupa" package is not installed.', 'Run: pip install lupa')
            elif err:
                s.broken = True
                line, msg = err
                self.add(ERROR, 'Scripts', '%s: syntax error on line %d' % (s.name, line), sentence(explain(msg)) + ' None of this script will run.',
                         'Fix the line, or look just above it: the real mistake is often a few lines earlier.', at(s, line), excerpt(s.src, line))
        defined = set()
        for s in S:
            if s.framework:
                defined |= self.apis[s.framework].globals
                if len(self.text_of(s)) < 600000:
                    defined |= globals_of(L.tokenize(self.text_of(s)))
            s.toks = None
        user = []
        for s in S:
            if s.framework:
                continue
            s.toks = L.tokenize(s.src)
            user.append(s)
            defined |= globals_of(s.toks)
        self.defined = defined
        self.own_text = '\n'.join(s.src for s in user)
        self.own_globals = set().union(*[globals_of(s.toks) for s in user]) if user else set()
        self.own_methods = {p.split('.')[-1] for s in user for p in definitions(s.src)}
        self.own_methods |= {m for s in user for m in re.findall(r'(?m)^\s*\[?["\']?(\w+)["\']?\]?\s*=\s*function\b', s.src)}
        self.check_frameworks(user)
        self.made = created_names(user)
        shared = constants([t for s in user for t in s.toks], only_global=True)
        seen = set()
        for s in user:
            if s.broken or hash(s.src) in seen:
                continue
            seen.add(hash(s.src))
            self.progress('Checking ' + s.name)
            UserScript(self, s, shared).check()
        if self.mis:
            for (kind, ch, mode), who in self.me_tacan.items():
                if len(set(who)) > 1:
                    self.add(WARNING, 'Radios', '%s %s%s is used by %s' % (kind, ch, mode, ' and '.join(sorted(set(who)))),
                             'Two beacons on one channel give players wrong or jumping readings.', 'Give each beacon its own channel.')
            self.check_unused(user)
        self.stats = {'scripts': len({s.name for s in user}), 'frameworks': [(s.framework, self.ref[s.framework].version if s.framework in self.ref else s.version, s.name, s.mine or s.framework in self.ref) for s in S if s.framework],
                      'files': list({s.name: (s.name, s.framework, s.generic, s.outside) for s in S if not s.inline and not s.mine}.values())}

    def check_frameworks(self, user):
        S = self.scripts
        have = {}
        for s in S:
            if not s.framework:
                continue
            if s.framework in have and hash(have[s.framework].src) != hash(s.src):
                self.add(ERROR, 'Scripts', '%s is loaded twice, in different versions' % s.framework,
                         '"%s" %s and "%s" %s. The second one overwrites the first while it is already running.' % (
                             have[s.framework].name, have[s.framework].version, s.name, s.version), 'Keep only the newer one.', s.where)
            elif s.framework in have:
                self.add(WARNING, 'Scripts', '%s is loaded twice' % s.framework, 'In %s and %s.' % (have[s.framework].where, s.where), 'Remove one of them.', s.where)
            else:
                have[s.framework] = s
        self.have, self.explained = have, set()
        self.has_dml = any(k.startswith('DML') for k in have)
        loads_outside = self.outside_missing
        moose = set(API['moose_classes'])
        roots = {}
        for path, _ in self.library:
            try:
                x = read_library(path)
            except OSError:
                continue
            if x.framework not in ('MOOSE', 'MIST') and namespace_of(x):
                roots[namespace_of(x)] = x.framework
        for s in user + [x for x in S if x.framework in ('Skynet IADS', 'CTLD', 'CSAR', 'Simple Group Saving')]:
            toks = s.toks
            needs = []
            if toks is None:
                m = re.search(r'\bSET_GROUP\b', s.src) if s.framework == 'Simple Group Saving' else None
                if m:
                    needs.append(('MOOSE', s.src.count('\n', 0, m.start()) + 1, 'SET_GROUP', True))
                if s.framework != 'Simple Group Saving' and 'mist.' in s.src and 'mist' not in self.apis[s.framework].globals:
                    needs.append(('MIST', 1, 'mist', True))
            else:
                depth = L.function_depths(toks)
                own = globals_of(toks)
                for i, t in enumerate(toks[:-1]):
                    if t.kind != 'name' or toks[i + 1].kind != 'op' or toks[i + 1].val not in '.:' or (i and toks[i - 1].val in ('.', ':', 'function')):
                        continue
                    fw = {'mist': 'MIST', 'ctld': 'CTLD', 'csar': 'CSAR', 'STTS': 'STTS', 'SkynetIADS': 'Skynet IADS', 'HOUND': 'Hound ELINT'}.get(t.val)
                    if not fw:
                        fw = roots.get(t.val)
                    if not fw and t.val in moose:
                        fw = 'MOOSE'
                    if fw and t.val not in own and not (t.val in self.defined and fw not in have):
                        needs.append((fw, t.line, t.val, depth[i] == 0 and not guarded(toks, i)))
            done = set()
            for fw, line, word, now in needs:
                if not have.get(fw) and roots.get(word) == fw:
                    self.explained.add(word)
                if fw in done:
                    continue
                h = have.get(fw)
                lab = '%s %s' % ('"%s"' % s.name if not s.framework else s.framework, 'needs ' + fw)
                if not h:
                    if s.framework and fw == 'MIST' and s.framework == 'CTLD' and not now:
                        continue
                    if guard_word(s.src, word) and s.framework != 'Simple Group Saving':
                        continue
                    done.add(fw)
                    if not self.mis:
                        self.add(INFO, 'Scripts', '%s uses %s' % (s.name, fw), 'Remember to load it first in the mission.', '', at(s, line))
                    elif loads_outside:
                        self.add(WARNING, 'Scripts', lab + ', which is not inside the mission', 'It looks like scripts are loaded from a folder on your PC, so it may come from there.',
                                 'For other people to play it, load %s with DO SCRIPT FILE.' % fw, at(s, line), excerpt(s.src, line))
                    else:
                        self.add(ERROR, 'Scripts', lab + ', but the mission does not load it', 'It uses "%s", which only exists when %s is loaded.' % (word, fw),
                                 'Add %s with DO SCRIPT FILE, in a trigger before this script.' % fw, at(s, line), excerpt(s.src, line))
                elif now and s.phase is not None and h.phase is not None and (s.phase, s.order) < (h.phase, h.order):
                    done.add(fw)
                    self.add(ERROR, 'Scripts', '%s, but runs before it is loaded' % lab,
                             'This script runs in %s; %s is loaded later, in %s.' % (s.where, fw, h.where), 'Move %s above this script.' % fw, at(s, line), excerpt(s.src, line))
                elif now and s.phase is not None and h.phase == s.phase == 0 and h.gate and not s.gate:
                    pass

        self.check_dml()
        for s in self.scripts:
            if s.framework and s.framework not in ('MOOSE', 'MIST') and not s.framework.startswith('DML'):
                need = [w for w in ('io', 'lfs') if re.search(r'(?m)^(?:(?!--).)*?(?<![\w.:])%s\.\w+\s*\(' % w, s.src) and not guard_word(s.src, w)]
                if need:
                    self.add(INFO, 'Scripts', '%s needs %s, which DCS blocks by default' % (s.framework, ' and '.join('"%s"' % w for w in need)),
                             'It reads or writes files, for example to save progress.', 'Whoever runs the mission must unlock them in MissionScripting.lua.', s.name)

    # -- the user's own library collection

    def text_of(self, s):
        return self.ref[s.framework].src if s.framework in self.ref else s.src

    def copy_name(self, fw):
        """How messages refer to the copy that was used."""
        r = self.ref.get(fw) or (self.have.get(fw) if self.have.get(fw) and self.have[fw].mine else None)
        v = (r or self.have.get(fw) or Script('', '')).version
        return '%s %s%s' % ('your' if r else 'the', fw, (' ' + v if v else '') + ('' if r else ' inside this mission'))

    def use_library(self):
        """Recognise added libraries in the mission, and fill in for the ones it does not carry."""
        libs = []
        for path, use in self.library:
            try:
                x = read_library(path)
            except OSError:
                continue
            libs.append((x, use))
        for s in self.scripts:
            if s.framework or s.inline or self.choices.get(s.name.lower()) == 'mine':
                continue
            root = namespace(s.src)[0]
            for x, _ in libs:
                if s.src == x.src or s.name.lower() == x.name.lower() or root and root == namespace_of(x):
                    s.framework, s.generic = x.framework, True
                    identify_version(s, root)
                    break
        there = {s.framework for s in self.scripts}
        words = set()
        for s in self.scripts:
            if not s.framework:
                words |= set(re.findall(r'(?<![\w.:])([A-Za-z_]\w*)\s*[.:(]', s.src))
        for x, use in libs:
            if x.framework in there:
                if use == 'always':
                    self.ref[x.framework] = x
            elif (not self.mis or self.outside_missing) and (FrameworkApi.of(x.src).globals - LUA_GLOBALS - set(API['dcs'])) & words:
                x.mine, x.where, x.phase = True, 'your libraries', None
                self.scripts.append(x)
                there.add(x.framework)

    def check_dml(self):
        if not self.mis:
            return
        when = {}
        for s in self.scripts:
            for g in (self.apis[s.framework].globals if s.framework else globals_of(s.toks or [])):
                if g not in when or key(s) < key(when[g]):
                    when[g] = s
        for s in self.scripts:
            mod, need = required(s.src)
            for lib in need:
                line = s.src[:s.src.find('requiredLibs')].count('\n') + 1
                if lib not in when and lib not in self.defined:
                    self.add(ERROR, 'Scripts', 'DML module "%s" needs "%s", but the mission does not load it' % (mod, lib),
                             'The module checks for it when it starts, finds nothing and switches itself off.',
                             'Add %s.lua with DO SCRIPT FILE, before %s.' % (lib, s.name), at(s, line))
                elif lib in when and None not in (s.phase, when[lib].phase) and key(when[lib]) > key(s):
                    self.add(ERROR, 'Scripts', 'DML module "%s" runs before "%s", which it needs' % (mod, lib),
                             '%s is loaded in %s, and %s only later, in %s.' % (s.name, s.where, lib, when[lib].where),
                             'Move %s above %s.' % (when[lib].name, s.name), at(s, line))

    def load_outside(self):
        """Scripts loaded from a folder with dofile/loadfile: read them too when they exist on this PC."""
        home = os.path.join(os.path.expanduser('~'), 'Saved Games')
        saved = [os.path.join(home, d) for d in ('DCS', 'DCS.openbeta')]
        consts = {}
        self.outside_missing, seen, queue = False, set(), list(self.scripts)
        while queue and len(seen) < 200:
            s = queue.pop(0)
            if not re.search(r'\b(dofile|loadfile)\b', s.src) or FRAMEWORKS[0][1].search(s.src) or FRAMEWORKS[1][1].search(s.src):
                continue
            probe = Script(s.name, s.src, inline=s.inline)
            identify(probe, self.choices.get(s.name.lower()))
            if probe.framework:
                continue
            toks = L.tokenize(s.src)
            consts.update(constants(toks, only_global=False))
            for i, t in enumerate(toks[:-1]):
                if t.kind != 'name' or t.val not in ('dofile', 'loadfile') or (i and toks[i - 1].val in ('.', ':', 'function')) \
                        or not (toks[i + 1].val == '(' or toks[i + 1].kind == 'str'):
                    continue
                args, _ = L.split_args(toks, i + 1)
                from_saved, p = join_path(args[0] if args else [], consts)
                if not p or not p.lower().endswith('.lua'):
                    self.outside_missing = True
                    continue
                p = p.replace('\\', '/')
                # drive-letter paths only, so opening a mission never contacts a network share
                paths = [os.path.join(d, p.lstrip('/')) for d in saved] if from_saved else [p] if re.match(r'[A-Za-z]:/', p) else []
                hit = next((x for x in paths if os.path.isfile(x) and os.path.getsize(x) < MAX_FILE), None)
                if not hit:
                    self.outside_missing = True
                elif hit not in seen:
                    seen.add(hit)
                    with open(hit, 'rb') as fh:
                        n = Script(os.path.basename(hit), fh.read().decode('utf8', 'replace'), s.phase, s.order + (len(seen),), s.where, gate=s.gate, outside=True)
                    self.scripts.append(n)
                    queue.append(n)
        self.scripts.sort(key=key)

    def ask_enemy_bases(self, locked):
        """Nobody can tell a planned group from a misplaced one, so list them with the clues and let the user say."""
        if not locked:
            return
        fields = API['airfields'].get(str(self.mis.m.get('theatre')), {})
        fired = {a.get('group') for _, t in self.trig for a in vals(t.get('actions')) if isinstance(a, dict) and pred(a) == 'a_activate_group'}
        text = '\n'.join(s.src for s in self.scripts)
        rows, items = [], []
        for (aid, mine, theirs), gs in locked.items():
            field_ = fields.get(str(aid), 'Airfield %s' % aid)
            for g in gs:
                items.append('base|%s|%s|%s' % (g['_name'], aid, mine))
                n = g['_name']
                why = ('a trigger activates it' if g.get('groupId') in fired else 'a script uses it' if '"%s"' % n in text or "'%s'" % n in text
                       else '%d %s groups are here' % (len(gs), mine) if len(gs) > 1 else '')
                rows.append((bool(why), field_, n, '"%s" (%s) at %s, a %s airfield: %s' % (n, mine, field_, theirs, why or 'the only %s group there' % mine)))
        rows.sort()
        look, planned = [r[3] for r in rows if not r[0]], [r[3] for r in rows if r[0]]
        parts = []
        if look:
            parts.append('Worth a look:\n' + '\n'.join(look))
        if planned:
            parts.append('Looks planned:\n' + '\n'.join(planned[:25]) + ('\nand %d more' % (len(planned) - 25) if len(planned) > 25 else ''))
        self.add(INFO, 'Mission', '%d group%s at another side\'s airfield: on purpose?' % (len(rows), ' starts' if len(rows) == 1 else 's start'), '\n\n'.join(parts),
                 'If they wait for the airfield to be captured, choose "This is fine". You will only be asked again when a new one appears.')
        self.out[-1].items = items

    def is_template(self, g):
        """Template for dynamic slots: marked on the group, or linked from an airfield, ship or FARP."""
        if self.dyn_ids is None:
            self.dyn_ids, todo = set(), [self.mis.wh]
            while todo:
                for k, v in todo.pop().items():
                    if isinstance(v, dict):
                        todo.append(v)
                    elif k == 'linkDynTempl' and v:
                        self.dyn_ids.add(v)
        return bool(g.get('dynSpawnTemplate')) or g.get('groupId') in self.dyn_ids

    def check_unused(self, user):
        M = self.mis
        if self.scripts:
            return      # any script or library may use a late-activated group as a spawn template
        used = set()
        for i, t in self.trig:
            for a in vals(t.get('actions')) + vals(t.get('rules')):
                if isinstance(a, dict):
                    used.add(a.get('group'))
        dead = []
        for g in M.group_list:
            if not g.get('lateActivation') or g['_cat'] == 'static' or g.get('groupId') in used or self.is_template(g):
                continue
            if any(u.get('skill') in ('Client', 'Player') for u in vals(g.get('units'))):
                continue
            n = g['_name']
            dead.append(n)
        if dead:
            self.add(INFO, 'Mission', '%d late-activated group%s never used' % (len(dead), ' is' if len(dead) == 1 else 's are'),
                     'No trigger mentions them, the mission has no scripts, and they are not dynamic slot templates: %s.' % ', '.join('"%s"' % d for d in dead[:12]) + (' And %d more.' % (len(dead) - 12) if len(dead) > 12 else ''),
                     'If they should appear, activate or spawn them. Otherwise they can go.')


_ns = {}


def namespace_of(s):
    if id(s) not in _ns or _ns[id(s)][0] is not s:
        _ns[id(s)] = (s, namespace(s.src)[0])
    return _ns[id(s)][1]


class UserScript:
    def __init__(self, doc, s, shared):
        self.d, self.s, self.toks = doc, s, s.toks
        self.const = dict(shared)
        self.const.update(constants(self.toks))
        self.locals = locals_of(self.toks)
        self.types = {}

    def add(self, level, title, detail, fix, line):
        self.d.add(level, 'Scripts', title, detail, fix, at(self.s, line), excerpt(self.s.src, line))

    def lits(self, arg):
        """String values an argument can have, or None if it is only known while running."""
        if len(arg) == 1:
            t = arg[0]
            if t.kind == 'str':
                return [t.val]
            if t.kind == 'name' and isinstance(self.const.get(t.val), str):
                return [self.const[t.val]]
            return None
        if arg and arg[0].val == '{' and arg[0].kind == 'op':
            inner = arg[1:-1]
            if all(t.kind == 'str' or t.val in ',;' for t in inner):
                return [t.val for t in inner if t.kind == 'str']
        return None

    def check(self):
        T, n = self.toks, len(self.toks)
        self.moose = self.d.apis.get('MOOSE')
        self.sandbox()
        i = 0
        while i < n:
            t = T[i]
            prev = T[i - 1] if i else None
            if t.kind == 'name' and t.val not in KEYWORDS and not (prev and prev.kind == 'op' and prev.val in ('.', ':')):
                j, path, sep = i, t.val, ''
                while j + 2 < n and T[j + 1].kind == 'op' and T[j + 1].val in ('.', ':') and T[j + 2].kind == 'name':
                    path += T[j + 1].val + T[j + 2].val
                    sep = T[j + 1].val
                    j += 2
                call = j + 1 < n and ((T[j + 1].kind == 'op' and T[j + 1].val in ('(', '{')) or T[j + 1].kind == 'str')
                isdef = prev and prev.val == 'function'
                if not isdef:
                    if call:
                        self.call(path, sep, i, j)
                    self.unknown(path, i, j, call)
            i += 1

    # -- things DCS removes from mission scripts

    def sandbox(self):
        s, T = self.s, self.toks
        done = set()
        for i, t in enumerate(T[:-1]):
            if t.kind != 'name' or (i and T[i - 1].val in ('.', ':', 'local', 'function')) or t.val in self.locals:
                continue
            nx = T[i + 1]
            if t.val in ('io', 'lfs', 'os') and nx.val == '.' or t.val == 'require' and (nx.val == '(' or nx.kind == 'str'):
                if t.val in done:
                    continue
                done.add(t.val)
                g = guard_word(s.src, t.val)
                self.add(INFO if g else WARNING, '%s: uses "%s", which DCS blocks by default' % (s.name, t.val),
                         'It checks first, so the script still runs without it.' if g else 'On a normal DCS install "%s" does not exist here, and the script stops with an error.' % t.val,
                         '' if g else 'Whoever runs the mission must edit MissionScripting.lua. Guard it with: if %s then ... end' % t.val, t.line)
            if t.val in ('dofile', 'loadfile') and nx.val == '(':
                args, _ = L.split_args(T, i + 1)
                txt = ''.join(x.val for x in args[0]) if args else ''
                if re.search(r'[A-Za-z]:[\\/]', txt) or any(isinstance(self.const.get(x.val), str) and re.match(r'[A-Za-z]:[\\/]', self.const[x.val]) for x in (args[0] if args else [])):
                    self.add(WARNING, '%s: loads a script from your own PC' % s.name, 'That folder does not exist on other computers, so the mission breaks for everyone else.',
                             'Before sharing, load the file with DO SCRIPT FILE instead.', t.line)

    # -- calls

    def call(self, path, sep, i, j):
        T, d, line = self.toks, self.d, self.toks[i].line
        root = path.split('.')[0].split(':')[0]
        args, end = L.split_args(T, j + 1)
        if end is None:
            return
        last = re.split('[.:]', path)[-1]
        owner = path[:-len(last) - 1] if sep else ''
        # Group:getByName("x") passes the class as the name
        if root not in self.locals:
            if sep == ':' and owner in ('Group', 'Unit', 'StaticObject', 'Airbase') and last == 'getByName':
                self.add(ERROR, '%s: "%s" needs a dot, not a colon' % (self.s.name, path), 'With a colon DCS gets the wrong argument and finds nothing.',
                         'Write %s.getByName(...)' % owner, line)
                path = owner + '.' + last
            known = API['dcs'].get(owner)
            added = path.replace(':', '.') in d.defs
            if sep == '.' and known and owner in ('trigger.action', 'trigger.misc', 'coalition', 'timer', 'land', 'world', 'coord', 'atmosphere',
                                                  'missionCommands', 'env', 'Group', 'Unit', 'StaticObject', 'Airbase') and last not in known and not added:
                c = close(last, known, .7)
                objm = API['objects'].get(owner, []) + API['objects'].get('Object', []) + API['objects'].get('CoalitionObject', [])
                if c and last not in objm:
                    self.add(ERROR, '%s: DCS has no function "%s"' % (self.s.name, path), 'The script stops with an error when it gets here.', 'Did you mean %s.%s?' % (owner, c), line)
            if sep == ':' and owner in ('trigger.action', 'trigger.misc', 'timer', 'env', 'missionCommands') and last in (known or []):
                self.add(ERROR, '%s: "%s" needs a dot, not a colon' % (self.s.name, path), 'With a colon every argument is shifted by one.', 'Write %s.%s(...)' % (owner, last), line)
        for fw, pre in (('MIST', 'mist'), ('CTLD', 'ctld'), ('CSAR', 'csar'), ('STTS', 'STTS')):
            api = d.apis.get(fw)
            if api and root == pre and path.count('.') > 1 and '.'.join(path.split('.')[:2]) in api.fields:
                continue        # a function kept inside a table, for example mist.message.add
            if api and root == pre and sep == '.' and path not in api.functions and path not in api.fields and not self.defines(path):
                c = close(path, api.functions, .75)
                self.add(ERROR, '%s: %s has no function "%s"' % (self.s.name, fw, path), 'It does not exist in %s.' % d.copy_name(fw),
                         'Did you mean %s?' % c if c else 'Check the name in the %s documentation.' % fw, line)
        if sep == '.' and path.count('.') == 1:
            for lib, api in d.apis.items():
                h = d.have.get(lib)
                if lib in ('MOOSE', 'MIST', 'CTLD', 'CSAR', 'STTS') or not h or namespace_of(h) != root or root in api.open:
                    continue
                c = close(path, [x for x in api.functions if x.startswith(root + '.')], .75)
                if path not in d.defs and path not in api.fields and c and not re.search(r'\b%s\s*=' % re.escape(last), api.src):
                    self.add(ERROR, '%s: %s has no function "%s"' % (self.s.name, lib, path), 'It does not exist in %s.' % d.copy_name(lib), 'Did you mean %s?' % c, line)
        for num_, kind in REFS.get(path, []):
            if root not in self.locals and num_ <= len(args):
                self.names(args[num_ - 1], kind, path, i, line)
        if sep == ':' and last in METHOD_REFS and 'Skynet IADS' in d.have:
            for num_, kind in METHOD_REFS[last]:
                if num_ <= len(args):
                    self.names(args[num_ - 1], kind, last, i, line)
        for table, dest in ((FLAG_READ, d.script_flags_read), (FLAG_SET, d.script_flags_set)):
            if path in table and args:
                v = self.lits(args[0]) or ([args[0][0].val] if len(args[0]) == 1 and args[0][0].kind == 'num' else None)
                if v:
                    dest |= set(v)
                elif table is FLAG_SET:
                    d.dynamic_flags = True
        if path == 'USERFLAG:New' and args:
            v = self.lits(args[0])
            if v:
                d.script_flags_set |= set(v)
                d.script_flags_read |= set(v)
            else:
                d.dynamic_flags = True
        if root in ('ctld', 'csar'):       # these take flag numbers directly
            for a in args[1:]:
                if len(a) == 1 and a[0].kind in ('num', 'str'):
                    d.script_flags_set.add(a[0].val)
        if path.startswith('mist.flagFunc.') and args:
            self.flagfunc(args[0], path, i, line)
        if path in SOUND_FN and len(args) >= SOUND_FN[path] and d.mis:
            for f in self.lits(args[SOUND_FN[path] - 1]) or []:
                b = f.replace('\\', '/').split('/')[-1]
                if b.lower().endswith(('.ogg', '.wav')) and not any(x.lower().endswith('/' + b.lower()) for x in d.mis.files):
                    self.add(ERROR, '%s: sound "%s" is missing from the mission' % (self.s.name, b), 'The script plays it, but the file is not inside the .miz, so it stays silent.',
                             'Add it to the mission, for example with a SOUND TO COUNTRY trigger for an unused country.', line)
        self.moose_call(path, sep, owner, last, i, j, end, args, line)

    def defines(self, path):
        return path in self.d.defs or any(re.search(r'(?m)(function\s+%s\b|\b%s\s*=)' % (re.escape(path), re.escape(path)), s.src) for s in self.d.scripts if not s.framework)

    def flagfunc(self, arg, path, i, line):
        for k in range(len(arg) - 2):
            if arg[k].kind == 'name' and arg[k + 1].val == '=':
                v = arg[k + 2]
                if arg[k].val in ('flag', 'stopflag') and v.kind in ('num', 'str'):
                    (self.d.script_flags_set if arg[k].val == 'flag' else self.d.script_flags_read).add(v.val)
                if arg[k].val in ('zone', 'zones') and (v.kind == 'str' or v.val == '{'):
                    e = L.match_close(arg, k + 2) if v.val == '{' and v.kind == 'op' else k + 2
                    self.names(arg[k + 2:(e or k + 2) + 1], 'zone', path, i, line)

    # -- MOOSE

    def class_has(self, cls, name):
        A, seen = self.moose, set()
        while cls and cls not in seen:
            seen.add(cls)
            if name in A.colon.get(cls, ()) or name in A.dot.get(cls, ()) or (cls + '.' + name) in A.functions:
                return True
            cls = A.parents.get(cls)
        return name in A.colon.get('BASE', ()) or name in A.colon.get('FSM', ())

    def moose_call(self, path, sep, owner, last, i, j, end, args, line):
        A, T, n = self.moose, self.toks, len(self.toks)
        kind = None
        if owner in SET_KINDS:
            kind = SET_KINDS[owner]
        if A and owner in A.colon and owner not in self.locals and re.fullmatch(r'[A-Z][A-Z0-9_]+', owner) and not self.redefined(owner):
            if sep == ':' and not self.class_has(owner, last):
                known = last in A.methods or self.user_method(last)
                c = close(last, A.colon[owner] | A.colon.get(A.parents.get(owner, ''), set()), .7)
                if not known or (c and last.startswith('New')):
                    self.add(ERROR, '%s: MOOSE %s has no function "%s"' % (self.s.name, owner, last),
                             'It does not exist in %s.' % self.d.copy_name('MOOSE'),
                             'Did you mean %s:%s?' % (owner, c) if c else 'It may have been renamed or removed. Check the MOOSE docs.', line)
            elif sep == '.' and last in A.colon[owner] and last not in A.dot.get(owner, ()):
                first = args[0] if args else []
                if not (len(first) >= 1 and first[0].kind == 'name'):
                    self.add(ERROR, '%s: "%s" needs a colon, not a dot' % (self.s.name, path), 'With a dot, MOOSE gets the wrong first argument.', 'Write %s:%s(...)' % (owner, last), line)
        # follow the chain:  SPAWN:New("x"):InitLimit(2, 0):Spawn()
        k = end + 1
        while k + 2 < n and T[k].val == ':' and T[k].kind == 'op' and T[k + 1].kind == 'name' and (T[k + 2].val in ('(', '{') or T[k + 2].kind == 'str'):
            name, ln = T[k + 1].val, T[k + 1].line
            a, e = L.split_args(T, k + 2)
            if e is None:
                break
            if kind and name in ('FilterPrefixes', 'FilterPrefix') and a:
                self.names(a[0], kind, name, i, ln)
            if A and owner in A.colon and owner not in self.locals:
                self.method(name, ln)
            k = e + 1
        # method on a variable
        if A and sep == ':' and owner and '.' not in owner and self.var_from_moose(owner):
            cls = self.types[owner]
            self.method(last, line)
            if cls in SET_KINDS and last in ('FilterPrefixes', 'FilterPrefix') and args:
                self.names(args[0], SET_KINDS[cls], last, i, line)

    def redefined(self, cls):
        return cls in self.d.own_globals

    def user_method(self, name):
        return name in self.d.own_methods

    def method(self, name, line):
        A = self.moose
        if name in A.methods or name.startswith(('__', 'On', 'on')) or self.user_method(name):
            return
        if any(name in v for v in API['objects'].values()) or any(name in f.methods for f in self.d.apis.values()):
            return
        # a script can add its own FSM events
        if any(re.search(r'AddTransition\([^)\n]*["\']%s["\']' % re.escape(name), s.src) for s in self.d.scripts if not s.framework):
            return
        if name in ('format', 'gsub', 'match', 'find', 'sub', 'lower', 'upper', 'len', 'rep', 'byte', 'gmatch', 'reverse', 'write', 'read', 'close', 'lines'):
            return
        c = close(name, A.methods, .78)
        self.add(ERROR, '%s: MOOSE has no function called "%s"' % (self.s.name, name),
                 'Nothing in %s has that name.' % self.d.copy_name('MOOSE'),
                 'Did you mean "%s"?' % c if c else 'It may have been renamed or removed. Check the MOOSE docs.', line)

    def var_from_moose(self, v):
        if v not in self.types:
            T, found, count = self.toks, None, 0
            for i in range(len(T) - 4):
                if T[i].kind == 'name' and T[i].val == v and T[i + 1].val == '=' and T[i + 1].kind == 'op' and not (i and T[i - 1].val in ('.', ':')):
                    count += 1
                    if T[i + 2].val in self.moose.colon and T[i + 3].val == ':' and T[i + 4].val.startswith('New'):
                        found = T[i + 2].val
            self.types[v] = found if count == 1 else None
        return self.types[v]

    # -- names used by scripts against names in the mission

    def names(self, arg, kind, fn, i, line):
        M = self.d.mis
        if not M:
            return
        got = self.lits(arg)
        if got is None:
            self.d.stats_dynamic = getattr(self.d, 'stats_dynamic', 0) + 1
            return
        mode = kind[-1] if kind[-1] in '^~' else ''
        kind = kind.rstrip('^~')
        pools = {k: set(v) for k, v in M.names.items()}
        if fn.startswith('ZONE'):
            pools['zone'] |= set(M.drawings) | {g.split('~')[0] for g in pools['group'] if '~ZONE' in g}
        pool = set().union(*pools.values()) if kind == 'any' else pools[kind]
        for name in got:
            if not name or self.d.created(name):
                continue
            if mode:
                plain = re.sub(r'%(.)', r'\1', name)
                hit = any((x.startswith(plain) if mode == '^' else plain in x) or name in x or x.startswith(name) for x in pool)
                if hit or self.d.created(name, True):
                    continue
                c = next((x for x in pool if plain.lower() in x.lower()), None)
                self.add(WARNING, '%s: no %s name contains "%s"' % (self.s.name, KIND_TEXT[kind], name), '%s will find nothing.' % fn,
                         'Capital letters matter. The closest is "%s".' % c if c else 'Check the prefix, or rename the %ss in the editor.' % KIND_TEXT[kind], line)
                continue
            if name in pool:
                continue
            if kind == 'group' and name in pools['static'] or kind == 'static' and name in pools['unit']:
                pass
            other = next((k for k in ('group', 'unit', 'static', 'zone') if k != kind and name in pools[k]), None)
            soft = guarded(self.toks, i)
            c = close(name, pool)
            if other:
                det = '"%s" is the name of a %s, but %s looks for a %s.' % (name, KIND_TEXT[other], fn, KIND_TEXT[kind])
            else:
                det = '%s looks for it and gets nothing.' % fn
            fix = 'Did you mean "%s"?' % c if c else 'Fix the name in the script, or add the %s in the editor.' % KIND_TEXT[kind]
            self.add(WARNING if soft else ERROR, '%s: there is no %s called "%s"' % (self.s.name, KIND_TEXT[kind], name), det, fix, line)

    # -- names that exist nowhere

    def unknown(self, path, i, j, call):
        T, d = self.toks, self.d
        root = T[i].val
        if root in API['moose_classes'] and 'MOOSE' in d.have and root not in self.locals and root not in d.defined and i + 1 < len(T) \
                and T[i + 1].val in ('.', ':') and T[i + 1].kind == 'op' and not guard_word(self.s.src, root):
            self.add(ERROR, '%s: this MOOSE has no class "%s"' % (self.s.name, root), 'It does not exist in %s, so the script stops here.' % d.copy_name('MOOSE'),
                     'It was probably added in a newer MOOSE, or renamed. Use a version that has it, or change the script.', T[i].line)
            return
        if root in self.locals or root in d.defined or root in LUA_GLOBALS or root in API['moose_classes']:
            return
        nx = T[i + 1] if i + 1 < len(T) else None
        # only report uses that crash: calling or indexing nothing
        if not nx or not (call and j == i or nx.kind == 'op' and nx.val in ('.', ':', '[')):
            return
        if nx.kind == 'op' and nx.val == '[' and i and T[i - 1].val in (',', '{'):
            pass
        if root in d.explained:
            return
        if root in ('mist', 'ctld', 'csar', 'STTS', 'SkynetIADS', 'HOUND') or root.startswith(('a_', 'c_')):
            return
        if guard_word(self.s.src, root) or re.search(r'_G\s*(\.\s*%s\b|\[)' % re.escape(root), d.own_text):
            return
        c = close(root, (self.locals | d.defined | LUA_GLOBALS) - {root}, .8) if len(root) > 3 else None
        outside = d.outside_missing or any(re.search(r'\b(require|loadstring)\s*[("\']', s.src) for s in d.scripts if not s.framework)
        lone = not d.mis
        self.add(WARNING if outside or lone else ERROR, '%s: "%s" is used but never created' % (self.s.name, root),
                 'No script here defines it' + (', but some scripts are loaded from outside.' if outside else '. The script stops with an error when it gets here.'),
                 'Did you mean "%s"?' % c if c else 'Check the spelling, or load the script that defines it.', T[i].line)


# ------------------------------------------------------------------- helpers

def key(s):
    return 1e9 if s.phase is None else s.phase, s.order


def join_path(arg, consts):
    """Work out  lfs.writedir() .. "Scripts/x.lua"  or  FOLDER .. "x.lua". Returns (starts in Saved Games, path or None)."""
    saved, out, i = False, '', 0
    while i < len(arg):
        t = arg[i]
        if t.kind == 'name' and t.val == 'lfs' and [x.val for x in arg[i:i + 5]] == ['lfs', '.', 'writedir', '(', ')'] and not out:
            saved, i = True, i + 5
        elif t.kind == 'str' or t.kind == 'name' and isinstance(consts.get(t.val), str):
            out, i = out + (t.val if t.kind == 'str' else consts[t.val]), i + 1
        else:
            return saved, None
        if i < len(arg):
            if arg[i].val != '..':
                return saved, None
            i += 1
    return saved, out or None


def definitions(src):
    """Dotted names a script defines: function a.b(), a.b = ..., a.b, c.d = ..."""
    out = set(re.findall(r'\bfunction\s+([A-Za-z_]\w*(?:\.\w+)*[.:]\w+)\s*\(', src))
    out |= set(re.findall(r'(?<![\w.:])([A-Za-z_]\w*(?:\.\w+)+)\s*(?:=[^=]|,[^=\n()]{0,150}=[^=])', src))
    for a, b in re.findall(r'(?<![\w.:])([A-Za-z_]\w*(?:\.\w+)*)\s*\[\s*["\'](\w+)["\']\s*\]\s*=[^=]', src):
        out.add(a + '.' + b)
    return {x.replace(':', '.') for x in out}


def pred(r):
    p = r.get('predicate')
    if isinstance(p, dict):
        p = p.get('name', '')
    return str(p or '')


def num(v):
    try:
        f = float(v)
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError):
        return None


def at(s, line):
    return '%s, line %d' % (s.name, line) + (' (%s)' % s.where if s.where and s.where != s.name and not s.inline else '')


def excerpt(src, line, around=4):
    ls = src.split('\n')
    a, b = max(1, line - around), min(len(ls), line + around)
    return '\n'.join('%s %5d  %s' % ('>' if k == line else ' ', k, ls[k - 1].rstrip('\r').replace('\t', '    ')[:160]) for k in range(a, b + 1))


def sentence(t):
    t = t.strip()
    return t[:1].upper() + t[1:] + ('' if t.endswith('.') else '.')


def explain(msg):
    m = re.match(r"'(.+?)' expected \(to close '(.+?)' at line (\d+)\) near '(.+)'", msg)
    if m:
        return 'The "%s" on line %s is never closed. Lua expected "%s" and found %s' % (m[2], m[3], m[1], 'the end of the file' if m[4] == '<eof>' else '"%s"' % m[4])
    m = re.match(r"'(.+?)' expected near '(.+)'", msg)
    if m:
        return 'Lua expected "%s" and found %s' % (m[1], 'the end of the file' if m[2] == '<eof>' else '"%s"' % m[2])
    m = re.match(r"unexpected symbol near '(.+)'", msg)
    if m:
        return 'Lua did not expect %s here' % ('the end of the file' if m[1] == '<eof>' else '"%s"' % m[1])
    m = re.match(r"unfinished string near '(.+)", msg)
    if m:
        return 'A text is missing its closing quote'
    return msg


def globals_of(toks):
    """Every name a script assigns, declares as a function, or sets through a dotted path."""
    out = set()
    for i, t in enumerate(toks):
        if t.kind != 'name' or t.val in KEYWORDS:
            continue
        prev, nx = (toks[i - 1].val if i else ''), (toks[i + 1].val if i + 1 < len(toks) else '')
        if prev in ('.', ':'):
            if i >= 2 and toks[i - 2].val == '_G' and nx == '=':
                out.add(t.val)
            continue
        if prev == 'function' or nx == '=' or nx == ',' or prev == ',':
            if nx == '=' or prev == 'function':
                out.add(t.val)
            else:                      # a, b, c = 1, 2, 3
                j = i
                while j + 2 < len(toks) and toks[j + 1].val == ',' and toks[j + 2].kind == 'name':
                    j += 2
                if j + 1 < len(toks) and toks[j + 1].val == '=':
                    out.add(t.val)
        elif prev == '[' and i >= 2 and toks[i - 2].val == '_G':
            pass
    for i in range(len(toks) - 4):
        if toks[i].val == '_G' and toks[i + 1].val == '[' and toks[i + 2].kind == 'str' and toks[i + 4].val == '=':
            out.add(toks[i + 2].val)
    return out


def locals_of(toks):
    out, i, n = set(), 0, len(toks)
    while i < n:
        v = toks[i].val if toks[i].kind == 'name' else ''
        if v in ('local', 'for'):
            j = i + 1
            if j < n and toks[j].val == 'function' and j + 1 < n:
                out.add(toks[j + 1].val)
                i = j
                continue
            while j < n and toks[j].kind == 'name' and toks[j].val not in KEYWORDS:
                out.add(toks[j].val)
                if j + 1 < n and toks[j + 1].val == ',':
                    j += 2
                else:
                    break
        elif v == 'function':
            j = i + 1
            while j < n and toks[j].val != '(':
                j += 1
            j += 1
            while j < n and toks[j].val != ')':
                if toks[j].kind == 'name':
                    out.add(toks[j].val)
                j += 1
        i += 1
    return out


def constants(toks, only_global=False):
    """Names given exactly one text value in the script:  local tanker = "Texaco" """
    val, count = {}, collections.Counter()
    for i in range(len(toks) - 2):
        t = toks[i]
        if t.kind == 'name' and toks[i + 1].val == '=' and toks[i + 1].kind == 'op' and not (i and toks[i - 1].val in ('.', ':', '{')):
            if i and toks[i - 1].val == ',':
                count[t.val] += 5
            count[t.val] += 1
            if toks[i - 1].val == 'local' and i and only_global:
                count[t.val] += 5
            v, after = toks[i + 2], toks[i + 3] if i + 3 < len(toks) else None
            if v.kind == 'str' and not (after and after.kind == 'op' and after.val in ('..', ':', '.', ',')) and not (after and after.val in ('or', 'and')):
                val[t.val] = v.val
        elif t.val in ('for', ) or t.val == 'function':
            pass
    params = set()
    i = 0
    while i < len(toks):
        if toks[i].val == 'function' and toks[i].kind == 'name':
            j = i + 1
            while j < len(toks) and toks[j].val != '(':
                j += 1
            while j < len(toks) and toks[j].val != ')':
                params.add(toks[j].val)
                j += 1
            i = j
        i += 1
    return {k: v for k, v in val.items() if count[k] == 1 and k not in params}


def guarded(toks, i):
    """True when the call is itself the thing being tested:  if Group.getByName("x") then"""
    j = i - 1
    while j >= 0 and toks[j].val in ('(', 'not', 'and', 'or'):
        j -= 1
    return j >= 0 and toks[j].val in ('if', 'elseif', 'while') and toks[j].kind == 'name'


def guard_word(src, word):
    """True when a script checks that something exists before it uses it."""
    k = (src, word)
    if k not in _guards:
        w = re.escape(word)
        _guards[k] = bool(re.search(
            r'\b(if|elseif|and|or)\s+(not\s+)?\(?\s*(_G\.)?%s\s*(then|and\b|or\b|~=|==|\))|type\s*\(\s*%s\s*\)|\b%s\s*=\s*%s\s+or\b|(?<![\w.:])%s\s+and\b' % ((w,) * 5), src))
    return _guards[k]


_guards = {}


def created_names(user):
    """Names scripts give to things they spawn, so they are not reported as missing."""
    made = set()
    for s in user:
        T = s.toks
        for i, t in enumerate(T[:-2]):
            if t.val in ('name', 'groupName', 'unitName', 'newGroupName', 'clone') and T[i + 1].val == '=' and T[i + 2].kind == 'str':
                made.add(T[i + 2].val)
            if t.val == ']' and i >= 2 and T[i - 1].val in ('name', 'groupName') and T[i + 1].val == '=' and T[i + 2].kind == 'str':
                made.add(T[i + 2].val)
            if t.val in ('NewWithAlias', 'Spawn', 'SpawnFromPointVec2', 'SpawnFromCoordinate', 'InitNamePrefix', 'New', 'SpawnFromZone') and T[i + 1].val == '(':
                a, _ = L.split_args(T, i + 1)
                if t.val == 'New' and not (i >= 2 and T[i - 2].val.startswith(('ZONE_', 'SPAWNSTATIC'))):
                    continue
                for x in a[(1 if t.val == 'NewWithAlias' else 0):]:
                    if len(x) >= 1 and x[0].kind == 'str':
                        made.add(x[0].val)
    return {m for m in made if len(m) > 1}


def _created(self, name, prefix=False):
    base = name.split('#')[0]
    return '#' in name or name in self.made or base in self.made or (prefix and any(name in m for m in self.made))


Doctor.created = _created


if __name__ == '__main__':
    for p in sys.argv[1:]:
        d = Doctor(p)
        try:
            res = d.run()
        except BadMission as e:
            print(p, '\n  CAN NOT OPEN:', e)
            continue
        print(p, d.stats)
        for f in res:
            print('  [%s] %s\n        %s %s\n        @ %s' % (f.level, f.title, f.detail, f.fix, f.where))
            if f.snippet:
                print('\n'.join('          ' + x for x in f.snippet.split('\n')))
