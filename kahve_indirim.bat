@echo off
cd /d "%~dp0"
py kahve_indirim.py %*
if errorlevel 1 pause
