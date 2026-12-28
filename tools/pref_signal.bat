@echo off
rem Preferred-share discount signal, weekdays 18:40. Output: logs\pref_signal.log
rem Preview without sending: .venv\Scripts\python.exe -m bots.pref.run
cd /d "%~dp0.."
if not exist logs mkdir logs
set PYTHONIOENCODING=utf-8
".venv\Scripts\python.exe" -m bots.pref.run --send >> "logs\pref_signal.log" 2>&1
