@echo off
rem Market briefing, weekdays 18:30. Output: logs\market_brief.log
rem Preview without sending: .venv\Scripts\python.exe -m bots.market.run
cd /d "%~dp0.."
if not exist logs mkdir logs
set PYTHONIOENCODING=utf-8
".venv\Scripts\python.exe" -m bots.market.run --send >> "logs\market_brief.log" 2>&1
