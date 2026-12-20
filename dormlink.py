"""DormLink：把小車警報接進 DormBot（LINE Bot）的 IoTtalk 裝置。給 DormBot 的程式 import 用，只需要這個檔案和 iot_device.py。

  CarEvent-O  收 [事件編號, 等級, 原因, 狀態]
              等級 2 被擋住、3 疑似碰撞、4 確定碰撞；原因是位元（1 前方太近、2 車身震動、4 沒有前進、8 觸板壓下、16 有照片）
              狀態 1 等待認領、2 現場按鈕已認領、3 LINE 已認領；事件編號 0 = 目前沒有事件
  CarReply-I  送 [事件編號, 種類]      種類 1 = Bot 收到了、2 = LINE 上有人說要處理
  PowerUse-I  送 [餘額, 過去 7 天平均一天用多少]   警報站的電費燈：剩不到 7 天份就閃，剩不到一半恆亮

放進 DormBot 的寫法：
    from dormlink import DormLink, event_text, photo_url, parse_claim
    link = DormLink("https://class.iottalk.tw", on_event=lambda ev: 推播(event_text(ev)), mac_file=".mac_dormlink")
    threading.Thread(target=link.start, daemon=True).start()     # 放背景：連不上 IoTtalk 時 Bot 其他功能照常
    # mac_file 一定要給：沒給的話每次重開都是新裝置，GUI 要重新綁定。要傳照片時用 photo_url(ev, 圖片網址開頭)
    # webhook 收到文字訊息時
    eid = parse_claim(text)
    if eid is not None:
        ok, 回覆文字 = link.claim(eid or None)
    # 每次拿到新的餘額時；過去紀錄 = [(時間, 餘額), ...]，從 Bot 的資料庫拿最近 7 天
    提醒 = link.power(餘額, 過去紀錄)
    if 提醒:
        推播(提醒)                      # 「電費剩 135 元，最近平均一天用 20 元，大約還能用 6 天，記得加值」

on_event 會在 DormLink 自己的執行緒裡被呼叫；同一個狀態只呼叫一次。LINE 的 token 和使用者 ID 不會經過 IoTtalk。

電腦上當 DormBot 的替身（不傳 LINE，通知印在螢幕上）：
    python dormlink.py --server http://127.0.0.1:9999
    打「處理」或「處理 531042」= LINE 認領；打「餘額 130」= 電表送來一筆餘額；打「每天 20」= 改假的每天用量
"""
import argparse
import math
import re
import threading
import time
from datetime import date, datetime
from pathlib import Path

from iot_device import IoTDevice, flat

HERE = Path(__file__).resolve().parent
LEVEL_NAME = ["正常", "快撞了", "被擋住", "疑似碰撞", "確定碰撞"]
FLAG_NAME = [(1, "前方太近"), (2, "車身震動"), (4, "沒有前進"), (8, "觸板壓下")]
HAS_PHOTO = 16
DAYS = 7                    # 剩不到幾天份就提醒；和 wiring.py 的 GUI_ODF_POWER 相同
STATUS_NAME = {1: "等待認領", 2: "現場有人按了按鈕", 3: "已在 LINE 上認領"}


def event_text(ev):
    """事件 → 要傳到 LINE 的文字。"""
    level = max(0, min(4, ev["level"]))
    if ev["status"] == 1:
        why = "、".join(name for bit, name in FLAG_NAME if ev["flags"] & bit) or "—"
        return (f"小車警報 {ev['eid']}：等級 {level} {LEVEL_NAME[level]}\n原因：{why}\n"
                "回覆「處理」，或到現場按紅色按鈕")
    return f"小車警報 {ev['eid']}：{STATUS_NAME.get(ev['status'], '已處理')}，燈已熄"


def photo_url(ev, base):
    """有照片而且有公開網址開頭（控制台的 8000 port）時回傳圖片網址，否則 None。"""
    if base and ev["status"] == 1 and ev["flags"] & HAS_PHOTO:
        return f"{base.rstrip('/')}/photos/e/{ev['eid']}.jpg"
    return None


def parse_claim(text):
    """訊息裡有「處理」就算認領：「處理」「我來處理」→ 0；後面帶編號「處理 531042」→ 531042；其他文字 → None。
    「沒空處理」「不要處理」「有人處理了嗎？」這種不算，不然一句問話就把警報燈關掉。"""
    text = (text or "").replace("处", "處")
    if "處理" not in text or re.search(r"[不沒別無誰怎][^我，,。！!\s]{0,4}處理|不是我|如何處理|處理(不|費|了?沒|.*[嗎嘛?？])", text):
        return None
    m = re.search(r"處理\D{0,3}(\d{6})(?!\d)", text)         # 事件編號都是 6 位數，「處理，10 分鐘後到」不會被當成編號
    return int(m.group(1)) if m else 0


def _seconds(t):
    """時間可以是 datetime、date、秒數（毫秒也可以），或 "2026-12-20 14:00:00" 這種文字。"""
    if isinstance(t, (str, date)) and not isinstance(t, datetime):
        t = datetime.fromisoformat(str(t).strip().replace("/", "-"))
    t = t.timestamp() if isinstance(t, datetime) else float(t)
    return t / 1000 if t > 1e11 else t


def daily_use(rows, days=DAYS):
    """過去 days 天平均一天用多少錢。rows = [(時間, 餘額), ...]，順序不拘。
    餘額變多的那一段是儲值，看不出用了多少，整段不算。能用的紀錄不到一天回傳 0（白天晚上差很多，還不能算平均）。"""
    r = sorted(((_seconds(t), float(b)) for t, b in rows if b is not None), key=lambda x: x[0])
    r = [x for x in r if x[0] >= r[-1][0] - days * 86400 - 1]
    parts = [(b[0] - a[0], a[1] - b[1]) for a, b in zip(r, r[1:]) if b[1] <= a[1]]      # (過了幾秒, 用了多少錢)
    span = sum(t for t, _ in parts) / 86400
    return round(sum(used for _, used in parts) / span, 2) if span >= 1 else 0.0


def power_level(balance, daily):
    """0 夠用、1 剩不到 DAYS 天份、2 剩不到一半。和 IoTtalk 上的函式同一個規則（燈看那邊，LINE 文字看這邊）。"""
    full = DAYS * daily if daily > 0 else 100
    return 2 if balance < full / 2 else 1 if balance <= full else 0


def power_text(balance, daily):
    s = f"電費剩 {balance:g} 元"
    if daily > 0:
        s += f"，最近平均一天用 {daily:g} 元，大約還能用 {max(0, int(balance / daily))} 天"
    return s + ("，請快加值！" if power_level(balance, daily) == 2 else "，記得加值")


class DormLink:
    def __init__(self, server, on_event=None, mac_file=None, claim_s=10.0, resend_s=1.0, power_resend_s=30.0):
        self.dev = IoTDevice(server, "DormLink", ["CarEvent-O", "CarReply-I", "PowerUse-I"], mac_file=mac_file)
        self.on_event = on_event or (lambda ev: None)
        self.claim_s, self.resend_s = claim_s, resend_s
        self.event = None           # 最新一筆事件 dict(eid, level, flags, status)
        self._claim = None          # [事件編號, 重送到什麼時候, 上次送的時間]
        self._todo = None           # 還沒推播成功的事件 [事件, 還能試幾次, 下次什麼時候試]
        self.power_resend_s = power_resend_s
        self._power, self._power_sent_t = None, float("-inf")       # [餘額, 一天用多少]、上次送的時間
        self._power_level = 0       # 上一次的電費等級（變嚴重才回傳提醒文字）
        self.lock = threading.Lock()
        self._stop = threading.Event()

    def start(self, tries=None):
        self.dev.register(tries=tries)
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
                    # 等待認領的一定推播（Bot 重開時警報還沒處理也會再推一次：多一則比漏掉好）；
                    # 「已處理」只有這次開著的時候推播過那一筆才說，免得 Bot 一開就講上次的事
                    if ev != self.event and (status == 1 or self.event and self.event["eid"] == eid):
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
        if fire:
            self._todo = [fire, 3, now]
        if reply:
            try:
                self.dev.push("CarReply-I", reply)
            except Exception as e:          # 回覆送不出去，不能讓推播跟著漏掉
                print("[DormLink] 回覆沒送出去：", repr(e), flush=True)
        if self._todo and now >= self._todo[2]:
            todo, self._todo = self._todo, None
            try:
                self.on_event(todo[0])
            except Exception as e:          # 推播失敗（網路斷一下）：隔 2 秒再試，最多 3 次
                print("[DormLink] 推播失敗：", repr(e), flush=True)
                if todo[1] > 1:
                    self._todo = [todo[0], todo[1] - 1, now + 2]
        with self.lock:
            power = self._power if now - self._power_sent_t >= self.power_resend_s else None
        if power:                           # 定時重送：警報站晚開、GUI 重新綁定之後燈也會對
            try:
                sent_t = now if self.dev.push("PowerUse-I", power) else None
            except Exception as e:          # 電費送不出去不能拖慢小車警報：5 秒後再試
                print("[DormLink] 電費沒送出去，會重送：", repr(e), flush=True)
                sent_t = now - self.power_resend_s + 5
            with self.lock:
                if sent_t is not None and power is self._power:
                    self._power_sent_t = sent_t

    def power(self, balance, rows=()):
        """每次拿到新的餘額就呼叫（只用同一間房）。rows = 過去 7 天的 [(時間, 餘額), ...]。
        不會卡住也不會出錯：數字先記著，由背景執行緒送。等級變嚴重時回傳要推播的文字，其他時候回傳 None。"""
        try:
            balance = float(balance)
            if not math.isfinite(balance):
                raise ValueError("不是數字")
        except Exception as e:
            print("[DormLink] 餘額看不懂，這筆不算：", repr(e), flush=True)
            return None
        try:
            daily = daily_use(rows or ())
            daily = daily if math.isfinite(daily) else 0.0
        except Exception as e:
            print("[DormLink] 過去的紀錄看不懂，先用固定的 100 元門檻：", repr(e), flush=True)
            daily = 0.0
        level = power_level(balance, daily)
        with self.lock:
            self._power, self._power_sent_t = [balance, daily], float("-inf")
            worse, self._power_level = level > self._power_level, level
        return power_text(balance, daily) if worse else None

    def claim(self, eid=None):
        """LINE 上有人說要處理。回傳 (有沒有送出, 要回給使用者的文字)。"""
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
        return True, f"收到，小車警報 {eid} 交給你。燈熄了會再傳一則"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://127.0.0.1:9999")
    ap.add_argument("--photo-base", default="http://127.0.0.1:8000", help="控制台的網址開頭，用來組照片網址")
    a = ap.parse_args()

    def show(ev):
        print("\n[LINE 推播（替身，沒有真的送）]\n" + event_text(ev), flush=True)
        if photo_url(ev, a.photo_base):
            print("照片：" + photo_url(ev, a.photo_base), flush=True)

    link = DormLink(a.server, show, HERE / ".mac_dormlink")
    link.start()
    daily = 20.0
    print("DormBot 替身啟動。打「處理」= LINE 認領；打「餘額 130」= 電表送來餘額；打「每天 20」= 改成假裝過去 7 天每天用 20 元。Ctrl+C 結束。", flush=True)
    try:
        while True:
            text = input().strip()
            eid = parse_claim(text)
            m = re.fullmatch(r"(餘額|每天)\s*(-?\d+(?:\.\d+)?)", text)
            if eid is not None:
                print("[LINE 回覆] " + link.claim(eid or None)[1], flush=True)
            elif m and m.group(1) == "每天":
                daily = float(m.group(2))
                print(f"假裝過去 {DAYS} 天每天用 {daily:g} 元", flush=True)
            elif m:
                now, b = time.time(), float(m.group(2))
                tip = link.power(b, [(now - 86400 * d, b + daily * d) for d in range(DAYS, -1, -1)])
                print(f"送出餘額 {b:g} 元" + (f"\n[LINE 推播（替身，沒有真的送）]\n{tip}" if tip else "（不用提醒）"), flush=True)
            elif text:
                print("看不懂。可以打：處理、處理 531042、餘額 130、每天 20", flush=True)
    except (KeyboardInterrupt, EOFError):
        link.stop()


if __name__ == "__main__":
    main()
