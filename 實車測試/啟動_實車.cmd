@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PY=python
set MODE=%1
if "%MODE%"=="" set MODE=contact
set PI2=-o BatchMode=yes -o ConnectTimeout=8 -o HostKeyAlias=STATION_IP
set IP=
for /f "usebackq delims=" %%i in (`powershell -NoProfile -Command "(Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -like 'LAB_SUBNET.*' } | Select-Object -First 1).IPAddress"`) do set IP=%%i
if "%IP%"=="" (
  echo [X] 筆電沒有連到 Pairlab：先連 Pairlab 的 Wi-Fi 再執行一次
  pause
  exit /b 1
)
echo === 1/3 控制台（筆電 %IP%，LINE 不送）
netstat -ano | findstr /c:":8000 " | findstr LISTENING >nul
if errorlevel 1 (
  start "control desk" /d "%~dp0.." cmd /k %PY% -u control_desk.py --no-line --server https://class.iottalk.tw
  timeout /t 4 >nul
) else (
  echo     已經有一個控制台在跑，沿用
)
start "" http://127.0.0.1:8000/
echo === 2/3 警報站（第二台樹莓派 STATION_IP）
scp -q %PI2% ..\alarm_station.py ..\iot_device.py STATION_USER@STATION_IP:iot_alarm/
scp -q %PI2% pi2_alarm.sh STATION_USER@STATION_IP:/tmp/pi2_alarm.sh
ssh %PI2% STATION_USER@STATION_IP "tr -d '\r' < /tmp/pi2_alarm.sh > /tmp/pi2.sh; bash /tmp/pi2.sh < /dev/null"
if errorlevel 1 echo [X] 警報站沒有起來：第二台樹莓派有開、有連 Pairlab 嗎？
echo === 3/3 小車（CAR_IP，模式 %MODE%）
wsl -d Ubuntu-22.04 -- bash car_start.sh %MODE% http://%IP%:8000
echo.
echo 都好了的話：儀表板右上角應該是「小車在線」。接著用「開一趟.cmd」「倒車.cmd」，認領按警報站的實體按鈕。
pause
