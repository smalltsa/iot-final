source ~/iot_alarm/env_car.sh
cd ~/iot_alarm
timeout 40 python3 -u move.py "$@"; echo "move exit $?"
timeout 10 ros2 topic pub --once /cmd_vel geometry_msgs/msg/Twist "{}" > /dev/null 2>&1
