"""Drive the car slowly forward until something stops it. Runs on the Pi next to burger_bridge.py.

  python3 drive_test.py [speed m/s] [max distance m] [max seconds]

Stops when: someone else sends a zero command on /cmd_vel (= the bridge's bumper stop), the wheels stop
turning although we command forward (stall), the distance or time limit is reached, or the front stays
closer than 0.16 m for 4 s with no stop from the bridge (wheels slipping against a wall, or the bridge died).
Always sends zero speed at the end.
"""
import math
import sys
import time

import rclpy
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import LaserScan

speed = float(sys.argv[1]) if len(sys.argv) > 1 else 0.05
max_dist = float(sys.argv[2]) if len(sys.argv) > 2 else 0.6
max_time = float(sys.argv[3]) if len(sys.argv) > 3 else 15.0
assert 0 < speed <= 0.22 and 0 < max_dist <= 1.5 and 0 < max_time <= 40

rclpy.init()
n = Node("drive_test")
pub = n.create_publisher(Twist, "/cmd_vel", 10)
S = dict(x=None, y=None, v=0.0, odom_t=None, front=None, zero_seen=None, x0=None, y0=None)


def on_odom(m):
    S["x"], S["y"] = m.pose.pose.position.x, m.pose.pose.position.y
    S["v"], S["odom_t"] = m.twist.twist.linear.x, time.monotonic()


def on_scan(m):
    best = None
    for i, r in enumerate(m.ranges):
        a = (m.angle_min + i * m.angle_increment + math.pi) % (2 * math.pi) - math.pi
        if abs(a) <= math.radians(20) and math.isfinite(r) and r >= m.range_min and r <= m.range_max:
            best = r if best is None or r < best else best
    S["front"] = best


def on_cmd(m):
    # our own messages have linear.x == speed; a zero while we are driving comes from the bridge
    if S.get("driving") and abs(m.linear.x) < 1e-6 and S["zero_seen"] is None:
        S["zero_seen"] = time.monotonic()


n.create_subscription(Odometry, "/odom", on_odom, qos_profile_sensor_data)
n.create_subscription(LaserScan, "/scan", on_scan, qos_profile_sensor_data)
n.create_subscription(Twist, "/cmd_vel", on_cmd, 10)


def log(msg):
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def spin(sec):
    end = time.monotonic() + sec
    while time.monotonic() < end:
        rclpy.spin_once(n, timeout_sec=0.02)


def dist():
    return math.hypot(S["x"] - S["x0"], S["y"] - S["y0"])


reason = "error"
try:
    spin(2.0)
    if S["x"] is None:
        raise SystemExit("no /odom: is bringup running?")
    S["x0"], S["y0"] = S["x"], S["y"]
    log(f"start: speed {speed} m/s, limit {max_dist} m / {max_time} s, front {S['front']}")
    S["driving"] = True
    t0 = time.monotonic()
    slow_since = close_since = None
    last_print = 0.0
    fwd = Twist()
    fwd.linear.x = speed
    while True:
        now = time.monotonic()
        t = now - t0
        if S["zero_seen"] is not None:
            reason = "bridge stop (bumper, or near in stop-on near mode)"
            break
        if S["front"] is not None and S["front"] < 0.16:     # 4 s = long enough for the bridge to report "blocked" (1.5 s rule) in three or more samples
            close_since = close_since or now
            if now - close_since > 4.0:
                reason = "front closer than 0.16 m for 4 s and no stop from the bridge"
                break
        else:
            close_since = None
        if dist() >= max_dist:
            reason = "distance limit"
            break
        if t >= max_time:
            reason = "time limit"
            break
        if S["odom_t"] is None or now - S["odom_t"] > 1.0:
            reason = "odom lost"
            break
        if t > 1.5 and S["v"] < speed * 0.3:
            slow_since = slow_since or now
            if now - slow_since > 1.5:
                reason = "stall (wheels not turning, no bumper signal)"
                break
        else:
            slow_since = None
        pub.publish(fwd)
        if t - last_print >= 0.5:
            last_print = t
            log(f"t {t:4.1f}s  moved {dist():.3f} m  wheel {S['v']:.3f} m/s  front {S['front']}")
        spin(0.1)
    S["driving"] = False
    log(f"STOP: {reason}  after {time.monotonic() - t0:.2f} s, moved {dist():.3f} m, front {S['front']}")
finally:
    S["driving"] = False
    z = Twist()
    for _ in range(15):
        pub.publish(z)
        spin(0.1)
    if S["x0"] is not None and S["x"] is not None:
        log(f"end: moved {dist():.3f} m, wheel {S['v']:.3f} m/s, front {S['front']}")
    n.destroy_node()
    rclpy.shutdown()
