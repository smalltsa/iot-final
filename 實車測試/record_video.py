"""筆電這邊跑：把側拍鏡頭錄成 MP4，直到出現停止檔（或到時間上限）。
  python record_video.py <相機編號> <輸出.mp4> <最多幾秒> [停止檔]
錄的時候如果出現「<停止檔>.snap」，就另外存一張當下的 JPEG（輸出檔名後面加 _1、_2…）。
OpenCV 在 Windows 寫不了有中文的路徑，所以先寫到暫存資料夾，結束時再搬過去；
結束時也照實際的張數和時間重新算每秒幾張（光線暗時相機會自己降速），影片的速度才會對。"""
import os
import shutil
import sys
import tempfile
import time

import cv2

idx, out, max_s = int(sys.argv[1]), sys.argv[2], float(sys.argv[3])
stop = sys.argv[4] if len(sys.argv) > 4 else out + ".stop"
tmp = os.path.join(tempfile.gettempdir(), f"iot_rec_{os.getpid()}")
cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
for _ in range(15):                      # 暖機：前幾張曝光還沒穩
    ok, f = cap.read()
if not ok:
    raise SystemExit("相機沒有畫面")
h, w = f.shape[:2]
vw = cv2.VideoWriter(tmp + "_a.mp4", cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (w, h))
print(f"recording {w}x{h} -> {out}   start {time.strftime('%H:%M:%S')}", flush=True)
t0, n, shots = time.time(), 0, 0
while time.time() - t0 < max_s and not os.path.exists(stop):
    ok, f = cap.read()
    if not ok:
        time.sleep(0.02)
        continue
    vw.write(f)
    n += 1
    if os.path.exists(stop + ".snap"):
        shots += 1
        ok2, buf = cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 92])
        if ok2:
            with open(out[:-4] + f"_{shots}.jpg", "wb") as fh:
                fh.write(buf.tobytes())
        os.remove(stop + ".snap")
dur = time.time() - t0
vw.release()
cap.release()
fps = max(1.0, n / dur) if dur > 0 else 10.0
src = cv2.VideoCapture(tmp + "_a.mp4")           # 用實際的速度重寫一次
dst = cv2.VideoWriter(tmp + "_b.mp4", cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
while True:
    ok, f = src.read()
    if not ok:
        break
    dst.write(f)
src.release()
dst.release()
shutil.move(tmp + "_b.mp4", out)
os.remove(tmp + "_a.mp4")
if os.path.exists(stop):
    os.remove(stop)
print(f"done: {n} frames, {dur:.1f} s, {fps:.1f} fps", flush=True)
