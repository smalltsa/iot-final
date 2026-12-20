#!/bin/bash
# 筆電（WSL）這邊跑：啟動小車上的全部（底盤 + 碰撞程式），接正式的 IoTtalk。
#   car_start.sh [contact|near] [控制台網址]      contact = 碰到才停（預設）、near = 靠近就停
cd "$(dirname "$0")"
O="-o BatchMode=yes -o ConnectTimeout=6 -o HostName=CAR_IP -o HostKeyAlias=ros-pi"
for i in $(seq 20); do
  ssh $O ros-pi true 2>/dev/null && break
  echo "等小車的樹莓派開機（第 $i 次，開機大約要 2 分鐘）..."; sleep 6
done
ssh $O ros-pi true 2>/dev/null || { echo "[X] 連不到小車（CAR_IP）：車有開嗎？筆電有連 Pairlab 嗎？"; exit 1; }
bash deploy_car.sh || exit 1
echo "啟動底盤（約 40 秒）..."
bash run_pi.sh pi_up.sh > /tmp/car_up.txt 2>&1
grep -q "Run!" /tmp/car_up.txt || { tail -n 8 /tmp/car_up.txt; echo "[X] 底盤沒有起來（上面是最後幾行）"; exit 1; }
v=$(grep -m1 "^voltage" /tmp/car_up.txt | awk '{printf "%.2f", $2}')
echo "底盤 OK，電池 $v V（低於 11.0 V 請先充電）"
echo "啟動碰撞程式（約 15 秒）..."
bash run_pi.sh pi_bridge.sh "${1:-contact}" real "${2:-http://DESK_IP:8000}" > /tmp/car_bridge.txt 2>&1
grep -E "stop-on|註冊完成|相機|NOT RUNNING" /tmp/car_bridge.txt | sed -E 's/\[INFO\] \[[0-9.]+\] \[iottalk_bridge\]: //'
grep -q "註冊完成" /tmp/car_bridge.txt && echo "小車 OK" || { echo "[X] 碰撞程式沒有連上 IoTtalk（看 /tmp/car_bridge.txt）"; exit 1; }
