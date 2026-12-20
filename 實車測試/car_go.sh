#!/bin/bash
# 筆電（WSL）這邊跑：讓小車直直往前開一趟，碰到（或靠近）就停。  car_go.sh [速度 m/s，預設 0.10] [最多開幾公尺，預設 0.6]
cd "$(dirname "$0")"
v=${1:-0.10}; d=${2:-0.6}
t=$(awk -v v="$v" -v d="$d" 'BEGIN { printf "%d", d / v + 5 }')
bash run_pi.sh pi_drive.sh "$v" "$d" "$t" 2>&1 | grep -E "start:|STOP|end:|觸板|not driving|ZERO FAILED|assert|Error" | sed -E 's/\[INFO\] \[[0-9.]+\] \[iottalk_bridge\]: //' | cut -c1-150
