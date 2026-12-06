@echo off
set PYTHONUTF8=1
"%~dp0..\..\runtime\Scripts\python.exe" "%~dp0agent.py" --listen 127.0.0.1
