@echo off
cd /d "%~dp0"
echo Installing dependencies...
pip install -q -r requirements.txt
echo.
echo Dashboard: http://localhost:5000
echo Ctrl+C to stop.
echo.
python app.py
