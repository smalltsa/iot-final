"""Laptop side: for N seconds save watch-camera frames and log every change of the control desk state.
  python record_run.py <out dir> <seconds>"""
import json
import os
import sys
import time
import urllib.request

out, dur = sys.argv[1], float(sys.argv[2])
os.makedirs(out, exist_ok=True)


def get(url, timeout=2):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read()


t0 = time.time()
last = None
i = 0
with open(os.path.join(out, "desk.log"), "w", encoding="utf-8") as lg:
    while time.time() - t0 < dur:
        t = time.time() - t0
        try:
            s = json.loads(get("http://127.0.0.1:8000/api/state"))
            al = s.get("alarm") or {}
            key = (s.get("level"), tuple(s.get("reasons") or []), al.get("eid"), al.get("photo"), al.get("status"), al.get("ack"))
            if key != last:
                last = key
                line = f"{time.strftime('%H:%M:%S')} +{t:5.1f}s level {s.get('level')} {s.get('level_name')} reasons {s.get('reasons')} alarm {json.dumps(al, ensure_ascii=False)[:300]}"
                lg.write(line + "\n"); lg.flush()
        except Exception as e:
            lg.write(f"+{t:5.1f}s desk error {e!r}\n")
        try:
            open(os.path.join(out, f"f_{i:03d}_{t:05.1f}.jpg"), "wb").write(get("http://127.0.0.1:8765/snap"))
        except Exception:
            pass
        i += 1
        time.sleep(max(0.0, 0.5 - ((time.time() - t0) - t)))
print("frames", i)
