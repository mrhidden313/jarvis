@echo off
rem JARVIS v2: double-click to start. The window stays open only if JARVIS crashes, so the error can be read.
cd /d "%~dp0"
.venv\Scripts\python.exe main.py
if errorlevel 1 pause
