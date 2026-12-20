#!/bin/bash
# 筆電（WSL）這邊跑：倒車。  car_back.sh [幾公尺，預設 0.35，最多 0.6]
cd "$(dirname "$0")"
bash run_pi.sh pi_move.sh back "${1:-0.35}" 2>&1 | grep -E "backed|stop:|no /odom|Error" | cut -c1-150
