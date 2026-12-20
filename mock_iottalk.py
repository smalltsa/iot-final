"""本機假 IoTtalk：只用來在電腦上開發、測試（改自逃脫遊戲原型的同名檔案）。

實作課程 csmapi 的同一套 HTTP 介面：
  POST   /<mac>          註冊   body {"profile": {...}}  → {"d_name", "password"}
  PUT    /<mac>/<df>     push   body {"data": [...]}
  GET    /<mac>/<df>     pull   → {"samples": [[timestamp, data]]}
  DELETE /<mac>          註銷
連線與 join 照 wiring.py（= GUI 上的線）。/tree 是狀態頁：每條線最後一次的輸入和輸出。
正式上線換成 https://class.iottalk.tw（各程式的 --server）。
用法：python mock_iottalk.py [port]   （預設 9999）
"""
import html, json, sys, threading, time, uuid
from http.server import BaseHTTPRequestHandler

import wiring
from httpserve import make_server

lock = threading.Lock()
mac2dm = {}       # mac -> dm_name
latest = {}       # (dm, df) -> [timestamp, data]
fired = {}        # link name -> (time, inputs, output)
events = []


def ts():
    return time.strftime("%Y-%m-%d %H:%M:%S.") + f"{time.time() % 1:.6f}"[2:]


def note(s):
    events.append(time.strftime("%H:%M:%S ") + s)
    del events[:-60]


def fire(dm, df):
    """某個 IDF 有新資料 → 重算所有用到它的線。"""
    for L in wiring.LINKS:
        if (dm, df) not in L["ins"]:
            continue
        vals = [latest.get(k) for k in L["ins"]]
        if any(v is None for v in vals):
            continue
        args = [v[1] for v in vals]
        try:
            out = L["fn"](*args) if L["fn"] else args[0]
        except Exception as e:      # join 寫錯時不要讓伺服器掛掉
            note(f"{L['name']} 錯誤：{e!r}  輸入={args}")
            continue
        fired[L["name"]] = (time.strftime("%H:%M:%S"), args, out)
        if out is None:
            continue
        if not isinstance(out, list):
            out = [out]
        for k in L["outs"]:
            latest[k] = [ts(), out]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def _parts(self):
        return [p for p in self.path.split("?")[0].split("/") if p]

    def do_GET(self):
        p = self._parts()
        if not p or p[0] == "tree":
            return self._send(200, tree_page(), "text/html; charset=utf-8")
        if len(p) == 2:
            with lock:
                dm = mac2dm.get(p[0])
                if dm is None:
                    return self._send(404, {"error": "device not registered"})
                s = latest.get((dm, p[1]))
            return self._send(200, {"samples": [s] if s else []})
        self._send(404, {"error": "bad path"})

    def do_POST(self):
        p = self._parts()
        if len(p) != 1:
            return self._send(404, {"error": "bad path"})
        prof = self._body().get("profile", {})
        dm = prof.get("dm_name")
        with lock:
            mac2dm[p[0]] = dm
            note(f"註冊 {dm}")
        self._send(200, {"d_name": prof.get("d_name") or dm, "password": uuid.uuid4().hex})

    def do_PUT(self):
        p = self._parts()
        if len(p) != 2:
            return self._send(404, {"error": "bad path"})
        data = self._body().get("data")
        with lock:
            dm = mac2dm.get(p[0])
            if dm is None:
                return self._send(404, {"error": "device not registered"})
            latest[(dm, p[1])] = [ts(), data]
            fire(dm, p[1])
        self._send(200, {"ok": True})

    def do_DELETE(self):
        p = self._parts()
        with lock:
            dm = mac2dm.pop(p[0], None) if p else None
            note(f"註銷 {dm}")
        self._send(200, {"ok": True})


def short(v, n=140):
    s = json.dumps(v, ensure_ascii=False)
    return s if len(s) <= n else s[:n] + "…"


def tree_page():
    with lock:
        rows = []
        for L in wiring.LINKS:
            t, a, o = fired.get(L["name"], ("—", None, None))
            ins = "<br>".join(f"{d}.{f}" for d, f in L["ins"])
            outs = "<br>".join(f"{d}.{f}" for d, f in L["outs"])
            rows.append(f"<tr><td>{html.escape(L['name'])}</td><td>{ins}</td><td>{outs}</td><td>{t}</td>"
                        f"<td><code>{html.escape(short(a))}</code></td><td><code>{html.escape(short(o))}</code></td></tr>")
        devs = ", ".join(sorted(set(v for v in mac2dm.values() if v))) or "（無）"
        ev = "<br>".join(html.escape(e) for e in events[-15:][::-1])
    return f"""<!doctype html><meta charset=utf-8><meta http-equiv=refresh content=1>
<title>假 IoTtalk 狀態</title><style>body{{font:14px 'Microsoft JhengHei',sans-serif;margin:16px}}
table{{border-collapse:collapse}}td,th{{border:1px solid #ccc;padding:4px 8px;vertical-align:top}}code{{font-size:12px}}</style>
<h2>本機假 IoTtalk（開發用）</h2><p>已註冊裝置：{devs}</p>
<table><tr><th>連線 / join</th><th>輸入</th><th>輸出</th><th>最後觸發</th><th>最後輸入</th><th>最後輸出</th></tr>{''.join(rows)}</table>
<h3>事件</h3><p>{ev}</p>"""


def serve(port=9999):
    srv = make_server(port, H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9999
    print(f"假 IoTtalk 啟動：http://127.0.0.1:{port}/tree", flush=True)
    make_server(port, H).serve_forever()
