"""DormLink：把小車警報接進 DormBot（LINE Bot）的 IoTtalk 裝置。給 DormBot 的程式 import 用，只需要這個檔案和 iot_device.py。

  CarEvent-O  收 [事件編號, 等級, 原因, 狀態]
              等級 2 被擋住、3 疑似碰撞、4 確定碰撞；原因是位元（1 前方太近、2 車身震動、4 沒有前進、8 觸板壓下、16 有照片）
              狀態 1 等待認領、2 現場按鈕已認領、3 LINE 已認領；事件編號 0 = 目前沒有事件
  CarReply-I  送 [事件編號, 種類]      種類 1 = Bot 收到了、2 = LINE 上有人說「我來處理」

放進 DormBot 的寫法：
    from dormlink import DormLink, event_text, photo_url, parse_claim
    link = DormLink("https://class.iottalk.tw", on_event=lambda ev: 推播(event_text(ev)), mac_file=".mac_dormlink")
    threading.Thread(target=link.start, daemon=True).start()     # 放背景：連不上 IoTtalk 時 Bot 其他功能照常
    # mac_file 一定要給：沒給的話每次重開都是新裝置，GUI 要重新綁定。要傳照片時用 photo_url(ev, 圖片網址開頭)
    # webhook 收到文字訊息時
    eid = parse_claim(text)
    if eid is not None:
        ok, 回覆文字 = link.claim(eid or None)

on_event 會在 DormLink 自己的執行緒裡被呼叫；同一個狀態只呼叫一次。LINE 的 token 和使用者 ID 不會經過 IoTtalk。

電腦上當 DormBot 的替身（不傳 LINE，通知印在螢幕上）：
    python dormlink.py --server http://127.0.0.1:9999 --fake-meter
    打「我來處理」或「我來處理 531042」= LINE 認領；打「餘額 80」= 假電表送一筆餘額（要加 --fake-meter）
"""
import argparse
import json
import re
import threading
import time
from pathlib import Path

from iot_device import IoTDevice, flat

HERE = Path(__file__).resolve().parent
LEVEL_NAME = ["正常", "快撞了", "被擋住", "疑似碰撞", "確定碰撞"]
FLAG_NAME = [(1, "前方太近"), (2, "車身震動"), (4, "沒有前進"), (8, "觸板壓下")]
HAS_PHOTO = 16
STATUS_NAME = {1: "等待認領", 2: "現場有人按了按鈕", 3: "已在 LINE 上認領"}


def event_text(ev):
    """事件 → 要傳到 LINE 的文字。"""
    level = max(0, min(4, ev["level"]))
    if ev["status"] == 1:
        why = "、".join(name for bit, name in FLAG_NAME if ev["flags"] & bit) or "—"
        return (f"小車警報 {ev['eid']}：等級 {level} {LEVEL_NAME[level]}\n原因：{why}\n"
                f"回覆「我來處理 {ev['eid']}」，或到現場按紅色按鈕")
    return f"小車警報 {ev['eid']}：{STATUS_NAME.get(ev['status'], '已處理')}，燈已熄"


def photo_url(ev, base):
    """有照片而且有公開網址開頭（控制台的 8000 port）時回傳圖片網址，否則 None。"""
    if base and ev["status"] == 1 and ev["flags"] & HAS_PHOTO:
        return f"{base.rstrip('/')}/photos/e/{ev['eid']}.jpg"
    return None


def parse_claim(text):
    """「我來處理」→ 0；「我來處理 531042」→ 531042；其他文字 → None。"""
    m = re.fullmatch(r"\s*我來處理\s*#?(\d{1,9})?\s*", text or "")
    return None if m is None else int(m.group(1) or 0)


class DormLink:
    def __init__(self, server, on_event=None, mac_file=None, claim_s=10.0, resend_s=1.0):
        self.dev = IoTDevice(server, "DormLink", ["CarEvent-O", "CarReply-I"], mac_file=mac_file)
        self.on_event = on_event or (lambda ev: None)
        self.claim_s, self.resend_s = claim_s, resend_s
        self.event = None           # 最新一筆事件 dict(eid, level, flags, status)
        self._claim = None          # [事件編號, 重送到什麼時候, 上次送的時間]
        self.lock = threading.Lock()
        self._stop = threading.Event()

    def start(self, tries=None):
        self.dev.register(tries=tries)
        try:
            self.dev.pull("CarEvent-O")      # 上一次留下的舊事件不算，免得 Bot 重開就再推播一次
        except Exception as e:
            print("[DormLink] 讀 CarEvent-O 失敗：", repr(e), flush=True)
        threading.Thread(target=self._loop, daemon=True).start()

    def stop(self):
        self._stop.set()
        self.dev.deregister()

    def _loop(self):
        while not self._stop.wait(0.2):
            try:
                self.step(time.time())
            except Exception as e:
                print("[DormLink] 錯誤：", repr(e), flush=True)
                time.sleep(1)

    def step(self, now):
        v = flat(self.dev.pull("CarEvent-O"))
        reply = fire = None
        with self.lock:
            if v and len(v) >= 4:
                eid, level, flags, status = [int(x) for x in v[:4]]
                if eid == 0:
                    self.event = self._claim = None
                else:
                    ev = dict(eid=eid, level=level, flags=flags, status=status)
                    if ev != self.event:
                        fire = dict(ev)
                    self.event = ev
                    if self._claim and (self._claim[0] != eid or status != 1):
                        self._claim = None      # 控制台已經知道有人處理了（或換了一筆事件）
                    reply = [eid, 2 if self._claim else 1]
            if reply is None and self._claim:
                if now > self._claim[1]:
                    self._claim = None
                elif now - self._claim[2] >= self.resend_s:      # 認領可能被別的資料蓋掉：重送到控制台回報為止
                    self._claim[2] = now
                    reply = [self._claim[0], 2]
        if reply:
            self.dev.push("CarReply-I", reply)
        if fire:
            self.on_event(fire)

    def claim(self, eid=None):
        """LINE 上有人說「我來處理」。回傳 (有沒有送出, 要回給使用者的文字)。"""
        with self.lock:
            ev = self.event
            if ev is None or ev["status"] != 1:
                return False, "目前沒有等待處理的小車警報"
            if eid and eid != ev["eid"]:
                return False, f"編號不對，目前等待處理的是 {ev['eid']}"
            eid = ev["eid"]
            now = time.time()
            self._claim = [eid, now + self.claim_s, now]
        try:
            self.dev.push("CarReply-I", [eid, 2])
        except Exception as e:                  # 這次沒送出去：step 會重送
            print("[DormLink] 認領沒送出去，會重送：", repr(e), flush=True)
        return True, f"收到，小車警報 {eid} 由你處理"


class FakeMeter:
    """電腦測試用的假電表（正式環境是第 7 組的 DormMeter）：送一筆和他們格式相同的餘額。"""

    def __init__(self, server, mac_file=None):
        self.dev = IoTDevice(server, "DormMeter", ["Balance-I", "Query-O"], mac_file=mac_file)

    def start(self, tries=None):
        self.dev.register(tries=tries)

    def send(self, balance, room="D203"):
        msg = dict(type="query", req="test", room=room, ok=True, balance=float(balance), time=time.strftime("%Y-%m-%d %H:%M:%S"))
        self.dev.push("Balance-I", [json.dumps(msg, ensure_ascii=False)])

    def stop(self):
        self.dev.deregister()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://127.0.0.1:9999")
    ap.add_argument("--photo-base", default="http://127.0.0.1:8000", help="控制台的網址開頭，用來組照片網址")
    ap.add_argument("--fake-meter", action="store_true", help="同時當假電表：打「餘額 80」送一筆餘額")
    a = ap.parse_args()

    def show(ev):
        print("\n[LINE 推播（替身，沒有真的送）]\n" + event_text(ev), flush=True)
        if photo_url(ev, a.photo_base):
            print("照片：" + photo_url(ev, a.photo_base), flush=True)

    link = DormLink(a.server, show, HERE / ".mac_dormlink")
    link.start()
    meter = None
    if a.fake_meter:
        meter = FakeMeter(a.server, HERE / ".mac_fakemeter")
        meter.start()
    print("DormBot 替身啟動。打「我來處理」= LINE 認領" + ("；打「餘額 80」= 假電表送餘額" if meter else "") + "。Ctrl+C 結束。", flush=True)
    try:
        while True:
            text = input().strip()
            eid = parse_claim(text)
            m = re.fullmatch(r"餘額\s*(-?\d+(?:\.\d+)?)", text)
            if eid is not None:
                print("[LINE 回覆] " + link.claim(eid or None)[1], flush=True)
            elif m and meter:
                meter.send(float(m.group(1)))
                print(f"假電表送出餘額 {m.group(1)} 元", flush=True)
            elif text:
                print("看不懂。可以打：我來處理、我來處理 531042" + ("、餘額 80" if meter else ""), flush=True)
    except (KeyboardInterrupt, EOFError):
        link.stop()
        if meter:
            meter.stop()


if __name__ == "__main__":
    main()
