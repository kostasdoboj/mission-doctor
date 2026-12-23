# Third-party work

Included in the app:

| What | Used for | License |
|---|---|---|
| [Qt for Python (PySide6)](https://doc.qt.io/qtforpython-6/) | The interface | LGPL-3.0 |
| [Lupa](https://github.com/scoder/lupa), with Lua 5.1 | Checking Lua syntax | MIT |
| [Python](https://www.python.org/) | Running the app | PSF License |
| [PyInstaller](https://pyinstaller.org/) | Packing the exe | GPL-2.0 with an exception for packed apps |
| [Barlow](https://github.com/jpt/barlow) font | Text | OFL-1.1, in `assets/Barlow-OFL.txt` |

`api.json` holds plain facts collected from these projects:

| What | Taken from |
|---|---|
| Names of DCS scripting functions and events | [dcs-lua-definitions](https://github.com/omltcat/dcs-lua-definitions) |
| Airfield names, numbers and positions | [pydcs](https://github.com/pydcs/dcs) (LGPL-3.0) |
| Names of MOOSE classes | [MOOSE](https://github.com/FlightControl-Master/MOOSE) |

No script library is included in this repository or in the exe.
