@echo off
chcp 65001 >nul
rem 兩台樹莓派關機。關機要密碼，所以要自己打（打字不會顯示）。先跑過 收工.cmd 再跑這個。
echo [1/2] 第二台樹莓派（警報站）關機：請打它的密碼
ssh -t -o ConnectTimeout=8 -o HostKeyAlias=STATION_IP STATION_USER@STATION_IP "sudo shutdown -h now"
echo.
echo [2/2] 小車的樹莓派關機：請打它的密碼
wsl -d Ubuntu-22.04 -- ssh -t -o ConnectTimeout=8 -o HostName=CAR_IP -o HostKeyAlias=ros-pi ros-pi "sudo shutdown -h now"
echo.
echo 等 20 秒，樹莓派的綠燈不再閃之後：關掉小車的電源開關、拔掉第二台樹莓派的電源。
pause
