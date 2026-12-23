@echo off
setlocal
cd /d "%~dp0"
title Building Mission Doctor
set PY=py -3
py -3 --version >nul 2>nul || set PY=python
%PY% -c "import sys; sys.exit(sys.version_info < (3,10))" 2>nul || goto nopy
echo Building MissionDoctor.exe. This takes a few minutes and needs the internet.
echo.
set W=%TEMP%\MissionDoctorBuild
if exist "%W%" rmdir /s /q "%W%"
%PY% -m venv "%W%\env" || goto fail
"%W%\env\Scripts\python.exe" -m pip install -q --disable-pip-version-check -r requirements.txt pyinstaller || goto fail
"%W%\env\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --windowed --name MissionDoctor --icon "%CD%\assets\icon.ico" --add-data "%CD%\api.json;." --add-data "%CD%\assets;assets" --hidden-import lupa.lua51 --distpath "%CD%" --workpath "%W%\work" --specpath "%W%" mission_doctor.py || goto fail
rmdir /s /q "%W%"
echo.
echo Done. MissionDoctor.exe is in this folder. It is the only file you need.
explorer /select,"%CD%\MissionDoctor.exe"
pause
exit /b 0
:nopy
echo Python 3.10 or newer was not found. Install it from python.org, then run this again.
pause
exit /b 1
:fail
echo.
echo The build failed. The reason is in the text above.
pause
exit /b 1
