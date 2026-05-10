@echo off
REM Double-click to launch voice-buddy. No console window appears.
REM voice_buddy.py auto-spawns server.py if not already running, and
REM kills it on Quit.
REM
REM Logs:
REM   server.log         -- bridge (Whisper / OCR / LLM / TTS)
REM Tray icon -> right-click -> Quit to stop everything.

set PYW="C:\Users\lixun\AppData\Local\Programs\Python\Python312\pythonw.exe"
set SCRIPT="%~dp0voice_buddy.py"

start "" %PYW% -X utf8 %SCRIPT%
