@echo off
rem Runs Homelab Command Center with Python 3.10 or later.
cd /d "%~dp0.."
set "PY=python"
where py >nul 2>nul && set "PY=py"
%PY% windows\launcher.py
if errorlevel 1 pause
