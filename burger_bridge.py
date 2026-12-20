"""小車上的橋接程式（跑在 TurtleBot3 的樹莓派，ROS 2 Humble）：ROS topic → evidence.py → IoTtalk 的 Burger.Evidence-I。

  /scan (LaserScan)  /imu (Imu)  /cmd_vel (Twist)  /odom (Odometry)  + 車頭觸板（GPIO 微動開關）
  每 0.5 秒送一筆 Evidence-I；HTTP 在另一條執行緒送，不卡 ROS 的 callback。
  觸板壓下時：把相機最新的一張照片傳給控制台（--camera、--desk），並且（預設）讓車子停 1.5 秒。

12/19 第一次在真車上跑過（撞紙箱：碰到就停、等級 4、照片都有），結果和還沒解決的問題看 README「12/19 實車測試」。
用法（先 source ROS 2，並開著 turtlebot3_bringup）：
  python3 burger_bridge.py --server https://class.iottalk.tw --desk http://<筆電IP>:8000 --camera 0 --bumper-pin 23
"""
import argparse
import threading
import time
from collections import deque
from pathlib import Path

import rclpy
import requests
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Imu, LaserScan

from evidence import EvidenceBuilder, Resend, merge_evidence, to_evidence
from iot_device import IoTDevice

HERE = Path(__file__).resolve().parent


class Camera:
    """一直抓相機畫面，隨時拿得到最新的一張 JPEG（撞到的當下就能送，不用等相機開啟）。
    另外每 0.2 秒留一張、留最近 3 秒：撞到時相機已經貼在障礙物上，畫面是糊的（12/19 實車測到），
    所以可以改拿「幾秒前」的那一張。"""

    KEEP_S, EVERY_S = 3.0, 0.2

    def __init__(self, index):
        import cv2
        self.cv2, self.index = cv2, index
        self.frame, self.lock = None, threading.Lock()
        self.hist = deque()                  # (時間, 畫面)，舊的在前
        self._open()
        threading.Thread(target=self._loop, daemon=True).start()

    def _open(self):
        cv2 = self.cv2
        self.cap = cv2.VideoCapture(self.index)
        self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))     # C270：MJPG 才有 30 fps
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)

    def _loop(self):
        bad_since = None
        while True:
            ok, frame = self.cap.read()
            now = time.monotonic()
            if not ok:                       # 開不起來（別的程式還佔著相機）或線鬆了：過 2 秒重開一次，不要一直壞到重啟
                bad_since = bad_since or now
                if now - bad_since > 2.0:
                    self.cap.release()
                    self._open()
                    bad_since = None
            else:
                bad_since = None
            if ok:
                with self.lock:
                    self.frame = frame
                    if not self.hist or now - self.hist[-1][0] >= self.EVERY_S:
                        self.hist.append((now, frame))
                    while self.hist and now - self.hist[0][0] > self.KEEP_S:
                        self.hist.popleft()
            else:
                with self.lock:
                    self.frame = None        # 相機斷了就不要再送舊畫面
                    self.hist.clear()
                time.sleep(0.2)

    def jpeg(self, before=0.0):
        """before = 要幾秒前的畫面（0 = 最新）。沒有那麼舊的就拿手上最舊的一張。"""
        with self.lock:
            frame = self.frame
            if frame is not None and before > 0 and self.hist:
                limit = time.monotonic() - before
                older = [f for t, f in self.hist if t <= limit]
                frame = older[-1] if older else self.hist[0][1]
        if frame is None:
            return None
        ok, buf = self.cv2.imencode(".jpg", frame, [self.cv2.IMWRITE_JPEG_QUALITY, 85])
        return buf.tobytes() if ok else None


class Bridge(Node):
    def __init__(self, a):
        super().__init__("iottalk_bridge")
        self.a = a
        self.b = EvidenceBuilder()
        self.lock = threading.Lock()
        self.session = int(time.time()) % 100000
        self.seq = 0
        self.pending, self.out_lock, self.out_event = None, threading.Lock(), threading.Event()
        self.stop_until = 0.0
        self.last_photo_t = float("-inf")
        self.bumpers = []
        self.resend = Resend(self.b.cfg["hold_s"])      # 斷線後補送的碰撞，要多送幾筆（用 out_lock 保護）
        # 註冊在 sender 執行緒做：網路不通時，下面的訂閱、觸板和本機停車還是要先啟動
        self.dev = IoTDevice(a.server, "Burger", ["Evidence-I"], mac_file=HERE / ".mac_burger")
        self.camera = Camera(a.camera) if a.camera is not None else None

        self.create_subscription(LaserScan, "/scan", self.on_scan, qos_profile_sensor_data)
        self.create_subscription(Imu, "/imu", self.on_imu, qos_profile_sensor_data)
        self.create_subscription(Twist, "/cmd_vel", self.on_cmd, 10)
        self.create_subscription(Odometry, "/odom", self.on_odom, qos_profile_sensor_data)
        self.cmd_pub = self.create_publisher(Twist, "/cmd_vel", 10)
        self.create_timer(a.period, self.on_timer)
        self.create_timer(0.05, self.on_stop_timer)
        threading.Thread(target=self.sender, daemon=True).start()

        if a.bumper_pin is not None:
            # 微動開關：一腳接 GPIO、一腳接 GND。碰撞開關模組（VCC 接 3.3V）：OUT 接 GPIO，撞到 = 低電位，邏輯相同。
            from gpiozero import Button
            self.bumpers = [Button(p, pull_up=True, bounce_time=0.02) for p in a.bumper_pin]
            for p, b in zip(a.bumper_pin, self.bumpers):     # 左右各一個：任何一個壓著就算碰到
                b.when_pressed = lambda p=p: self.on_contact(True, p)
                b.when_released = lambda: self.on_contact(any(x.is_pressed for x in self.bumpers))
            if any(b.is_pressed for b in self.bumpers):      # 啟動時就壓著（車還頂在障礙物上）：不會有「壓下」那一下，自己先記
                self.b.update_contact(True)
                self.get_logger().info("啟動時觸板已經壓著")
        self.get_logger().info(f"橋接啟動：session {self.session}，IoTtalk {a.server}")

    # ---- ROS callbacks（只做很快的事）----
    def on_scan(self, m):
        with self.lock:
            self.b.update_scan(m.ranges, m.angle_min, m.angle_increment, m.range_min, m.range_max)
            near_now = self.b.front_min is not None and self.b.front_min < self.b.cfg["near_m"]
            forward = self.b.cmd_v > 0
        if self.a.stop_on == "near" and near_now and forward:
            self.begin_stop()       # 鎖已經放掉了才呼叫（begin_stop 自己會拿鎖）

    def on_imu(self, m):
        with self.lock:
            self.b.update_imu(m.linear_acceleration.x, m.linear_acceleration.y)

    def blocked_ahead(self):
        """前面還擋著嗎：觸板還壓著；「靠近就停」模式再加上前方還在太近的範圍內。"""
        if self.a.stop_on == "off":
            return False
        if any(b.is_pressed for b in self.bumpers):
            return True
        return self.a.stop_on == "near" and self.b.front_min is not None and self.b.front_min < self.b.cfg["near_m"]

    def on_cmd(self, m):
        forward = m.linear.x > 0
        with self.lock:         # 檢查和寫入要在同一把鎖裡，不然觸板那條執行緒剛設好停車，這裡又把前進速度寫回去
            now = time.monotonic()
            if forward and self.blocked_ahead():
                # 前面還擋著又有人下前進指令（遙控會一直送）：繼續停，不然 1.5 秒一過又往障礙物推（12/20 Codex 審查）。
                # 只擋前進：改下倒車或原地轉，最多 0.5 秒後就放行。
                self.stop_until = max(self.stop_until, now + 0.5)
            stopped = now < self.stop_until
            if not stopped:     # 停車期間 /cmd_vel 上是我們自己送的 0（或被我們蓋掉的遙控指令），實際指令就是 0
                self.b.update_cmd(m.linear.x, now)
        if stopped and forward:
            self.cmd_pub.publish(Twist())       # 馬上再送一個 0 蓋掉，不等下一次 0.05 秒的定時

    def begin_stop(self, seconds=1.5):
        with self.lock:
            now = time.monotonic()
            self.stop_until = now + seconds
            self.b.update_cmd(0.0, now)

    def on_odom(self, m):
        with self.lock:
            self.b.update_odom(m.twist.twist.linear.x, time.monotonic())

    def on_contact(self, pressed, pin=None):
        """pin 有給 = 那一顆剛壓下；沒給 = 有一顆放開了（pressed = 另一顆是不是還壓著）。"""
        with self.lock:
            self.b.update_contact(pressed)
        if pin is not None:                  # 只有「剛壓下」才停車、拍照；放開一顆、另一顆還壓著不算又撞一次
            self.get_logger().info(f"觸板 GPIO{pin} 壓下")      # 12/19 實車：左 = GPIO23、右 = GPIO24
            if self.a.stop_on in ("contact", "near"):
                self.begin_stop()
            now = time.monotonic()           # 左右兩顆幾乎同時壓到、或壓片彈一下：3 秒內只送一張照片（12/19 實車一次撞擊送了兩張）
            with self.lock:
                send = now - self.last_photo_t > 3.0
                if send:
                    self.last_photo_t = now
            if send:
                threading.Thread(target=self.send_photo, daemon=True).start()

    def on_stop_timer(self):
        """本機停車：不靠網路。停車期間每 0.05 秒送一次速度 0，蓋掉遙控的指令。
        只是 demo 用的保護：遙控和這裡同時往 /cmd_vel 送，沒有真正的仲裁，不要當成安全機制。"""
        if time.monotonic() < self.stop_until:
            self.cmd_pub.publish(Twist())

    def on_timer(self):
        with self.lock:
            snap = self.b.snapshot(time.monotonic())
        self.seq += 1
        if self.seq == 8 and self.camera is not None:       # 啟動約 4 秒後講一次相機有沒有畫面，不用等到撞了才知道
            self.get_logger().info("相機：有畫面" if self.camera.frame is not None else "相機：還沒有畫面（會一直重試）")
        ev = to_evidence(self.session, self.seq, snap)
        with self.out_lock:                  # 上一筆還沒送出去：只送最新的，但碰撞類的 1 要留著
            ev = self.resend.apply(ev, time.monotonic())
            self.pending = merge_evidence(self.pending, ev) if self.pending else ev
        self.out_event.set()
        if self.a.verbose or any(ev[3:]):
            self.get_logger().info(f"Evidence {ev} 前方 {snap['front_min']} m 震動 {snap['acc_peak']}")

    # ---- 其他執行緒 ----
    def sender(self):
        self.dev.register()                  # 連不上會一直重試
        self.get_logger().info(f"IoTtalk 註冊完成：{self.dev.profile.get('d_name')}")
        late = False                         # 上一筆送失敗過（斷線）
        while True:
            self.out_event.wait()
            self.out_event.clear()
            with self.out_lock:
                ev, self.pending = self.pending, None
            if ev is None:
                continue
            try:
                if not self.dev.push("Evidence-I", ev):      # IoTtalk 專案暫停中（SUSPEND）：這筆不補送，恢復後送新的
                    self.get_logger().warning("IoTtalk 專案暫停中，Evidence 沒有送", throttle_duration_sec=5.0)
                elif late:                   # 斷線後補送成功：只有這一筆帶著碰撞的話，控制台可能剛好沒讀到，所以再多帶幾筆
                    with self.out_lock:
                        self.resend.delivered_late(ev, time.monotonic())
                    self.get_logger().info(f"連線恢復，補送 {ev}")
                late = False
            except Exception as e:
                late = True
                self.get_logger().warning(f"送 IoTtalk 失敗：{e!r}")
                with self.out_lock:          # 沒送成功：放回去，和之後的新資料合併
                    self.pending = merge_evidence(ev, self.pending) if self.pending else ev
                time.sleep(1)
                self.out_event.set()

    def send_photo(self):
        if self.camera is None or not self.a.desk:
            return
        data = self.camera.jpeg(self.a.photo_before)
        if data is None:
            self.get_logger().warning("相機還沒有畫面")
            return
        try:
            r = requests.post(self.a.desk.rstrip("/") + "/photo", data=data, timeout=5,
                              headers={"Content-Type": "image/jpeg", "X-Photo-Key": self.a.photo_key or ""})
            if r.status_code != 200:         # 例如控制台設了 photo_key、這裡沒給 --photo-key：403，不講的話照片就默默不見
                self.get_logger().warning(f"照片被控制台退回：{r.status_code} {r.text[:80]}")
        except requests.RequestException as e:
            self.get_logger().warning(f"照片沒送出去：{e!r}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="https://class.iottalk.tw")
    ap.add_argument("--desk", default=None, help="控制台網址，例如 http://192.168.1.10:8000（傳照片用）")
    ap.add_argument("--camera", type=int, default=None, help="相機編號（C270 通常是 0）；不給就不拍照")
    ap.add_argument("--bumper-pin", type=int, nargs="+", default=None,
                    help="觸板的 GPIO 編號（BCM），可以給多個，例如 --bumper-pin 23 24；不給就沒有觸板")
    ap.add_argument("--stop-on", choices=["contact", "near", "off"], default="contact",
                    help="什麼時候自己停車：contact 觸板壓下（預設）、near 前方太近、off 不停")
    ap.add_argument("--period", type=float, default=0.5, help="幾秒送一筆 Evidence")
    ap.add_argument("--photo-key", default=None, help="控制台 config.json 有設 photo_key 時要給")
    ap.add_argument("--photo-before", type=float, default=1.0,
                    help="撞到時送幾秒前的畫面（預設 1 秒；撞到的當下相機貼著障礙物，畫面是糊的）。0 = 送最新的")
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()
    if a.stop_on == "contact" and a.bumper_pin is None:
        ap.error("沒有給 --bumper-pin：這樣碰到東西也不會停車。接了觸板就加 --bumper-pin <GPIO 編號>；"
                 "確定不要自動停車（例如輪子離地測試）就加 --stop-on off")
    rclpy.init()
    node = Bridge(a)
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.dev.deregister()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
