source ~/iot_alarm/env_car.sh
pkill -INT -f "[d]rive_test.py|[h]old_test.py|[m]ove.py" && sleep 3   # a driver is still running: let it end first (it sends zero speed when it ends)
pkill -f "[s]w_log.py"; pkill -INT -f "[b]urger_bridge.py"
for i in $(seq 10); do pgrep -f "[b]urger_bridge.py" > /dev/null || break; sleep 1; done
pkill -KILL -f "[b]urger_bridge.py" 2>/dev/null; sleep 1
[ "$1" = stop ] && { echo bridge stopped; exit 0; }
# usage: pi_bridge.sh [contact|near|stop] [server] [desk]
#   server: default = the laptop's stand-in IoTtalk; "real" = https://class.iottalk.tw
#   desk:   the laptop's control desk (photos go there); default http://DESK_IP:8000
SERVER=${2:-http://DESK_IP:9999}; [ "$SERVER" = real ] && SERVER=https://class.iottalk.tw
DESK=${3:-http://DESK_IP:8000}
cd ~/iot_alarm; : > bridge.log
echo "server $SERVER   desk $DESK"
setsid nohup python3 -u burger_bridge.py --server $SERVER --desk $DESK --camera 0 --bumper-pin 23 24 --stop-on ${1:-contact} --verbose >> bridge.log 2>&1 < /dev/null &
sleep 12
pgrep -af "[b]urger_bridge.py" | grep -o "stop-on [a-z]*" || echo "BRIDGE NOT RUNNING"
grep -vE "Evidence" bridge.log | cut -c1-200 | head -8; tail -n 2 bridge.log | cut -c1-170
