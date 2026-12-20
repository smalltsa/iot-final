"""筆電這邊跑：每 0.1 秒看一次控制台，狀態有變就記一行（時間到毫秒）。
  python desk_log.py <輸出檔> <最多幾秒> [停止檔]"""
import json
import os
import sys
import time
import urllib.request

out, max_s = sys.argv[1], float(sys.argv[2])
stop = sys.argv[3] if len(sys.argv) > 3 else out + ".stop"
t0, last = time.time(), None
with open(out, "w", encoding="utf-8") as lg:
    while time.time() - t0 < max_s and not os.path.exists(stop):
        now = time.time()
        try:
            with urllib.request.urlopen("http://127.0.0.1:8000/api/state", timeout=2) as r:
                s = json.loads(r.read())
            al = s.get("alarm") or {}
            key = (s.get("level"), tuple(s.get("reasons") or []), s.get("car_online"), al.get("id"), al.get("level"), al.get("acked"), bool(al.get("photo")))
            if key != last:
                last = key
                alarm = (f"警報 #{al['id']} 等級 {al['level']} {'已受理（' + str(al.get('ack_by')) + '）' if al.get('acked') else '等待認領'}"
                         f"{' 有照片' if al.get('photo') else ''}") if al else "沒有警報"
                lg.write(f"{time.strftime('%H:%M:%S', time.localtime(now))}.{int(now * 1000) % 1000:03d}  +{now - t0:5.1f}s  "
                         f"等級 {s.get('level')} {s.get('level_name')} {s.get('reasons')}  {'小車在線' if s.get('car_online') else '小車離線'}  {alarm}\n")
                lg.flush()
        except Exception as e:
            lg.write(f"+{now - t0:5.1f}s 讀不到控制台 {e!r}\n")
        time.sleep(0.1)
