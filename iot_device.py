"""IoTtalk v1 裝置的小包裝（HTTP 介面和課程的 csmapi.py / DAN.py 相同）。

和課程 DAN.py 的差別：DAN.py 用模組全域變數，一個程式只能當一個裝置；這裡每個裝置是一個物件，
所以測試時可以在同一個程式裡同時跑 Burger、ControlDesk、AlarmStation。
控制通道（__Ctl_O__ 的 SET_DF_STATUS / SUSPEND / RESUME）照 DAN.py 的做法處理。
"""
import threading
import time
import uuid
from pathlib import Path

import requests


def flat(data):
    """ODF 收到的資料有時會多包一層（join 回傳一個 list、ODF 只有一維時是 [[a, b, c]]）：拆到最裡面那個 list。"""
    while isinstance(data, (list, tuple)) and len(data) == 1 and isinstance(data[0], (list, tuple)):
        data = data[0]
    return data


class IoTDevice:
    def __init__(self, server, dm_name, df_list, d_name=None, u_name="yb", mac_file=None, timeout=10):
        self.server = server.rstrip("/")
        self.profile = dict(dm_name=dm_name, u_name=u_name, is_sim=False, df_list=list(df_list))
        if d_name:
            self.profile["d_name"] = d_name
        self.mac = self._load_mac(mac_file)
        self.timeout = timeout
        self.http = requests.Session()
        self.key = None
        self.state = "RESUME"
        self.last_ts = {}
        self._ctl_ts = None
        self._stop = threading.Event()

    @staticmethod
    def _load_mac(mac_file):
        """同一台裝置每次用同一個 MAC（存在檔案裡），GUI 上的連線才不會每次重拉。"""
        if mac_file:
            p = Path(mac_file)
            if p.exists():
                return p.read_text().strip()
            mac = uuid.uuid4().hex[:12].upper()
            p.write_text(mac)
            return mac
        return uuid.uuid4().hex[:12].upper()

    def _headers(self):
        return {"password-key": self.key} if self.key else {}

    def register(self, retry_s=1.0, tries=None):
        n = 0
        while True:
            try:
                r = self.http.post(f"{self.server}/{self.mac}", json={"profile": self.profile}, timeout=self.timeout)
                if r.status_code == 200:
                    self.key = r.json().get("password")
                    self.profile["d_name"] = r.json().get("d_name")
                    threading.Thread(target=self._control_channel, daemon=True).start()
                    return self.profile["d_name"]
                err = r.text[:200]
            except requests.RequestException as e:
                err = repr(e)
            n += 1
            if tries and n >= tries:
                raise RuntimeError(f"註冊失敗：{err}")
            print(f"[{self.profile['dm_name']}] 註冊失敗，重試：{err}", flush=True)
            time.sleep(retry_s)

    def _control_channel(self):
        http = requests.Session()
        while not self._stop.wait(2.0):
            try:
                r = http.get(f"{self.server}/{self.mac}/__Ctl_O__", headers=self._headers(), timeout=self.timeout)
                if r.status_code != 200:
                    continue
                ch = r.json().get("samples") or []
                if not ch or ch[0][0] == self._ctl_ts:
                    continue
                self._ctl_ts = ch[0][0]
                cmd = ch[0][1][0]
                if cmd in ("RESUME", "SUSPEND"):
                    self.state = cmd
                elif cmd == "SET_DF_STATUS":
                    http.put(f"{self.server}/{self.mac}/__Ctl_I__", headers=self._headers(), timeout=self.timeout,
                             json={"data": ["SET_DF_STATUS_RSP", {"cmd_params": ch[0][1][1]["cmd_params"]}]})
            except Exception:
                time.sleep(5)

    def push(self, df, data):
        """data 是 list（一個數字也包成 list）。SUSPEND 時不送。回傳有沒有送出。"""
        if self.state != "RESUME":
            return False
        r = self.http.put(f"{self.server}/{self.mac}/{df}", json={"data": list(data)}, headers=self._headers(), timeout=self.timeout)
        if r.status_code != 200:
            raise RuntimeError(f"push {df} 失敗：{r.status_code} {r.text[:120]}")
        return True

    def pull(self, df):
        """有新資料才回傳（list），沒有新的回傳 None。"""
        if self.state != "RESUME":
            return None
        r = self.http.get(f"{self.server}/{self.mac}/{df}", headers=self._headers(), timeout=self.timeout)
        if r.status_code != 200:
            raise RuntimeError(f"pull {df} 失敗：{r.status_code} {r.text[:120]}")
        s = r.json().get("samples") or []
        if not s or s[0][0] == self.last_ts.get(df):
            return None
        self.last_ts[df] = s[0][0]
        return s[0][1] if s[0][1] != [] else None

    def deregister(self, remove=False):
        """程式結束時呼叫。預設「不」向伺服器取消註冊：
        12/20 在 class.iottalk.tw 實測，一取消註冊，GUI Project 裡的裝置就被解除綁定，
        下次啟動雖然註冊成功，資料卻沒人收（要人到 GUI 重新點選裝置）。留著註冊，下次用同一個 MAC 啟動就直接接上。
        remove=True 才真的刪掉（測試用的臨時裝置）。"""
        self._stop.set()
        if not remove:
            return
        try:
            self.http.delete(f"{self.server}/{self.mac}", headers=self._headers(), timeout=self.timeout)
        except requests.RequestException:
            pass
