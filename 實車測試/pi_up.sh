source ~/iot_alarm/env_car.sh
pkill -INT -f "[d]rive_test.py|[h]old_test.py|[m]ove.py" && sleep 3   # a driver is still running: let it end first (it sends zero speed when it ends)
pkill -f "[s]w_log.py"; pkill -INT -f "[b]urger_bridge.py"; pkill -INT -f "[t]urtlebot3_bringup robot.launch"; sleep 3
pkill -f "[t]urtlebot3_ros"; pkill -f "[h]lds_laser_publisher"; pkill -f "[r]obot_state_publisher"
[ "$1" = stop ] && { echo stopped; exit 0; }
: > ~/bringup.log; setsid nohup ros2 launch turtlebot3_bringup robot.launch.py >> ~/bringup.log 2>&1 < /dev/null &
for i in $(seq 25); do grep -qE "Run!|process has died|Failed" ~/bringup.log && break; sleep 1; done; sleep 6
grep -vE "^\s*$" ~/bringup.log | cut -c1-150 | tail -14
echo "--- topics"; timeout 12 ros2 topic list --no-daemon --spin-time 4 | tr '\n' ' '; echo
echo "--- rates"; timeout 9 ros2 topic hz /scan 2>&1 | grep -m1 average; timeout 7 ros2 topic hz /odom 2>&1 | grep -m1 average; timeout 7 ros2 topic hz /imu 2>&1 | grep -m1 average
timeout 8 ros2 topic echo --once /battery_state 2>/dev/null | grep -E "voltage|percentage"
timeout 8 ros2 topic info -v /cmd_vel 2>/dev/null | grep -E "Node name|Reliability|count" | tr '\n' ' '; echo
vcgencmd get_throttled
