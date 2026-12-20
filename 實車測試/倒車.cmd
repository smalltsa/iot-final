@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem 倒車.cmd [幾公尺，預設 0.35，最多 0.6]
wsl -d Ubuntu-22.04 -- bash car_back.sh %1
pause
