"""控制台（跑在筆電）：IoTtalk 裝置 ControlDesk + 儀表板網頁 + LINE 通知。

  Verdict-O  收 join 算好的警報等級 → 2 級以上開一筆警報：Alarm-I 送 1（別組的燈亮）、傳 LINE
  Ack-O      有人按「我來處理」→ 警報標成已受理、Alarm-I 送 0
  CarEvent-I 給 DormBot 的事件 [事件編號, 等級, 原因, 狀態]：該通知的時候送一次（規則和原本的 LINE 相同），有人認領再送一次
  CarReply-O DormBot 回的 [事件編號, 種類]：1 = 收到了、2 = LINE 上有人說「我來處理」（編號要對才算）
  GET /photos/e/<事件編號>.jpg  那筆警報的照片（DormBot 用事件編號就能組出圖片網址）
  POST /photo  小車撞到時傳來的照片（JPEG）；4 級的 LINE 通知會附上（需要 public_url，LINE 只收公開的 HTTPS 圖片網址）

用法：
  python control_desk.py --server http://127.0.0.1:9999 --no-line          電腦測試（不真的傳 LINE）
  python control_desk.py --server https://class.iottalk.tw --config config.json
儀表板：http://127.0.0.1:8000/
"""
import argparse
import json
import queue
import random
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import requests

from httpserve import make_server
from iot_device import IoTDevice, flat
from wiring import LEVEL_NAME, reasons

HERE = Path(__file__).resolve().parent


def hms(t):
    return time.strftime("%H:%M:%S", time.localtime(t)) if t else None


class Line:
    """LINE Messaging API 的 push。dry=True 時只記錄、不送。免費額度有限，所以有次數上限。"""

    def __init__(self, token=None, user_ids=(), dry=True, max_push=30):
        self.token, self.user_ids, self.dry, self.max_push = token, list(user_ids), dry or not token, max_push
        self.sent = []          # [{t, text, image, ok}]
        self.count = 0          # 已送出的則數（每個收件人算一則）

    def push(self, text, image_url=None):
        messages = [{"type": "text", "text": text}]
        if image_url:           # 文字和照片放在同一次 push，只算一則
            messages.append({"type": "image", "originalContentUrl": image_url, "previewImageUrl": image_url})
        rec = dict(t=hms(time.time()), text=text, image=image_url, ok=True)
        if not self.dry and not self.user_ids:
            rec["ok"] = "沒有設定收件人（line_user_ids），沒有送"
        if not self.dry:
            for uid in self.user_ids:
                if self.count >= self.max_push:
                    rec["ok"] = "超過本次上限，沒有送"
                    break
                try:
                    r = requests.post("https://api.line.me/v2/bot/message/push", timeout=10,
                                      headers={"Authorization": f"Bearer {self.token}"},
                                      json={"to": uid, "messages": messages})
                    self.count += 1
                    if r.status_code != 200:
                        rec["ok"] = f"{r.status_code} {r.text[:120]}"
                except requests.RequestException as e:
                    rec["ok"] = repr(e)
        self.sent.append(rec)
        print(f"[LINE{'（沒有真的送）' if self.dry else ''}] {text!r} 照片={image_url}", flush=True)
        return rec


class ControlDesk:
    def __init__(self, server, line=None, public_url=None, photos_dir=None, clear_s=3.0, photo_wait_s=1.5, mac_file=None,
                 settle_s=1.0, photo_key=None, min_ack_s=0.5, resend_s=2.0):
        self.dev = IoTDevice(server, "ControlDesk", ["Verdict-O", "Alarm-I", "Ack-O", "CarEvent-I", "CarReply-O"], mac_file=mac_file)
        self.line = line or Line()
        self.public_url = (public_url or "").rstrip("/") or None
        self.photos_dir = Path(photos_dir or HERE / "photos")
        self.photos_dir.mkdir(exist_ok=True)
        self.clear_s, self.photo_wait_s, self.settle_s, self.photo_key = clear_s, photo_wait_s, settle_s, photo_key
        self.light_want, self.light_sent = 0, None      # Alarm-I 要送的值／已經送成功的值（送失敗下一輪再送）
        # 值沒變也每隔 resend_s 秒再送一次：警報站重開、Project 重新 Save 之後伺服器上那個值可能不見，燈會一直不亮（12/20）
        self.resend_s, self.light_sent_t = resend_s, float("-inf")
        self._baseline = set()          # 啟動後還沒成功讀過的 ODF：第一次讀到的是上次留下的舊資料
        self.event_want, self.event_sent = [0, 0, 0, 0], None     # CarEvent-I 要送的值／已經送成功的值（0 = 沒有事件）
        self._warned = {}
        self.min_ack_s = min_ack_s      # 警報開始後這麼短的時間內的按鈕不算（燈都還沒亮，一定是之前按的）
        self._line_q = queue.Queue()    # LINE 由一條執行緒照順序送
        self.lock = threading.RLock()
        self.level, self.flags, self.last_key, self.t_verdict = 0, 0, None, None
        self.alarm = None           # 進行中的警報
        self.history = []           # 結束的警報
        self.below_since = None     # 等級回到 2 以下的時間
        self.pending_photo = None   # (檔名, 時間)：照片比判斷結果早到時先放這裡
        self.n_alarm = 0
        self._stop = threading.Event()

    # ---- IoTtalk ----
    def start(self, tries=None):
        self.dev.register(tries=tries)
        self._baseline = {"Verdict-O", "Ack-O", "CarReply-O"}      # 上一次留下的舊資料不算（重開控制台 = 從沒有警報開始）
        for df in sorted(self._baseline):
            self._pull(df)
        threading.Thread(target=self._loop, daemon=True).start()
        threading.Thread(target=self._line_worker, daemon=True).start()

    def _line_worker(self):
        while True:
            text, url = self._line_q.get()
            try:
                self.line.push(text, url)
            except Exception as e:
                self._warn("傳 LINE", e)

    def stop(self):
        self._stop.set()
        self.dev.deregister()

    def _loop(self):
        while not self._stop.wait(0.2):
            try:
                self.step(time.time())
            except Exception as e:
                print("[ControlDesk] 錯誤：", repr(e), flush=True)
                time.sleep(1)

    def _warn(self, what, e):
        if time.time() - self._warned.get(what, 0) > 5:      # 同一種錯誤 5 秒印一次
            self._warned[what] = time.time()
            print(f"[ControlDesk] {what} 失敗：{e!r}", flush=True)

    def _pull(self, df):
        """讀一個 ODF；讀失敗回傳 None（各讀各的：一個失敗不能讓另一個已經讀到的資料丟掉）。
        啟動後「第一次讀成功」的那筆是上次留下的舊資料，不採用。啟動那一下剛好讀失敗也一樣要丟
        （12/20 Codex 審查：不然伺服器上留著的舊 4 級、舊按鈕會被當成新的）。"""
        try:
            if self.dev.state != "RESUME":
                return None
            v = self.dev.pull(df)
        except Exception as e:
            self._warn(f"讀 {df}", e)
            return None
        if df in self._baseline:
            self._baseline.discard(df)
            return None
        return v

    def step(self, now):
        v = self._pull("Verdict-O")         # 先讀等級（比較急）；按鈕讀得慢不能拖到等級
        a = self._pull("Ack-O")
        r = self._pull("CarReply-O")
        with self.lock:
            a = flat(a)
            if a and int(a[0]) == 1:        # 先處理按鈕：警報還沒開之前按的不算
                self.on_ack(now)
            if r:
                self.on_car_reply(r, now)
            if v:
                self.on_verdict(v, now)
            msg = self._notify_if_ready(now)
            self._clear_if_done(now)
            want = self.light_want
            ev = list(self.event_want)
        if msg:                             # LINE 可能很慢，不要卡住這個迴圈和儀表板
            self._line_q.put(msg)
        if want != self.light_sent or now - self.light_sent_t >= self.resend_s:
            try:
                if self.dev.push("Alarm-I", [want]):
                    self.light_sent, self.light_sent_t = want, now
            except Exception as e:
                self.light_sent = None      # 不知道伺服器有沒有收到：之後不管要送什麼都再送一次
                self._warn("送 Alarm-I", e)
        if ev != self.event_sent:
            try:
                if self.dev.push("CarEvent-I", ev):
                    self.event_sent = ev
            except Exception as e:
                self.event_sent = None
                self._warn("送 CarEvent-I", e)

    def on_verdict(self, v, now):
        v = flat(v)
        if len(v) < 4:
            return
        session, seq, level, flags = [int(x) for x in v[:4]]
        level = max(0, min(4, level))
        if (session, seq) == self.last_key:
            return
        self.last_key, self.level, self.flags, self.t_verdict = (session, seq), level, flags, now
        if level < 2:
            if self.below_since is None:
                self.below_since = now
            return
        al = self.alarm
        if al is not None and al["acked"] and self.below_since is not None:
            self.history.append(al)         # 已受理、等級也回到過 2 以下：現在這次算新的一筆警報
            al = self.alarm = None
        self.below_since = None
        if al is None:
            self.n_alarm += 1
            al = self.alarm = dict(id=self.n_alarm, level=level, flags=flags, t_open=now, acked=False, t_ack=None,
                                   photo=None, notify_at=None, notified_level=0,
                                   eid=random.randint(100000, 999999), ack_by=None, bot_seen=False)
            self.light_want = 1
            print(f"[警報 {al['id']}] 開始：等級 {level} {LEVEL_NAME[level]} {reasons(flags)}", flush=True)
        elif level > al["level"]:
            al["level"], al["flags"] = level, al["flags"] | flags
            print(f"[警報 {al['id']}] 升到等級 {level}", flush=True)
        else:
            al["flags"] |= flags
            return
        if level == 4 and not al["photo"] and self.pending_photo and now - self.pending_photo[1] < 10:
            al["photo"], self.pending_photo = self.pending_photo[0], None      # 一張照片只配一筆警報
        # 2、3 級先等一下（馬上升到 4 級的話只送一則）；4 級等照片，文字和照片一起送
        al["notify_at"] = now + (self.settle_s if level < 4 else 0 if al["photo"] else self.photo_wait_s)

    def on_ack(self, now, by="現場按鈕"):
        al = self.alarm
        if al is None or al["acked"] or now - al["t_open"] < self.min_ack_s:
            return
        al["acked"], al["t_ack"], al["ack_by"] = True, now, by
        self.light_want = 0
        if al["notified_level"]:            # DormBot 收過這筆的通知，才需要告訴它有人處理了
            self._set_event(al, 3 if by == "LINE" else 2)
        print(f"[警報 {al['id']}] 已受理（{by}）", flush=True)

    def _set_event(self, al, status):
        """給 DormBot 的事件：[事件編號, 等級, 原因（+16 = 有照片）, 狀態]。狀態 1 等待認領、2 現場按鈕已認領、3 LINE 已認領。"""
        self.event_want = [al["eid"], al["level"], al["flags"] | (16 if al["photo"] else 0), status]

    def on_car_reply(self, r, now):
        """DormBot 回的 [事件編號, 種類]。編號不是目前這筆警報就不理（舊訊息不能把新警報的燈關掉）。"""
        r = flat(r)
        try:
            eid, kind = int(r[0]), int(r[1])
        except (TypeError, ValueError, IndexError):
            return
        al = self.alarm
        if al is None or eid != al["eid"]:
            return
        al["bot_seen"] = True
        if kind == 2:
            self.on_ack(now, by="LINE")

    def photo_by_eid(self, eid):
        with self.lock:
            for al in [self.alarm] + self.history[::-1]:
                if al and al["eid"] == eid:
                    return al["photo"]
        return None

    def on_photo(self, data, now):
        name = time.strftime("%Y%m%d_%H%M%S", time.localtime(now)) + f"_{int(now * 1000) % 1000:03d}.jpg"
        (self.photos_dir / name).write_bytes(data)
        for old in sorted(self.photos_dir.glob("*.jpg"))[:-200]:      # 只留最新的 200 張
            old.unlink(missing_ok=True)
        with self.lock:
            al = self.alarm
            over = al is not None and al["acked"] and self.below_since is not None     # 已受理、等級也降下來過：下一次算新的一筆
            if al and al["level"] == 4 and not over:
                if not al["photo"]:
                    al["photo"] = name
                # 這筆警報已經有照片：多的（觸板彈跳拍了兩張）不留，免得配到下一筆警報
            else:
                self.pending_photo = (name, now)        # 照片比判斷結果早到：先放著（上一筆剛結束、還沒清掉時也是）
        return name

    def _notify_if_ready(self, now):
        """該通知了就回傳 (文字, 照片網址)，由 step 送出；同一筆警報同一個等級只通知一次，之後升級才再通知。"""
        al = self.alarm
        if al is None or al["notify_at"] is None or al["acked"]:
            return None
        if now < al["notify_at"] and not (al["level"] == 4 and al["photo"]):
            return None
        if al["level"] <= al["notified_level"]:
            al["notify_at"] = None
            return None
        text = (f"小車警報：等級 {al['level']} {LEVEL_NAME[al['level']]}\n"
                f"原因：{'、'.join(reasons(al['flags'])) or '—'}\n時間：{hms(al['t_open'])}\n請到現場按「我來處理」")
        url = f"{self.public_url}/photos/{al['photo']}" if al["photo"] and self.public_url and al["level"] == 4 else None
        al["notified_level"], al["notify_at"] = al["level"], None
        self._set_event(al, 1)
        return text, url

    def _clear_if_done(self, now):
        """已受理、而且等級回到 2 以下一段時間 → 這筆警報結束，可以開下一筆。沒人受理就一直留著。"""
        al = self.alarm
        if al and al["acked"] and self.below_since is not None and now - self.below_since >= self.clear_s:
            self.history.append(al)
            self.alarm = None

    # ---- 給儀表板 ----
    def view(self, now=None):
        now = now or time.time()

        def show(al):
            return dict(id=al["id"], level=al["level"], level_name=LEVEL_NAME[al["level"]], reasons=reasons(al["flags"]),
                        t_open=hms(al["t_open"]), acked=al["acked"], t_ack=hms(al["t_ack"]),
                        eid=al["eid"], ack_by=al["ack_by"], bot_seen=al["bot_seen"],
                        photo=f"/photos/{al['photo']}" if al["photo"] else None)
        with self.lock:
            return dict(level=self.level, level_name=LEVEL_NAME[self.level], reasons=reasons(self.flags), t=hms(self.t_verdict),
                        car_online=bool(self.t_verdict and now - self.t_verdict < 3.0),
                        alarm=show(self.alarm) if self.alarm else None,
                        history=[show(a) for a in self.history[-8:]][::-1],
                        line=self.line.sent[-8:][::-1], line_dry=self.line.dry, server=self.dev.server)


def make_handler(desk):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path in ("/", "/index.html"):
                return self._send(200, (HERE / "web" / "dashboard.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/api/state":
                return self._send(200, json.dumps(desk.view(), ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")
            if path.startswith("/photos/e/"):
                stem = Path(path).stem
                name = desk.photo_by_eid(int(stem)) if stem.isdigit() else None
                if name and (desk.photos_dir / name).is_file():
                    return self._send(200, (desk.photos_dir / name).read_bytes(), "image/jpeg")
                return self._send(404, b"not found", "text/plain")
            if path.startswith("/photos/"):
                f = desk.photos_dir / Path(path).name
                if f.is_file():
                    return self._send(200, f.read_bytes(), "image/jpeg")
            self._send(404, b"not found", "text/plain")

        def do_POST(self):
            if self.path.split("?")[0] != "/photo":
                return self._send(404, b"not found", "text/plain")
            if desk.photo_key and self.headers.get("X-Photo-Key") != desk.photo_key:
                return self._send(403, b"wrong key", "text/plain")
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 5_000_000:
                return self._send(400, b"bad size", "text/plain")
            data = self.rfile.read(n)
            if data[:2] != b"\xff\xd8":
                return self._send(400, b"not a jpeg", "text/plain")
            name = desk.on_photo(data, time.time())
            self._send(200, json.dumps({"name": name}).encode(), "application/json")
    return H


def serve(desk, port=8000):
    srv = make_server(port, make_handler(desk))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://127.0.0.1:9999")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--config", default=str(HERE / "config.json"), help="line_token、line_user_ids、public_url、photo_key")
    ap.add_argument("--no-line", action="store_true", help="不真的傳 LINE，只印出來")
    a = ap.parse_args()
    cfg = json.loads(Path(a.config).read_text(encoding="utf-8")) if Path(a.config).exists() else {}
    line = Line(cfg.get("line_token"), cfg.get("line_user_ids", []), dry=a.no_line, max_push=cfg.get("max_push", 30))
    desk = ControlDesk(a.server, line, cfg.get("public_url"), mac_file=HERE / ".mac_controldesk", photo_key=cfg.get("photo_key"))
    desk.start()
    serve(desk, a.port)
    print(f"控制台啟動：儀表板 http://127.0.0.1:{a.port}/   IoTtalk {a.server}   LINE {'不送' if line.dry else '會送'}", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        desk.stop()


if __name__ == "__main__":
    main()
