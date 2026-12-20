#!/bin/bash
# 筆電（WSL）這邊跑：只重開小車上的碰撞程式，換模式。  car_mode.sh [contact|near] [控制台網址]
cd "$(dirname "$0")"
bash run_pi.sh pi_bridge.sh "${1:-contact}" real "${2:-http://DESK_IP:8000}" > /tmp/car_bridge.txt 2>&1
grep -E "stop-on|註冊完成|相機|NOT RUNNING" /tmp/car_bridge.txt | sed -E 's/\[INFO\] \[[0-9.]+\] \[iottalk_bridge\]: //'
grep -q "註冊完成" /tmp/car_bridge.txt && echo "小車 OK" || echo "[X] 碰撞程式沒有連上 IoTtalk（看 /tmp/car_bridge.txt）"
