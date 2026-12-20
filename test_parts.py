"""零件測試（在樹莓派上跑，不需要 IoTtalk、不需要網路）。

  python3 test_parts.py

紅燈和電費燈會先輪流閃 3 下，之後按大按鈕、壓碰撞開關，螢幕會印出是哪一個，燈也會跟著亮。
沒接的零件不會有反應，可以一個一個接。Ctrl+C 結束。
接線：紅燈 GPIO17（腳位 11）、電費燈 GPIO22（腳位 15）、大按鈕 GPIO27（腳位 13）、碰撞開關 GPIO23（腳位 16）和 GPIO24（腳位 18）。
"""
import time

LED_PIN, POWER_PIN = 17, 22
INPUTS = {27: "大按鈕", 23: "碰撞開關 1", 24: "碰撞開關 2"}


def setup():
    from gpiozero import LED, Button
    led, power = LED(LED_PIN), LED(POWER_PIN)
    btns = {p: Button(p, pull_up=True, bounce_time=0.05) for p in INPUTS}

    def changed(pin, down):
        print(f"{INPUTS[pin]}（GPIO{pin}）：{'按下' if down else '放開'}", flush=True)
        led.value = any(b.is_pressed for b in btns.values())

    for p, b in btns.items():
        b.when_pressed = lambda p=p: changed(p, True)
        b.when_released = lambda p=p: changed(p, False)
    return led, power, btns


def main():
    led, power, btns = setup()
    for name, x in (("紅燈", led), ("電費燈", power)):
        print(name + "閃 3 下……", flush=True)
        for _ in range(3):
            x.on(); time.sleep(0.4); x.off(); time.sleep(0.4)
    for p, b in btns.items():
        if b.is_pressed:
            print(f"注意：{INPUTS[p]}（GPIO{p}）沒有按就已經是「按下」，檢查是不是接錯腳", flush=True)
    print("現在按大按鈕、壓碰撞開關。Ctrl+C 結束。", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        led.off()


if __name__ == "__main__":
    main()
