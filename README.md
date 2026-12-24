# Mission Doctor

Finds broken triggers and script mistakes in DCS World missions before you fly them.

Drop in a `.miz`. Mission Doctor shows what is broken, where it is, and how to fix it. It only reads your mission and never changes it.

<img width="1456" height="863" alt="image" src="https://github.com/user-attachments/assets/27201153-e9ed-47f7-a585-500bac3ae01a" />

## Download

Get `MissionDoctor.exe` from the [latest release](../../releases/latest). It is one file, and there is nothing to install.

Windows may say "unknown publisher", because the app is not signed. Choose **More info**, then **Run anyway**. The exe is built by GitHub from the code on this page.

<p align="center">
  <a href="https://modhangar.com/mods/mission-doctor/"><img src="https://modhangar.com/insignia/modhangar-en.png" alt="Mission Doctor on Modhangar" /></a>
</p>

## What it checks

**Scripts**

- Lua syntax errors, with the line number
- DCS functions that do not exist, or are called with `:` instead of `.`
- Functions and tables that are used but never created
- Group, unit, static, zone and prefix names that are not in the mission, with the closest match
- Sounds a script plays that are not inside the `.miz`
- Scripts that load files from your own PC, or need `io`, `lfs` or `os`

**Script libraries**

- Functions that do not exist in the version of MOOSE, MIST, CTLD, Skynet or another library your mission uses
- Libraries that are missing, loaded twice, or loaded after the script that needs them
- DML modules whose required modules are missing or loaded too late

**Triggers and mission**

- Conditions and actions that point at deleted groups, units or zones
- Flags that a trigger waits for but nothing sets
- Missing files, duplicate names and IDs, shared parking spots
- Tankers, AWACS and carriers on the same frequency, and beacons on the same TACAN or ICLS channel
- Groups that start at another side's airfield
- Mods that players need

## How to use it

1. Drop a `.miz` on the window, or choose **Open mission**. A single `.lua` file works too.
2. Click a problem to see the code, the fix, and where it is on the map.
3. Fix it in the DCS mission editor and save. Mission Doctor checks the mission again by itself.

If a message is not a problem in your mission, choose **This is fine**. It stays hidden for that mission.

**Save report** makes a web page you can send to someone.

### Libraries

Mission Doctor reads the copy of each library inside your mission, so it checks against the exact version you use. It recognizes MOOSE, MIST, CTLD, CSAR, Skynet IADS, DML, SPGG, EWRS, Splash Damage, STTS, VEAF and others, and can usually recognize a library it has never seen.

Choose **Libraries** to add your own. You can also check your scripts against a different version, for example to see whether they would still work after updating MOOSE.

## What it can not do

- It does not run your scripts. Names that a script builds while it runs can not be checked, and the app tells you how many it skipped.
- It does not simulate AI, weapons or performance.
- "No errors" means it found nothing wrong. Still fly the mission once.

## Report a wrong message

Open an [issue](../../issues/new/choose) and attach the file from **Save report**. The report contains the lines of code around each problem, so look through it first if your scripts are private.

## Run it from source

You need Python 3.10 or newer.

```
pip install -r requirements.txt
python mission_doctor.py
```

You can also check missions from the command line:

```
python engine.py "My mission.miz"
```

To build the exe on your own PC, run `Build exe.bat`. To run the tests:

```
python -m unittest discover tests
```

## Credits

Made by kostasdoboj.

The code is under the [MIT license](LICENSE). The app uses other people's work, listed in [THIRD_PARTY.md](THIRD_PARTY.md).

Mission Doctor is a community tool. It is not made or endorsed by Eagle Dynamics, or by the authors of the libraries it checks.
