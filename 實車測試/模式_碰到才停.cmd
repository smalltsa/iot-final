@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem 換成「碰到才停」（預設）：觸板壓下才停。只重開小車上的碰撞程式（約 25 秒）；小車要已經用 啟動_實車.cmd 開好。
set IP=
for /f "usebackq delims=" %%i in (`powershell -NoProfile -Command "(Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -like 'LAB_SUBNET.*' } | Select-Object -First 1).IPAddress"`) do set IP=%%i
if "%IP%"=="" (
  echo [X] 筆電沒有連到 Pairlab
  pause
  exit /b 1
)
echo 換成「碰到才停」（預設）：觸板壓下才停（約 25 秒）...
wsl -d Ubuntu-22.04 -- bash car_mode.sh contact http://%IP%:8000
pause
