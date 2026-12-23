"""Lua helpers for Mission Doctor.

Nothing here ever runs mission code. Data files are parsed by our own reader,
and scripts are only tokenised (and compiled, not executed, for syntax checks).
"""
import re
from collections import namedtuple

Tok = namedtuple('Tok', 'kind val line pos')   # kind: name, str, num, op

_LEX = re.compile(r'''
   (?P<ws>\s+)
 | (?P<lcom>--\[(?P<ceq>=*)\[.*?(?:\](?P=ceq)\]|\Z))
 | (?P<com>--[^\n]*)
 | (?P<lstr>\[(?P<seq>=*)\[.*?(?:\](?P=seq)\]|\Z))
 | (?P<str>"(?:\\\r\n|\\.|[^"\\\n])*"|'(?:\\\r\n|\\.|[^'\\\n])*')
 | (?P<num>0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
 | (?P<name>[A-Za-z_]\w*)
 | (?P<op>\.\.\.|\.\.|==|~=|<=|>=|.)
''', re.X | re.S)

_ESC = {'n': '\n', 't': '\t', 'r': '\r', 'a': '\a', 'b': '\b', 'f': '\f', 'v': '\v',
        '\\': '\\', '"': '"', "'": "'", '\n': '\n'}


def unescape(body):
    if '\\' not in body:
        return body
    return re.sub(r'\\(\d{1,3}|\r\n|.)', lambda m: chr(int(m[1]) & 255) if m[1].isdigit()
                  else ('\n' if m[1] == '\r\n' else _ESC.get(m[1], m[1])), body, flags=re.S)


def tokenize(src):
    toks, line = [], 1
    for m in _LEX.finditer(src):
        k, t = m.lastgroup, m.group()
        if m.group('lcom') is not None:
            k = 'com'
        elif m.group('lstr') is not None:
            k = 'lstr'
        if k == 'str':
            toks.append(Tok('str', unescape(t[1:-1]), line, m.start()))
        elif k == 'lstr':
            n = len(m.group('seq')) + 2
            v = t[n:-n]
            toks.append(Tok('str', v[1:] if v.startswith('\n') else v, line, m.start()))
        elif k in ('name', 'num', 'op'):
            toks.append(Tok(k, t, line, m.start()))
        line += t.count('\n')
    return toks


class DataError(ValueError):
    pass


def parse_data(src):
    """Read a DCS data file ('mission = { ... }') into dicts, without running it."""
    toks = [t for t in tokenize(src.lstrip('\ufeff'))]
    out, i, n = {}, 0, len(toks)

    def value(i, depth):
        if depth > 150:
            raise DataError('nested too deeply')
        if i >= n:
            raise DataError('the file ends in the middle of a table')
        t = toks[i]
        if t.kind == 'str':
            return t.val, i + 1
        if t.kind == 'num':
            return number(t.val), i + 1
        if t.val == '-' and i + 1 < n and toks[i + 1].kind == 'num':
            return -number(toks[i + 1].val), i + 2
        if t.kind == 'name':
            # nan/inf style tokens and unknown names are kept as text
            return {'true': True, 'false': False, 'nil': None}.get(t.val, t.val), i + 1
        if t.val == '-':
            return None, i + 2
        if t.val != '{':
            raise DataError('line %d: unexpected "%s"' % (t.line, t.val))
        i += 1
        d, auto = {}, 1
        while True:
            if i >= n:
                raise DataError('the file ends in the middle of a table')
            t = toks[i]
            if t.val == '}' and t.kind == 'op':
                return d, i + 1
            if t.kind == 'op' and t.val in ',;':
                i += 1
                continue
            if t.kind == 'op' and t.val == '[':
                k, i = value(i + 1, depth + 1)
                if i + 1 >= n or toks[i].val != ']' or toks[i + 1].val != '=':
                    raise DataError('line %d: broken table key' % t.line)
                d[k], i = value(i + 2, depth + 1)
            elif t.kind == 'name' and i + 1 < n and toks[i + 1].val == '=' and toks[i + 1].kind == 'op':
                d[t.val], i = value(i + 2, depth + 1)
            else:
                d[auto], i = value(i, depth + 1)
                auto += 1

    while i < n:
        if toks[i].kind == 'name' and i + 1 < n and toks[i + 1].val == '=':
            name = toks[i].val
            out[name], i = value(i + 2, 0)
        else:
            i += 1
    return out


def number(t):
    if t[:2] in ('0x', '0X'):
        return int(t, 16)
    f = float(t)
    return int(f) if f.is_integer() and abs(f) < 1e15 else f


_lua = None


def syntax_error(src):
    """Compile with real Lua 5.1 (what DCS uses). Returns (line, message), None, or False if unavailable."""
    global _lua
    if src.startswith('\x1b'):
        return (1, 'this is compiled Lua, so it can not be checked')
    if _lua is None:
        try:
            from lupa.lua51 import LuaRuntime
            rt = LuaRuntime(register_eval=False, unpack_returned_tuples=True, encoding='latin-1')
            # loadstring only compiles; the returned function is dropped and never called
            _lua = rt.eval('function(s) local f, e = loadstring(s, "=script") if f then return nil end return e end')
        except Exception:
            _lua = False
    if _lua is False:
        return False
    body = src.lstrip('\ufeff')
    if body.startswith('#'):
        body = '--' + body
    err = _lua(body.encode('utf8', 'replace').decode('latin-1'))
    if not err:
        return None
    m = re.match(r'script:(\d+): (.*)', err, re.S)
    return (int(m[1]), m[2]) if m else (1, err)


def function_depths(toks):
    """For each token: how many functions enclose it (0 = runs as soon as the script loads)."""
    depths, stack, fn = [], [], 0
    for t in toks:
        if t.kind == 'name':
            if t.val == 'function':
                stack.append('f')
                fn += 1
            elif t.val in ('do', 'then'):
                # 'elseif ... then' continues the open 'if' block
                if not (t.val == 'then' and stack and stack[-1] == 'elseif'):
                    stack.append('b')
                else:
                    stack[-1] = 'b'
            elif t.val == 'elseif':
                if stack:
                    stack[-1] = 'elseif'
            elif t.val == 'repeat':
                stack.append('b')
            elif t.val in ('end', 'until') and stack:
                if stack.pop() == 'f':
                    fn -= 1
        depths.append(fn)
    return depths


def match_close(toks, i):
    """Index of the bracket closing toks[i], or None."""
    pairs = {'(': ')', '{': '}', '[': ']'}
    stack = []
    for j in range(i, len(toks)):
        t = toks[j]
        if t.kind != 'op':
            continue
        if t.val in pairs:
            stack.append(pairs[t.val])
        elif stack and t.val == stack[-1]:
            stack.pop()
            if not stack:
                return j
    return None


def split_args(toks, i):
    """Arguments of the call whose '(' (or string/table argument) is at i. Returns (list of token lists, end index)."""
    t = toks[i]
    if t.kind == 'str':
        return [[t]], i
    if t.val == '{' and t.kind == 'op':
        j = match_close(toks, i)
        return ([toks[i:j + 1]], j) if j else ([], None)
    j = match_close(toks, i)
    if j is None:
        return [], None
    args, cur, depth, fn = [], [], 0, 0
    for t in toks[i + 1:j]:
        if t.kind == 'op' and t.val in '({[':
            depth += 1
        elif t.kind == 'op' and t.val in ')}]':
            depth -= 1
        elif t.kind == 'name' and t.val in ('function', 'do', 'then', 'repeat'):
            fn += 1
        elif t.kind == 'name' and t.val in ('end', 'until', 'elseif'):
            fn -= 1
        if t.kind == 'op' and t.val == ',' and depth == 0 and fn == 0:
            args.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur or args:
        args.append(cur)
    return args, j
