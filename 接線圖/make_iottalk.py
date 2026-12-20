"""畫 IoTtalk Project 的接線圖（樣子照 GUI：左邊 IDF、右邊 ODF、中間是 Join），再用 Edge 轉成 PNG。
用法：python make_iottalk.py <暫存資料夾>
  IoTtalk接線圖_第1組現在.png    我們自己的三條線（12/20 已在 class.iottalk.tw 跑通）
  IoTtalk接線圖_兩組合併後.png   加上第 7 組的兩條線和新的三條線
"""
import subprocess
import sys
from pathlib import Path

W, BW, XL, XR = 1600, 400, 50, 1150            # 圖寬、方塊寬、左欄 x、右欄 x
HEAD, ROW, GAP = 58, 62, 26                    # 裝置名稱列高、每個 DF 列高、方塊間距
BLACK, BLUE, RED, GREY = "#222", "#1f6fd6", "#d62828", "#777"


def T(x, y, s, size=24, fill="#222", w=500, a="start"):
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" font-weight="{w}" text-anchor="{a}">{s}</text>'


def column(x, y, devices, side, pos):
    """devices = [(裝置, 中文, 顏色, [(DF, 說明, 顏色)])]；把每個 DF 接線點的座標記到 pos。"""
    o = []
    for name, zh, color, dfs in devices:
        h = HEAD + ROW * len(dfs) + 10
        o.append(f'<rect x="{x}" y="{y}" width="{BW}" height="{h}" rx="8" fill="#fff" stroke="{color}" stroke-width="4"/>')
        o.append(T(x + 18, y + 39, f'{name}<tspan dx="12" font-size="21" font-weight="500" fill="#555">{zh}</tspan>', 27, color, 800))
        for i, (df, what, c) in enumerate(dfs):
            yy = y + HEAD + ROW * i
            o.append(f'<rect x="{x + 10}" y="{yy}" width="{BW - 20}" height="{ROW - 8}" rx="8" fill="{"#fdecec" if c == RED else "#f6f7f9"}" stroke="{c}" stroke-width="2.5"/>')
            o.append(T(x + 24, yy + 36, f'{df}<tspan dx="10" font-size="19" font-weight="500" fill="#555">{what}</tspan>', 24, c, 700))
            pos[df] = (x + BW if side == "L" else x, yy + (ROW - 8) / 2)
        y += h + GAP
    return o, y


def links(pos, rows):
    """rows = [(IDF, ODF, Join 名稱, 顏色, 名稱放在線上的哪個比例)]"""
    o, tags = [], []
    for a, b, name, c, t in rows:
        (x1, y1), (x2, y2) = pos[a], pos[b]
        o.append(f'<path d="M{x1},{y1} L{x2},{y2}" stroke="{c}" stroke-width="{5 if c == RED else 3.5}" fill="none"/>')
        x, y = x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
        w = sum(23 if ord(ch) > 255 else 13.5 for ch in name) + 22
        tags += [f'<circle cx="{x}" cy="{y}" r="7" fill="#fff" stroke="{c}" stroke-width="4"/>',
                 f'<rect x="{x - w / 2}" y="{y - 46}" width="{w}" height="34" rx="6" fill="#fff" fill-opacity="0.94"/>', T(x, y - 21, name, 23, c, 700, "middle")]
    return o + tags


def page(title, sub, left, right, rows, legend):
    pos, top = {}, 190 + (50 if legend else 0)
    a, y1 = column(XL, top, left, "L", pos)
    b, y2 = column(XR, top, right, "R", pos)
    H = int(max(y1, y2)) + 20
    o = [T(XL, 62, title, 40, "#111", 900), T(XL, 106, sub, 25, "#444"), T(XL, top - 22, "IDF（送出）", 25, GREY, 700), T(XR, top - 22, "ODF（接收）", 25, GREY, 700)]
    x = XL
    for c, s in legend:
        o += [f'<path d="M{x},160 h44" stroke="{c}" stroke-width="6"/>', T(x + 54, 168, s, 24, c, 700)]
        x += 54 + 24 * len(s) + 24
    o += links(pos, rows) + a + b
    return H, (f'<!doctype html><meta charset="utf-8"><style>body{{margin:0;background:#fff}}text{{font-family:"Microsoft JhengHei"}}</style>'
               f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">{"".join(o)}</svg>')


def ours():
    left = [("Burger", "小車", BLACK, [("Evidence-I", "感測結果 ×7", BLACK)]),
            ("ControlDesk", "控制台筆電", BLACK, [("Alarm-I", "警報 0/1", BLACK)]),
            ("AlarmStation", "警報站樹莓派", BLACK, [("Button-I", "大按鈕", BLACK)])]
    right = [("ControlDesk", "控制台筆電", BLACK, [("Verdict-O", "警報等級 ×4", BLACK), ("Ack-O", "有人處理", BLACK)]),
             ("AlarmStation", "警報站樹莓派", BLACK, [("Light-O", "紅燈 0/1", BLACK)])]
    rows = [("Evidence-I", "Verdict-O", "Risk：算警報等級 0–4", BLACK, .5), ("Alarm-I", "Light-O", "Alarm：警報開紅燈", BLACK, .26), ("Button-I", "Ack-O", "Ack：按鈕受理", BLACK, .28)]
    return page("第 1 組現在的接線（Project：Car_project）", "小車撞到 → IoTtalk 算等級 → 控制台開警報 → 紅燈亮 → 有人按大按鈕 → 燈熄。都是整數，已在正式 IoTtalk 跑通。", left, right, rows, [])


def merged():
    left = [("Burger", "小車", BLACK, [("Evidence-I", "感測結果 ×7", BLACK)]),
            ("AlarmStation", "警報站樹莓派", BLACK, [("Button-I", "大按鈕", BLACK)]),
            ("DormLink", "加在 Bot 裡", RED, [("CarReply-I", "收到／認領 ×2", RED), ("PowerUse-I", "餘額、每天用多少", RED)]),
            ("ControlDesk", "控制台筆電", BLACK, [("Alarm-I", "警報 0/1", BLACK), ("CarEvent-I", "警報內容 ×4", RED)]),
            ("DormMeter", "電表", BLUE, [("Balance-I", "餘額 JSON", BLUE)]),
            ("LineBot", "DormBot", BLUE, [("Msg-I", "指令 JSON", BLUE)])]
    right = [("ControlDesk", "控制台筆電", BLACK, [("Verdict-O", "警報等級 ×4", BLACK), ("Ack-O", "有人處理", BLACK), ("CarReply-O", "收到／認領 ×2", RED)]),
             ("AlarmStation", "警報站樹莓派", BLACK, [("Light-O", "紅燈 0/1", BLACK), ("PowerLow-O", "電費 0/1/2", RED)]),
             ("DormLink", "加在 Bot 裡", RED, [("CarEvent-O", "警報內容 ×4", RED)]),
             ("LineBot", "DormBot", BLUE, [("Msg-O", "結果 JSON", BLUE)]),
             ("DormMeter", "電表", BLUE, [("Query-O", "指令 JSON", BLUE)])]
    rows = [("Evidence-I", "Verdict-O", "Risk", BLACK, .5), ("Button-I", "Ack-O", "Ack", BLACK, .5), ("CarReply-I", "CarReply-O", "② CarReply：LINE 認領 → 燈熄", RED, .5),
            ("Alarm-I", "Light-O", "Alarm", BLACK, .22), ("CarEvent-I", "CarEvent-O", "① CarEvent：撞車 → LINE 通知", RED, .36), ("PowerUse-I", "PowerLow-O", "③ PowerLow：電費剩不到 7 天 → 燈閃", RED, .42),
            ("Balance-I", "Msg-O", "你們的 Join 3", BLUE, .42), ("Msg-I", "Query-O", "你們的 Join 2", BLUE, .5)]
    return page("兩組合併後的接線（同一個 Project）", "第 7 組只多一個裝置 DormLink（紅色），原本的兩個裝置、兩條線照舊。", left, right, rows,
                [(BLACK, "第 1 組原本的"), (BLUE, "第 7 組原本的"), (RED, "這次新增的三條線")])


if __name__ == "__main__":
    edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
    here, tmp = Path(__file__).resolve().parent, Path(sys.argv[1])
    for name, f in (("IoTtalk接線圖_第1組現在", ours), ("IoTtalk接線圖_兩組合併後", merged)):
        H, html = f()
        h = tmp / (f.__name__ + ".html")
        h.write_text(html, encoding="utf-8")
        subprocess.run([edge, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp / 'edgeprof'}", f"--window-size={W},{H}", "--hide-scrollbars",
                        f"--screenshot={here / (name + '.png')}", h.as_uri()], capture_output=True, timeout=90, check=True)
        print(name, W, H)
