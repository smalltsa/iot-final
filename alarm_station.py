"""警報站（第二台樹莓派）：IoTtalk 裝置 AlarmStation，一顆紅燈、一顆大按鈕。

  Light-O     收到 1 → 燈恆亮（小車警報）；0 → 熄
  PowerLow-O  宿舍電費：0 夠用、1 剩不到 7 天份、2 剩不到一半（3.5 天份）
              電費有自己的 LED（腳位 15 = GPIO22，接線圖 5）：1 閃、2 恆亮，和小車的紅燈互不影響
              沒接那顆 LED 就用 --power-pin 0，兩件事共用紅燈：1 慢閃、2 快閃，小車恆亮優先
  Button-I    小車警報時按下 → 送 1（= 我來處理）
              只有電費提醒時按下 = 「知道了」：不送出去，燈先熄；變得更嚴重，或儲值後又偏低，才會再提醒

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
    def __init__(self, server, on_light=None, mac_file=None, on_power=None):
        self.dev = IoTDevice(server, "AlarmStation", ["Light-O", "Button-I", "PowerLow-O"], mac_file=mac_file)
        self.on_light = on_light or (lambda mode: None)     # mode：0 熄、1 恆亮（小車警報）、2 慢閃（電費偏低）、3 快閃（電費快用完）
        self.on_power = on_power                            # 有第二顆燈才給：on_power(0 熄、1 閃、2 恆亮)；給了之後 on_light 只管小車
        self.light = 0          # Light-O 的值
        self.low = 0            # PowerLow-O 的值（0、1、2）
        self.known = 0          # 已經按過「知道了」的電費等級
        self.mode = self.power_mode = 0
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
        power = self.low if self.low > self.known else 0
        if self.on_power:
            if power != self.power_mode:
                self.power_mode = power
                self.on_power(power)
            power = 0
        mode = 1 if self.light else power + 1 if power else 0
        if mode != self.mode:
            self.mode = mode
            self.on_light(mode)

    def step(self):
        v = flat(self.dev.pull("Light-O"))
        if v:                               # 紅燈先亮，不等電費那條線讀完
            with self.lock:
                self.light = int(bool(int(v[0])))
                self._update()
        low = None
        try:                                # 電費那條線出問題，不能拖到小車警報的燈
            low = flat(self.dev.pull("PowerLow-O"))
        except Exception as e:
            if time.time() - self._warned > 30:
                self._warned = time.time()
                print("[AlarmStation] 讀 PowerLow-O 失敗：", repr(e), flush=True)
        if low:
            with self.lock:
                self.low = max(0, min(2, int(low[0])))
                self.known = min(self.known, self.low)      # 餘額恢復了：下次再偏低要重新提醒
                self._update()

    def press(self):
        """回傳 "ack" = 送出「我來處理」；"low" = 這次是對電費提醒按「知道了」；
        "idle" = 燈沒亮（沒有小車警報），不送；"fail" = 沒送出去，要再按一次。"""
        with self.lock:
            if not self.light:
                if self.low > self.known:
                    self.known = self.low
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
    ap.add_argument("--power-pin", type=int, default=22, help="電費 LED 的 GPIO（22 = 腳位 15）；0 = 沒接，和小車共用紅燈")
    a = ap.parse_args()

    if a.mock:
        words = ["熄", "亮  ← 小車警報！按 Enter 認領", "慢閃  ← 電費剩不到 7 天，按 Enter = 知道了",
                 "快閃  ← 電費剩不到 3.5 天，按 Enter = 知道了"]
        power_words = ["熄", "閃  ← 剩不到 7 天，按 Enter = 知道了", "恆亮  ← 剩不到 3.5 天，按 Enter = 知道了"]
        st = AlarmStation(a.server, lambda mode: print("紅燈：" + words[mode], flush=True), HERE / ".mac_alarmstation",
                          on_power=(lambda level: print("電費燈：" + power_words[level], flush=True)) if a.power_pin else None)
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
        print("紅燈：" + ["熄", "亮（小車警報）", "慢閃（電費偏低）", "快閃（電費快用完）"][mode], flush=True)
        if mode == 1:
            led.on()
        elif mode == 2:
            led.blink(on_time=0.25, off_time=1.25)
        elif mode == 3:
            led.blink(on_time=0.15, off_time=0.15)
        else:
            led.off()

    power_led = LED(a.power_pin) if a.power_pin else None

    def show_power(level):
        print("電費燈：" + ["熄", "閃（剩不到 7 天）", "恆亮（剩不到 3.5 天）"][level], flush=True)
        if level == 1:
            power_led.blink(on_time=0.5, off_time=0.5)
        elif level == 2:
            power_led.on()
        else:
            power_led.off()

    st = AlarmStation(a.server, show, HERE / ".mac_alarmstation", on_power=show_power if power_led else None)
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
    print(f"警報站啟動：紅燈 GPIO{a.led_pin}、電費燈 {'GPIO%d' % a.power_pin if a.power_pin else '沒接，共用紅燈'}、按鈕 GPIO{a.button_pin}，IoTtalk 裝置名稱 {st.dev.profile.get('d_name')}。Ctrl+C 結束。", flush=True)
    try:
        while True:
            if remote.wait(0.5):
                remote.clear()
                pressed("遠端按鈕（測試）")
    except KeyboardInterrupt:
        led.off()
        if power_led:
            power_led.off()
        st.stop()


if __name__ == "__main__":
    main()
