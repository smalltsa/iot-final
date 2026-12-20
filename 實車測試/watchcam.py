"""Laptop C270 as a watch camera: live page http://127.0.0.1:8765/ (MJPEG), /snap = one JPEG. Local only.
Reopens the camera by itself when it is unplugged or the picture goes black."""
import sys, time, threading, cv2
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

idx, dur = int(sys.argv[1]), float(sys.argv[2])
latest = {"jpg": None, "t": 0.0}


def open_cam():
    c = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
    c.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    c.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    return c


def loop():
    cap, bad_since = open_cam(), None
    while True:
        ok, f = cap.read()
        good = ok and f is not None and float(f[::16, ::16].mean()) > 3.0   # unplugged = no frame or all black
        if not good:
            bad_since = bad_since or time.time()
            if time.time() - bad_since > 2.0:
                cap.release()
                time.sleep(1.0)
                cap, bad_since = open_cam(), None
                print("camera reopened", flush=True)
            time.sleep(0.1)
            continue
        bad_since = None
        ok, buf = cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if ok:
            latest["jpg"], latest["t"] = buf.tobytes(), time.time()
        time.sleep(0.05)


PAGE = (b"<html><body style='margin:0;background:#111;color:#eee;font-family:sans-serif'>"
        b"<div style='padding:6px'>C270 watch camera (live)</div><img src='/stream' style='width:100%'></body></html>")


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/":
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers()
            self.wfile.write(PAGE)
        elif self.path.startswith("/snap"):
            j = latest["jpg"]
            if j is None or time.time() - latest["t"] > 3:
                self.send_response(503); self.end_headers(); return
            self.send_response(200); self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(j))); self.end_headers(); self.wfile.write(j)
        elif self.path == "/stream":
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=f"); self.end_headers()
            try:
                while True:
                    j = latest["jpg"]
                    if j and time.time() - latest["t"] < 3:
                        self.wfile.write(b"--f\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                         + str(len(j)).encode() + b"\r\n\r\n" + j + b"\r\n")
                    time.sleep(0.1)
            except Exception:
                pass
        else:
            self.send_response(404); self.end_headers()


threading.Thread(target=loop, daemon=True).start()
srv = ThreadingHTTPServer(("127.0.0.1", 8765), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
print("watch camera ready on http://127.0.0.1:8765/", flush=True)
time.sleep(dur)
print("watch camera ended", flush=True)
