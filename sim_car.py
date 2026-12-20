"""電腦上的假小車：產生和真車一樣的感測資料，經過同一份 evidence.py，送到 IoTtalk 的 Burger.Evidence-I。
用來在沒有車的時候把整條路打通（IoTtalk → 儀表板 → LINE → 警報站）。

用法：
  python sim_car.py --server http://127.0.0.1:9999                 互動：打情境名稱再按 Enter
  python sim_car.py --server http://127.0.0.1:9999 --script demo   自動照 Demo 流程跑一次
情境：normal 正常行駛、near 靠近箱子、blocked 輪子被擋住、knock 敲車身、crash 撞上泡棉板、stop 停車
"""
import argparse
import io
import math
import random
import time
from pathlib import Path

import requests

from evidence import EvidenceBuilder, to_evidence
from iot_device import IoTDevice

HERE = Path(__file__).resolve().parent

# 情境 → (速度指令, 輪速, 前方距離 m, 觸板)
# near 的距離要在 push_m (0.20) 和 near_m (0.25) 之間：小於 0.20 又一直下前進指令，1.5 秒後會被判成「被擋住」（2 級）
SCENES = dict(normal=(0.10, 0.10, 1.50, False), near=(0.10, 0.10, 0.22, False), blocked=(0.10, 0.00, 1.50, False),
              knock=(0.00, 0.00, 1.50, False), crash=(0.10, 0.00, 0.15, True), stop=(0.00, 0.00, 1.50, False))
DEMO = [("normal", 3), ("near", 3), ("normal", 2), ("blocked", 3), ("stop", 2), ("knock", 1.5), ("stop", 2), ("normal", 2), ("crash", 3), ("stop", 4)]


class SimCar:
    def __init__(self, server, desk_url=None, push_s=0.5, mac_file=None, seed=0, photo_key=None):
        self.photo_key = photo_key
        self.dev = IoTDevice(server, "Burger", ["Evidence-I"], mac_file=mac_file)
        self.b = EvidenceBuilder()
        self.desk_url = desk_url
        self.push_s = push_s
        self.session = int(time.time()) % 100000
        self.seq = 0
        self.rng = random.Random(seed)
        self.scene = "stop"
        self.t = 0.0                 # 模擬時間（秒）
        self._next_push = 0.0
        self._spike = False
        self.sent = []

    def start(self, tries=None):
        self.dev.register(tries=tries)

    def stop(self):
        self.dev.deregister()

    def set_scene(self, name):
        if name not in SCENES:
            raise ValueError(f"沒有這個情境：{name}")
        was = self.scene
        self.scene = name
        if name == "knock":
            self._spike = True
        if name == "crash" and was != "crash":
            self._spike = True
            self.send_photo()

    def tick(self, dt=0.1):
        """前進 dt 秒：餵一次 LiDAR、IMU、速度；到時間就送一筆 Evidence。"""
        cmd, odom, front, contact = SCENES[self.scene]
        self.t += dt
        n = 360
        ranges = [front if min(i, n - i) <= 20 else 2.0 for i in range(n)]      # 角度 0 = 正前方
        self.b.update_scan(ranges, 0.0, 2 * math.pi / n, range_min=0.12)
        ax = self.rng.gauss(0, 0.15) + (12.0 if self._spike else 0.0)
        self._spike = False
        self.b.update_imu(ax, self.rng.gauss(0, 0.15))
        self.b.update_cmd(cmd, self.t)
        self.b.update_odom(odom, self.t)
        self.b.update_contact(contact)
        if self.t >= self._next_push:
            self._next_push = self.t + self.push_s
            self.seq += 1
            ev = to_evidence(self.session, self.seq, self.b.snapshot(self.t))
            try:
                self.dev.push("Evidence-I", ev)
            except Exception as e:           # 網路斷一下：印出來，下一筆照常送
                print("Evidence 沒送出去：", repr(e), flush=True)
            self.sent.append(ev)
            return ev
        return None

    def run_scene(self, name, seconds, realtime=True, dt=0.1):
        self.set_scene(name)
        for _ in range(int(round(seconds / dt))):
            ev = self.tick(dt)
            if ev and realtime:
                print(f"  {name:8s} Evidence {ev}", flush=True)
            if realtime:
                time.sleep(dt)

    def send_photo(self):
        """假照片（真車是 C270 拍的）。沒有設定控制台網址就不送。"""
        if not self.desk_url:
            return
        try:
            from PIL import Image, ImageDraw
            im = Image.new("RGB", (640, 360), (70, 80, 95))
            ImageDraw.Draw(im).text((20, 20), f"SIM PHOTO  session {self.session}  seq {self.seq}", fill=(255, 255, 255))
            buf = io.BytesIO(); im.save(buf, "JPEG"); data = buf.getvalue()
        except ImportError:
            print("沒有安裝 Pillow，模擬照片不送（pip install pillow）", flush=True)
            return
        try:
            requests.post(self.desk_url.rstrip("/") + "/photo", data=data, timeout=5,
                          headers={"Content-Type": "image/jpeg", "X-Photo-Key": self.photo_key or ""})
        except requests.RequestException as e:
            print("照片沒送出去：", repr(e), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://127.0.0.1:9999")
    ap.add_argument("--desk", default="http://127.0.0.1:8000", help="控制台網址（傳照片用）")
    ap.add_argument("--script", choices=["demo"])
    ap.add_argument("--photo-key", default=None, help="控制台 config.json 有設 photo_key 時要給")
    a = ap.parse_args()
    car = SimCar(a.server, a.desk, mac_file=HERE / ".mac_simcar", photo_key=a.photo_key)
    car.start()
    try:
        if a.script == "demo":
            for name, sec in DEMO:
                print(f"[情境] {name}（{sec} 秒）", flush=True)
                car.run_scene(name, sec)
        else:
            print("輸入情境名稱再按 Enter：" + " / ".join(SCENES) + "（Ctrl+C 結束）", flush=True)
            import threading
            def keys():
                while True:
                    s = input().strip()
                    if s in SCENES:
                        car.set_scene(s); print("→", s, flush=True)
                    elif s:
                        print("沒有這個情境", flush=True)
            threading.Thread(target=keys, daemon=True).start()
            while True:
                car.tick(0.1)
                time.sleep(0.1)
    except KeyboardInterrupt:
        pass
    finally:
        car.stop()


if __name__ == "__main__":
    main()
