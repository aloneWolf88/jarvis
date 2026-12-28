@echo off
rem Asset allocation page, weekdays 18:50. Updates only on the last trading day of a month. Output: logs\alloc_update.log
rem Latest close now: .venv\Scripts\python.exe -m bots.alloc.run --latest
cd /d "%~dp0.."
if not exist logs mkdir logs
set PYTHONIOENCODING=utf-8
".venv\Scripts\python.exe" -m bots.alloc.run --send >> "logs\alloc_update.log" 2>&1
