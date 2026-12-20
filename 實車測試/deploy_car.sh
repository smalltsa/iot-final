#!/bin/bash
# 筆電（WSL）這邊跑：把目前的程式和工具放到小車的 ~/iot_alarm。車上的 IoTtalk 身分檔 .mac_burger 不會動。
cd "$(dirname "$0")"
O="-o BatchMode=yes -o ConnectTimeout=8 -o HostName=CAR_IP -o HostKeyAlias=ros-pi"
T=$(mktemp -d)
for f in ../burger_bridge.py ../evidence.py ../iot_device.py drive_test.py hold_test.py move.py env_car.sh; do
  tr -d '\r' < "$f" > "$T/$(basename "$f")"
done
scp -q $O "$T"/* ros-pi:iot_alarm/ || { echo "[X] 檔案傳不到小車"; exit 1; }
ssh $O ros-pi 'cd ~/iot_alarm && python3 -m py_compile burger_bridge.py evidence.py iot_device.py drive_test.py hold_test.py move.py && echo "小車上的程式已更新"'
