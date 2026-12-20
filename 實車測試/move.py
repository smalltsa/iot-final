"""Small careful moves on the Pi (bringup running).  python3 move.py back <m> | turn <deg, + = left> | look
'look' prints the LiDAR distance in 12 directions (0 = straight ahead, 90 = left). Always ends with zero speed."""
import math
import sys
import time

import rclpy
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import LaserScan

mode = sys.argv[1]
val = float(sys.argv[2]) if len(sys.argv) > 2 else 0.0
rclpy.init()
n = Node("move_small")
pub = n.create_publisher(Twist, "/cmd_vel", 10)
S = dict(x=None, y=None, yaw=None, t=None, scan=None)


def on_odom(m):
    q = m.pose.pose.orientation
    S["x"], S["y"] = m.pose.pose.position.x, m.pose.pose.position.y
    S["yaw"] = math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))
    S["t"] = time.monotonic()


n.create_subscription(Odometry, "/odom", on_odom, qos_profile_sensor_data)
n.create_subscription(LaserScan, "/scan", lambda m: S.update(scan=m), qos_profile_sensor_data)


def spin(sec):
    end = time.monotonic() + sec
    while time.monotonic() < end:
        rclpy.spin_once(n, timeout_sec=0.02)


def sector(c, w=10):
    m = S["scan"]
    if m is None:
        return None
    v = []
    for i, r in enumerate(m.ranges):
        a = math.degrees(m.angle_min + i * m.angle_increment) % 360
        d = min(abs(a - c % 360), 360 - abs(a - c % 360))
        if d <= w and math.isfinite(r) and m.range_min <= r <= m.range_max:
            v.append(r)
    return round(min(v), 2) if v else None


def look():
    print("lidar (deg: nearest m): " + "  ".join(f"{c}:{sector(c)}" for c in range(0, 360, 30)), flush=True)


try:
    spin(2.0)
    if S["x"] is None:
        raise SystemExit("no /odom")
    look()
    t0 = time.monotonic()
    if mode == "back":
        assert 0 < val <= 0.6
        x0, y0 = S["x"], S["y"]
        tw = Twist(); tw.linear.x = -0.05
        while math.hypot(S["x"] - x0, S["y"] - y0) < val and time.monotonic() - t0 < val / 0.05 + 4:
            rear = sector(180, 25)
            if rear is not None and rear < 0.25:
                print("stop: something close behind", rear, flush=True); break
            if time.monotonic() - S["t"] > 1.0:
                print("stop: odom lost", flush=True); break
            pub.publish(tw); spin(0.1)
        print(f"backed {math.hypot(S['x'] - x0, S['y'] - y0):.3f} m", flush=True)
    elif mode == "turn":
        assert 0 < abs(val) <= 180
        target, done, last = math.radians(abs(val)), 0.0, S["yaw"]
        tw = Twist(); tw.angular.z = 0.4 if val > 0 else -0.4
        while done < target - 0.03 and time.monotonic() - t0 < target / 0.4 + 5:
            d = (S["yaw"] - last + math.pi) % (2 * math.pi) - math.pi
            done += abs(d); last = S["yaw"]
            if time.monotonic() - S["t"] > 1.0:
                print("stop: odom lost", flush=True); break
            pub.publish(tw); spin(0.05)
        print(f"turned {math.degrees(done):.0f} deg", flush=True)
finally:
    z = Twist()
    for _ in range(12):
        pub.publish(z); spin(0.1)
    spin(0.6)
    look()
    n.destroy_node()
    rclpy.shutdown()
