"""Builds small missions with known faults and checks that each one is found."""
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import engine
import luatools

MISSION = '''mission =
{
    ["theatre"] = "Caucasus",
    ["trigrules"] = { %(triggers)s },
    ["triggers"] = { ["zones"] = { [1] = { ["zoneId"] = 1, ["name"] = "LZ Alpha", ["x"] = 0, ["y"] = 0, ["radius"] = 3000 } } },
    ["coalition"] =
    {
        ["blue"] = { ["country"] = { [1] = { ["name"] = "USA", ["plane"] = { ["group"] = { [1] =
        {
            ["groupId"] = 1, ["name"] = "Player Hornet", ["x"] = 0, ["y"] = 0, ["route"] = { ["points"] = {} },
            ["units"] = { [1] = { ["unitId"] = 1, ["name"] = "Hornet 1", ["type"] = "FA-18C_hornet", ["skill"] = "Client", ["x"] = 0, ["y"] = 0 } },
        } } } } } },
        ["red"] = { ["country"] = { [1] = { ["name"] = "Russia", ["plane"] = { ["group"] = { [1] =
        {
            ["groupId"] = 2, ["name"] = "Red CAP", ["x"] = 9000, ["y"] = 9000, ["lateActivation"] = true, ["route"] = { ["points"] = {} },
            ["units"] = { [1] = { ["unitId"] = 2, ["name"] = "Red CAP-1", ["type"] = "MiG-29S", ["skill"] = "High", ["x"] = 9000, ["y"] = 9000 } },
        } } } } } },
    },
}
'''
LOAD = '["predicate"] = "triggerStart", ["comment"] = "Load", ["rules"] = {}, ["actions"] = { [1] = { ["predicate"] = "a_do_script_file", ["file"] = "%s" } }'
TINY_LIBRARY = '-- Tiny version 1.0\nTiny = {}\n' + ''.join('function Tiny.job%d(a) end\n' % i for i in range(9)) + 'function coalition.tinyAddGroup(a) end\n'


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def file(self, name, text):
        path = os.path.join(self.dir.name, name)
        with open(path, 'w', encoding='utf8') as fh:
            fh.write(text)
        return path

    def check(self, scripts, extra='', library=None):
        """Problems in a mission that loads the scripts in this order. Notes are left out."""
        triggers = ['[%d] = { %s }' % (i, LOAD % ('ResKey_%d' % i)) for i in range(1, len(scripts) + 1)]
        if extra:
            triggers.append('[%d] = { %s }' % (len(scripts) + 1, extra))
        path = os.path.join(self.dir.name, 'test.miz')
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr('mission', MISSION % {'triggers': ', '.join(triggers)})
            z.writestr('l10n/DEFAULT/dictionary', 'dictionary = {}')
            z.writestr('l10n/DEFAULT/mapResource', 'mapResource = { %s }' % ', '.join(
                '["ResKey_%d"] = "%s"' % (i, name) for i, (name, _) in enumerate(scripts, 1)))
            for name, text in scripts:
                if text is not None:
                    z.writestr('l10n/DEFAULT/' + name, text)
        return [f for f in engine.Doctor(path, library=library).run() if f.level != 'info']

    def expect(self, found, *parts):
        text = '\n'.join(' '.join((f.title, f.detail, f.fix)) for f in found)
        self.assertEqual(len(found), len(parts), text)
        for part in parts:
            self.assertIn(part, text)

    def test_healthy_mission_is_quiet(self):
        self.expect(self.check([('a.lua', 'local g = Group.getByName("Red CAP")\nlocal z = trigger.misc.getZone("LZ Alpha")\n')]))

    def test_syntax_error(self):
        self.assertIsNot(luatools.syntax_error('x = 1'), False, 'lupa is not installed')
        self.expect(self.check([('a.lua', 'function go()\n  if true then\n    env.info("x")\nend\n')]), 'syntax error on line')

    def test_wrong_name_gets_a_suggestion(self):
        self.expect(self.check([('a.lua', 'local g = Group.getByName("Red-CAP")')]), 'Did you mean "Red CAP"?')

    def test_wrong_kind_of_name(self):
        self.expect(self.check([('a.lua', 'local u = Unit.getByName("Red CAP")')]), 'is the name of a group')

    def test_wrong_dcs_function(self):
        self.expect(self.check([('a.lua', 'trigger.action.outTxt("x", 5)')]), 'trigger.action.outText')

    def test_missing_library(self):
        self.expect(self.check([('a.lua', 'A = SPAWN:New("Red CAP")')]), 'needs MOOSE')

    def test_missing_file(self):
        self.expect(self.check([('gone.lua', None)]), '"gone.lua" is missing')

    def test_library_may_extend_dcs(self):
        self.expect(self.check([('Tiny.lua', TINY_LIBRARY), ('a.lua', 'Tiny.job1(1)\ncoalition.tinyAddGroup(1)')]))

    def test_unknown_library_function(self):
        self.expect(self.check([('Tiny.lua', TINY_LIBRARY), ('a.lua', 'Tiny.jbo1(1)')]), 'has no function "Tiny.jbo1"')

    def test_added_library_is_used_instead(self):
        mine = self.file('Tiny.lua', TINY_LIBRARY.replace('job5', 'renamed'))
        scripts = [('Tiny.lua', TINY_LIBRARY), ('a.lua', 'Tiny.job5(1)')]
        self.expect(self.check(scripts))
        self.expect(self.check(scripts, library=[(mine, 'always')]), 'It does not exist in your Tiny')

    def test_deleted_group_and_unset_flag(self):
        extra = ('["predicate"] = "triggerOnce", ["comment"] = "Broken", ["rules"] = { [1] = { ["predicate"] = "c_flag_is_true", ["flag"] = 47 } }, '
                 '["actions"] = { [1] = { ["predicate"] = "a_activate_group", ["group"] = 99 } }')
        self.expect(self.check([], extra), 'uses a group that was deleted', 'waits for flag 47')

    def test_file_that_is_not_a_mission(self):
        with self.assertRaises(engine.BadMission):
            engine.Doctor(self.file('bad.miz', 'hello')).run()

    def test_mission_file_is_not_kept_open(self):
        self.check([('a.lua', 'x = 1')])
        path = os.path.join(self.dir.name, 'test.miz')
        doctor = engine.Doctor(path)
        doctor.run()
        os.remove(path)             # fails on Windows while the file is open
        self.assertTrue(doctor.mis.raw.fp.__class__.__name__ == 'BytesIO')

    def test_data_is_never_run(self):
        data = luatools.parse_data('mission = { ["a"] = "x\\\r\ny", [2] = -1.5, b = { true, false } }')
        self.assertEqual(data['mission'], {'a': 'x\ny', 2: -1.5, 'b': {1: True, 2: False}})
        with self.assertRaises(luatools.DataError):
            luatools.parse_data('mission = { ["a"] = os.exit() ')


if __name__ == '__main__':
    unittest.main()
