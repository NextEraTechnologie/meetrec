@echo off
rem Lance MeetRec sans fenêtre de console (icône dans la zone de notification).
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" -m meetrec

