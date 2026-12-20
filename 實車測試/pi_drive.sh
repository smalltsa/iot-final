source ~/iot_alarm/env_car.sh
pgrep -f "[b]urger_bridge.py" > /dev/null || { echo "bridge not running: not driving"; exit 1; }
cd ~/iot_alarm
echo "### bridge log mark $(date +%H:%M:%S)" >> bridge.log
timeout 45 python3 -u drive_test.py "$@"; echo "driver exit $?"
timeout 10 ros2 topic pub --once /cmd_vel geometry_msgs/msg/Twist "{}" > /dev/null 2>&1 && echo "extra zero sent" || echo "EXTRA ZERO FAILED"
sleep 4
echo "--- bridge log (non-idle lines since mark)"
sed -n '/### bridge log mark/,$p' bridge.log | tail -n +2 | grep -vE "Evidence \[[0-9]+, [0-9]+, 0, 0, 0, 0, 0\]" | cut -c1-190 | tail -n 45
vcgencmd get_throttled
