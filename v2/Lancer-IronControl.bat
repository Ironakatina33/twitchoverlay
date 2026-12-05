@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
 echo Python 3 est requis : https://www.python.org/downloads/
 pause
 exit /b 1
)
py -3 update.py
if errorlevel 1 echo Mise a jour indisponible, lancement de la version locale.
start "" http://localhost:8765
py -3 server.py
pause
