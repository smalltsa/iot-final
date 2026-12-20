#!/bin/bash
# on the second Pi: (re)start the alarm station against the real IoTtalk; "stop" only stops it
pkill -TERM -f "[a]larm_station.py"; sleep 2; pkill -KILL -f "[a]larm_station.py" 2>/dev/null
[ "$1" = stop ] && { echo "alarm station stopped"; exit 0; }
cd ~/iot_alarm
setsid nohup python3 -W ignore -u alarm_station.py --server https://class.iottalk.tw > alarm.log 2>&1 < /dev/null &
sleep 8
cut -c1-170 alarm.log
pgrep -f "[a]larm_station.py" > /dev/null || { echo "ALARM STATION NOT RUNNING"; exit 1; }
echo "alarm station running"
