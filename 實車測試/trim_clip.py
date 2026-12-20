"""筆電這邊跑：把 shoot.sh 錄的「側拍.mp4」剪出有事情發生的那一段（側拍_精華.mp4），並存三張定格。
  python trim_clip.py <素材資料夾> [事情發生前留幾秒，預設 7] [之後留幾秒，預設 14]
「事情發生」= 控制台.log 裡等級第一次離開 0（或原因第一次出現）的時間。"""
import os
import re
import shutil
import sys
import tempfile
import time

import cv2

d = sys.argv[1]
before = float(sys.argv[2]) if len(sys.argv) > 2 else 7.0
after = float(sys.argv[3]) if len(sys.argv) > 3 else 14.0


def secs(hms):
    h, m, s = hms.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


txt = open(os.path.join(d, "video.txt"), encoding="utf-8", errors="replace").read()
t_start = secs(re.search(r"start (\d\d:\d\d:\d\d)", txt).group(1))
fps = float(re.search(r"([\d.]+) fps", txt).group(1))
event = None
for line in open(os.path.join(d, "控制台.log"), encoding="utf-8"):
    m = re.match(r"(\d\d:\d\d:\d\d\.\d+)\s+\+\s*[\d.]+s\s+等級 (\d) \S+ (\[.*?\])", line)
    if m and (m.group(2) != "0" or m.group(3) != "[]"):
        event = secs(m.group(1))
        break
if event is None:
    raise SystemExit("控制台.log 裡沒有事情發生")
tmp = os.path.join(tempfile.gettempdir(), f"iot_trim_{os.getpid()}")
shutil.copy(os.path.join(d, "側拍.mp4"), tmp + "_in.mp4")
src = cv2.VideoCapture(tmp + "_in.mp4")
w, h = int(src.get(cv2.CAP_PROP_FRAME_WIDTH)), int(src.get(cv2.CAP_PROP_FRAME_HEIGHT))
a, b = int((event - before - t_start) * fps), int((event + after - t_start) * fps)
stills = {int((event - 3.0 - t_start) * fps): "定格_1_開過去.jpg", int((event - 0.6 - t_start) * fps): "定格_2_快到了.jpg",
          int((event + 2.0 - t_start) * fps): "定格_3_停住.jpg"}
dst = cv2.VideoWriter(tmp + "_out.mp4", cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
i = n = 0
while True:
    ok, f = src.read()
    if not ok:
        break
    if a <= i <= b:
        dst.write(f)
        n += 1
    if i in stills:
        ok2, buf = cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 92])
        open(os.path.join(d, stills[i]), "wb").write(buf.tobytes())
    i += 1
src.release()
dst.release()
shutil.move(tmp + "_out.mp4", os.path.join(d, "側拍_精華.mp4"))
os.remove(tmp + "_in.mp4")
print(f"{os.path.basename(d)}: 精華 {n / fps:.1f} 秒（事情發生在影片第 {event - t_start:.1f} 秒），定格 {len(stills)} 張")
