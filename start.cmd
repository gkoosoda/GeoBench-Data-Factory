@echo off
cd /d "%~dp0"
set "PY=.local\Scripts\python.exe"
if not exist "%PY%" set "PY=.venv\Scripts\python.exe"
"%PY%" -m streamlit run main.py --server.address 127.0.0.1 --server.headless false
pause
