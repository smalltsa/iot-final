source ~/iot_alarm/env_car.sh
pgrep -f "[b]urger_bridge.py" > /dev/null || { echo "bridge not running: not driving"; exit 1; }
cd ~/iot_alarm
echo "### bridge log mark $(date +%H:%M:%S)" >> bridge.log
timeout 30 python3 -u hold_test.py "$@"; echo "driver exit $?"
timeout 10 ros2 topic pub --once /cmd_vel geometry_msgs/msg/Twist "{}" > /dev/null 2>&1 && echo "extra zero sent" || echo "EXTRA ZERO FAILED"
sleep 3
echo "--- bridge log (non-idle lines since mark)"
sed -n '/### bridge log mark/,$p' bridge.log | tail -n +2 | grep -vE "Evidence \[[0-9]+, [0-9]+, 0, 0, 0, 0, 0\]" | sed -E 's/\[INFO\] \[[0-9.]+\] \[iottalk_bridge\]: //' | cut -c1-150 | awk '{k=$0; sub(/Evidence \[[0-9]+, [0-9]+, /,"Evidence [",k); sub(/ 前方.*/,"",k); if (k!=p) print; p=k}' | tail -n 25
vcgencmd get_throttled
