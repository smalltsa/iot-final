@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem 開一趟.cmd [速度 m/s，預設 0.10，最快 0.22] [最多開幾公尺，預設 0.6]
wsl -d Ubuntu-22.04 -- bash car_go.sh %1 %2
pause
