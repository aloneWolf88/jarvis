:: start_jarvis.bat
@echo off
:: old(D: to E:): start "TelegramBot" python D:\workspace\jarvis\telegram_bot.py
start "TelegramBot" E:\workspace\jarvis\.venv\Scripts\python.exe E:\workspace\jarvis\telegram_bot.py
:: old(D: to E:): start "Scheduler"   python D:\workspace\jarvis\scheduler.py
start "Scheduler"   E:\workspace\jarvis\.venv\Scripts\python.exe E:\workspace\jarvis\scheduler.py