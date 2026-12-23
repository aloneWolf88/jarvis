@echo off
rem IPO alert, run daily at 19:00. Output: logs\ipo_notify.log
rem Preview without sending: .venv\Scripts\python.exe -m bots.ipo.notify
cd /d "%~dp0.."
if not exist logs mkdir logs
set PYTHONIOENCODING=utf-8
".venv\Scripts\python.exe" -m bots.ipo.notify --send >> "logs\ipo_notify.log" 2>&1
