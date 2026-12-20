@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PY=python
start "1 mock IoTtalk" cmd /k %PY% -u mock_iottalk.py
timeout /t 2 >nul
start "2 control desk" cmd /k %PY% -u control_desk.py --no-line
start "3 alarm station (Enter = ack)" cmd /k %PY% -u alarm_station.py --mock
timeout /t 3 >nul
start "" http://127.0.0.1:8000/
start "" http://127.0.0.1:9999/tree
start "5 DormBot stand-in" cmd /k %PY% -u dormlink.py --fake-meter
start "4 sim car" cmd /k %PY% -u sim_car.py
