source ~/iot_alarm/env_car.sh
timeout 8 ros2 topic echo --once /battery_state 2>/dev/null | grep -E "^voltage|percentage"
vcgencmd get_throttled; vcgencmd measure_temp
