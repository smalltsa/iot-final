"""Acts like a remote control that nobody lets go of: keeps commanding forward at 10 Hz for a fixed time,
also after the bridge says stop. Used to check that the bridge keeps the car stopped while the bumper is
held (or, in --stop-on near mode, while the front is too close). Runs on the Pi next to burger_bridge.py.

  python3 hold_test.py [speed m/s] [seconds] [max distance m]

Gives up early when: the distance limit is reached, /odom is lost, or the car is clearly pushing
(front closer than 0.16 m and the wheels turning for 2 s). Always sends zero speed at the end.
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

speed = float(sys.argv[1]) if len(sys.argv) > 1 else 0.10
seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 6.0
max_dist = float(sys.argv[3]) if len(sys.argv) > 3 else 0.6
assert 0 < speed <= 0.15 and 0 < seconds <= 12 and 0 < max_dist <= 1.0

rclpy.init()
n = Node("hold_test")
pub = n.create_publisher(Twist, "/cmd_vel", 10)
S = dict(x=None, y=None, v=0.0, odom_t=None, front=None, zeros=0, x0=None, y0=None, first_zero=None)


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
    if abs(m.linear.x) < 1e-6 and S.get("driving"):      # a zero while we drive = the bridge
        S["zeros"] += 1
        if S["first_zero"] is None:
            S["first_zero"] = (time.monotonic(), dist())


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
    log(f"start: forward {speed} m/s for {seconds} s no matter what, limit {max_dist} m, front {S['front']}")
    S["driving"] = True
    t0 = time.monotonic()
    push_since = None
    last_print = -1.0
    fwd = Twist()
    fwd.linear.x = speed
    while True:
        now = time.monotonic()
        t = now - t0
        if t >= seconds:
            reason = "time is up"
            break
        if dist() >= max_dist:
            reason = "distance limit"
            break
        if S["odom_t"] is None or now - S["odom_t"] > 1.0:
            reason = "odom lost"
            break
        if S["front"] is not None and S["front"] < 0.16 and S["v"] > speed * 0.5:
            push_since = push_since or now
            if now - push_since > 2.0:
                reason = "NOT HELD: front closer than 0.16 m and the wheels kept turning for 2 s"
                break
        else:
            push_since = None
        pub.publish(fwd)
        if t - last_print >= 0.5:
            last_print = t
            log(f"t {t:4.1f}s  moved {dist():.3f} m  wheel {S['v']:.3f} m/s  front {S['front']}  zeros from the bridge {S['zeros']}")
        spin(0.1)
    S["driving"] = False
    fz = S["first_zero"]
    after = f"{dist() - fz[1]:.3f} m in the {time.monotonic() - fz[0]:.1f} s after the bridge's first stop" if fz else "the bridge never sent a stop"
    log(f"STOP: {reason}  after {time.monotonic() - t0:.2f} s, moved {dist():.3f} m, front {S['front']}; {after}")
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
