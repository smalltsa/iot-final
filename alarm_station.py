"""警報站（第二台樹莓派）：IoTtalk 裝置 AlarmStation，一顆紅燈、一顆大按鈕。

  Light-O     收到 1 → 燈恆亮（小車警報）；0 → 熄
  PowerLow-O  收到 1 → 燈慢閃（宿舍電費偏低）；0 → 不閃。小車警報優先。
  Button-I    小車警報時按下 → 送 1（= 我來處理）
              只有電費提醒時按下 = 「知道了」：不送出去，燈先不閃，等餘額恢復後再次偏低才會再閃

用法：
  python alarm_station.py --server http://127.0.0.1:9999 --mock        電腦測試：按 Enter = 按按鈕
  python alarm_station.py --server https://class.iottalk.tw            樹莓派：LED 接 GPIO17、按鈕接 GPIO27（另一腳接 GND）
"""
import argparse
import signal
import threading
import time
from pathlib import Path

from iot_device import IoTDevice, flat

HERE = Path(__file__).resolve().parent


class AlarmStation:
    def __init__(self, server, on_light=None, mac_file=None):
        self.dev = IoTDevice(server, "AlarmStation", ["Light-O", "Button-I", "PowerLow-O"], mac_file=mac_file)
        self.on_light = on_light or (lambda mode: None)     # mode：0 熄、1 恆亮（小車警報）、2 慢閃（電費偏低）
        self.light = 0          # Light-O 的值
        self.low = 0            # PowerLow-O 的值
        self.muted = False      # 電費提醒已經按過「知道了」
        self.mode = 0
        self.lock = threading.Lock()
        self._warned = 0.0
        self._stop = threading.Event()

    def start(self, tries=None):
        self.dev.register(tries=tries)
        # 不丟掉 Light-O 目前的值：警報進行中重開警報站，燈要跟著亮（控制台啟動時會先送 0）
        threading.Thread(target=self._loop, daemon=True).start()

    def stop(self):
        self._stop.set()
        self.dev.deregister()

    def _loop(self):
        while not self._stop.wait(0.2):
            try:
                self.step()
            except Exception as e:
                print("[AlarmStation] 錯誤：", repr(e), flush=True)
                time.sleep(1)

    def _update(self):
        mode = 1 if self.light else 2 if self.low and not self.muted else 0
        if mode != self.mode:
            self.mode = mode
            self.on_light(mode)

    def step(self):
        v = flat(self.dev.pull("Light-O"))
        low = None
        try:                                # 電費那條線出問題，不能拖到小車警報的燈
            low = flat(self.dev.pull("PowerLow-O"))
        except Exception as e:
            if time.time() - self._warned > 30:
                self._warned = time.time()
                print("[AlarmStation] 讀 PowerLow-O 失敗：", repr(e), flush=True)
        with self.lock:
            if v:
                self.light = int(bool(int(v[0])))
            if low:
                self.low = int(bool(int(low[0])))
                if not self.low:
                    self.muted = False      # 餘額恢復了：下次再偏低要重新提醒
            self._update()

    def press(self):
        """回傳 "ack" = 送出「我來處理」；"low" = 這次是對電費提醒按「知道了」；
        "idle" = 燈沒亮（沒有小車警報），不送；"fail" = 沒送出去，要再按一次。"""
        with self.lock:
            if not self.light:
                if self.low and not self.muted:
                    self.muted = True
                    self._update()
                    return "low"
                # 沒有警報時按的不送出去：不然這一下留在伺服器上，控制台晚一點才讀到的話，會被當成在認領「下一筆」警報
                return "idle"
        try:
            return "ack" if self.dev.push("Button-I", [1]) else "fail"
        except Exception as e:              # 在按鈕的 callback 裡：出錯只印出來，再按一次就好
            print("[AlarmStation] 按鈕沒送出去：", repr(e), flush=True)
            return "fail"


PRESS_WORDS = {"ack": "已送出「我來處理」", "low": "電費提醒，知道了", "idle": "現在沒有小車警報，這一下不送", "fail": "沒送出去，請再按一次"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://127.0.0.1:9999")
    ap.add_argument("--mock", action="store_true", help="沒有 GPIO：用螢幕和 Enter 鍵")
    ap.add_argument("--led-pin", type=int, default=17)
    ap.add_argument("--button-pin", type=int, default=27)
    a = ap.parse_args()

    if a.mock:
        words = ["熄", "亮  ← 小車警報！按 Enter 認領", "慢閃  ← 電費偏低，按 Enter = 知道了"]
        st = AlarmStation(a.server, lambda mode: print("燈：" + words[mode], flush=True), HERE / ".mac_alarmstation")
        st.start()
        print("警報站（模擬）啟動。按 Enter = 按下大按鈕，Ctrl+C 結束。", flush=True)
        try:
            while True:
                input()
                print(PRESS_WORDS[st.press()], flush=True)
        except (KeyboardInterrupt, EOFError):
            st.stop()
        return

    from gpiozero import LED, Button         # 樹莓派上才有
    led, button = LED(a.led_pin), Button(a.button_pin, pull_up=True, bounce_time=0.1)

    def show(mode):
        print("燈：" + ["熄", "亮（小車警報）", "慢閃（電費偏低）"][mode], flush=True)
        if mode == 1:
            led.on()
        elif mode == 2:
            led.blink(on_time=0.25, off_time=1.25)
        else:
            led.off()

    st = AlarmStation(a.server, show, HERE / ".mac_alarmstation")
    st.start()

    def pressed(who="按鈕按下"):
        print(who + "：" + PRESS_WORDS[st.press()], flush=True)

    button.when_pressed = lambda: pressed()
    def bye(*_):
        raise KeyboardInterrupt

    for s in (signal.SIGINT, signal.SIGTERM):     # 在背景啟動時 Ctrl+C 的訊號是被忽略的：自己接，pkill 才能正常結束（順便把燈關掉）
        signal.signal(s, bye)
    remote = threading.Event()
    if hasattr(signal, "SIGUSR1"):          # 測試用的遠端按鈕（人不在現場時）：在樹莓派上 pkill -USR1 -f alarm_station.py
        signal.signal(signal.SIGUSR1, lambda *_: remote.set())      # 訊號處理函式裡只立旗子，上網的事留給下面的迴圈
    print(f"警報站啟動：LED GPIO{a.led_pin}、按鈕 GPIO{a.button_pin}，IoTtalk 裝置名稱 {st.dev.profile.get('d_name')}。Ctrl+C 結束。", flush=True)
    try:
        while True:
            if remote.wait(0.5):
                remote.clear()
                pressed("遠端按鈕（測試）")
    except KeyboardInterrupt:
        led.off()
        st.stop()


if __name__ == "__main__":
    main()
