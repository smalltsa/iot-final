@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 停掉小車上的程式（車的電源要自己關）...
wsl -d Ubuntu-22.04 -- bash run_pi.sh pi_up.sh stop
echo 停掉警報站...
ssh -o BatchMode=yes -o ConnectTimeout=8 -o HostKeyAlias=STATION_IP STATION_USER@STATION_IP "pkill -TERM -f '[a]larm_station.py'; sleep 2; pkill -KILL -f '[a]larm_station.py'; sleep 1; pgrep -f '[a]larm_station.py' > /dev/null && echo still running || echo alarm station stopped"
echo 控制台的黑色視窗自己關掉就可以了。
pause
