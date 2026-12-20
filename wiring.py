"""IoTtalk GUI 上的裝置、連線與 join function（本機假 IoTtalk 會照這個檔案運作）。

裝置（Device Model）與 Device Feature
  Burger        小車           IDF  Evidence-I  int x 7   [session, seq, moving, near, impact, stalled, contact]
  ControlDesk   控制台（筆電）  ODF  Verdict-O   int x 4   [session, seq, level, flags]
                               IDF  Alarm-I     int       0 正常、1 警報（給別組的燈）
                               ODF  Ack-O       int       1 = 有人按了「我來處理」
                               IDF  CarEvent-I  int x 4   [事件編號, 等級, 原因, 狀態]（給 DormBot；狀態 1 等待、2 按鈕已認領、3 LINE 已認領）
                               ODF  CarReply-O  int x 2   [事件編號, 種類]（1 = DormBot 收到、2 = LINE 上有人認領）
  AlarmStation  警報站（第二台樹莓派，也是別組裝置的替身）
                               ODF  Light-O     int       0 關、1 亮
                               IDF  Button-I    int       1 = 按下
                               ODF  PowerLow-O  int       1 = 電費偏低（燈慢閃）、0 = 正常
  DormLink      DormBot 多註冊的裝置（dormlink.py，跑在 DormBot 那台）
                               ODF  CarEvent-O  int x 4
                               IDF  CarReply-I  int x 2
  DormLineBot / DormMeter  原本 DormBot 的兩個裝置（Msg-I、Msg-O、Query-O、Balance-I，都是 JSON 字串），不改

連線
  Burger.Evidence-I  --Join_Risk-->  ControlDesk.Verdict-O
  ControlDesk.Alarm-I  ------------>  AlarmStation.Light-O   （別組的燈也接這條）
  AlarmStation.Button-I  ---------->  ControlDesk.Ack-O      （別組的按鈕也接這條）
  ControlDesk.CarEvent-I  --------->  DormLink.CarEvent-O    小車警報 → DormBot 傳 LINE
  DormLink.CarReply-I  ------------>  ControlDesk.CarReply-O  LINE 上認領 → 燈熄
  DormMeter.Balance-I  --Join_PowerLow-->  AlarmStation.PowerLow-O   餘額低於 100 元 → 警報站的燈慢閃
  （DormBot 原本的兩條 Msg-I → Query-O、Balance-I → Msg-O 照舊，不在這個檔案裡）

Evidence-I 的七個數字來自同一個時間窗（小車上的 evidence.py 算好），避免不同 IDF 的新舊資料混在一起。
  session  小車程式每次啟動換一個號碼        seq      每送一次加 1
  moving   正在前進（有速度指令或輪子在轉）   near     前方有東西太近（LiDAR）
  impact   車身突然震一下（IMU）             stalled  叫它走、輪子卻沒動
  contact  車頭觸板被壓下

join 寫成可以直接貼進 IoTtalk GUI 的樣子：不 import、不用全域變數、不存狀態。
"""


def join_risk(ev):
    """警報等級：0 正常、1 快撞了、2 被擋住、3 疑似碰撞、4 確定碰撞。flags 是原因（位元）。"""
    session, seq, moving, near, impact, stalled, contact = [int(x) for x in ev[:7]]
    flags = near * 1 + impact * 2 + stalled * 4 + contact * 8
    if contact:
        level = 4
    elif impact:
        level = 3
    elif stalled:
        level = 2
    elif near and moving:
        level = 1
    else:
        level = 0
    return [session, seq, level, flags]


# ↓ 貼到 IoTtalk GUI 的版本（Join 的函式欄）。GUI 的寫法是 def run(*args)。
# 七維的 IDF 進來時，可能是一個 list（args[0]）、多包一層的 list，也可能被攤開成七個參數；都接。
# 上線前請用 GUI 的 Monitor 看一次實際收到的樣子。
# GUI 的函式不能 import，而且函式一出錯（例如 NameError）整個專案的資料就停了（HW3 實測過），所以資料不對時回傳 None、不讓它出錯。
GUI_JOIN_RISK = '''
def run(*args):
    ev = args
    while len(ev) == 1 and isinstance(ev[0], (list, tuple)):
        ev = ev[0]
    try:
        session, seq, moving, near, impact, stalled, contact = [int(x) for x in ev[:7]]
    except Exception:
        return None
    flags = near * 1 + impact * 2 + stalled * 4 + contact * 8
    if contact:
        level = 4
    elif impact:
        level = 3
    elif stalled:
        level = 2
    elif near and moving:
        level = 1
    else:
        level = 0
    return [session, seq, level, flags]
'''

# ↓ 12/20 在 class.iottalk.tw 實測後「真的在用」的接法（Project: Car_project，連線名稱 Risk）。
# 實測結果：
#   1. IDF 那一欄的函式，回傳值只算「一個值」。上面 GUI_JOIN_RISK 回傳四個數字的 list 放在那裡，
#      ODF 的 y2 = x2 就會出錯（IndexError: tuple index out of range），整個 Project 的資料停掉（Flush 變紅）。
#   2. IDF 函式選 disabled 時，ODF 每一格的函式會收到攤開的七個數字（x1…x7）。
# 所以 IDF 函式 = disabled；Verdict-O 的 y1 = x1（session）、y2 = x2（seq）、
# y3 = carrisk_level（下面第一段）、y4 = carrisk_flags（下面第二段）。四格吃的是同一筆七個數字，不會新舊混在一起。
# 函式名稱是全班共用的；伺服器上還留著一個沒在用的 carrisk_join（第一次試的那份）。
GUI_ODF_LEVEL = '''
def run(*args):
    ev = args
    while len(ev) == 1 and isinstance(ev[0], (list, tuple)):
        ev = ev[0]
    try:
        moving, near, impact, stalled, contact = [int(x) for x in ev[2:7]]
    except Exception:
        return 0
    if contact:
        return 4
    if impact:
        return 3
    if stalled:
        return 2
    if near and moving:
        return 1
    return 0
'''

GUI_ODF_FLAGS = '''
def run(*args):
    ev = args
    while len(ev) == 1 and isinstance(ev[0], (list, tuple)):
        ev = ev[0]
    try:
        near, impact, stalled, contact = [int(x) for x in ev[3:7]]
    except Exception:
        return 0
    return near * 1 + impact * 2 + stalled * 4 + contact * 8
'''


LOW_BALANCE = 100       # 元；和 DormBot 的低餘額門檻相同


def join_power_low(data):
    """DormMeter 的 Balance-I（JSON 字串，裡面有 "balance": 812.5）→ 1 偏低、0 正常；看不懂或查詢失敗 → None（不改燈）。"""
    s = data
    while isinstance(s, (list, tuple)) and len(s) == 1:
        s = s[0]
    try:
        s = str(s)
        if '"ok":false' in s.replace(" ", ""):
            return None
        j = s.index(":", s.index('"balance"')) + 1
        k = j
        while k < len(s) and s[k] in " -.0123456789":
            k += 1
        return 1 if float(s[j:k]) < 100 else 0
    except Exception:
        return None


# ↓ 貼到 IoTtalk GUI 的版本（DormMeter.Balance-I → AlarmStation.PowerLow-O 那條線）。
# 不用 import json（不確定 GUI 能不能 import），直接從字串裡找 "balance" 後面的數字。
GUI_JOIN_POWER_LOW = '''
def run(*args):
    s = args
    while isinstance(s, (list, tuple)) and len(s) == 1:
        s = s[0]
    try:
        s = str(s)
        if '"ok":false' in s.replace(" ", ""):
            return None
        j = s.index(":", s.index('"balance"')) + 1
        k = j
        while k < len(s) and s[k] in " -.0123456789":
            k += 1
        return 1 if float(s[j:k]) < 100 else 0
    except Exception:
        return None
'''

LEVEL_NAME = ["正常", "快撞了", "被擋住", "疑似碰撞", "確定碰撞"]
FLAG_NAME = [(1, "前方太近"), (2, "車身震動"), (4, "沒有前進"), (8, "觸板壓下")]


def reasons(flags):
    return [name for bit, name in FLAG_NAME if int(flags) & bit]


LINKS = [
    dict(name="Join_Risk（算警報等級）", ins=[("Burger", "Evidence-I")], outs=[("ControlDesk", "Verdict-O")], fn=join_risk),
    dict(name="Alarm（警報 → 燈）", ins=[("ControlDesk", "Alarm-I")], outs=[("AlarmStation", "Light-O")], fn=None),
    dict(name="Ack（按鈕 → 認領）", ins=[("AlarmStation", "Button-I")], outs=[("ControlDesk", "Ack-O")], fn=None),
    dict(name="CarEvent（小車警報 → DormBot）", ins=[("ControlDesk", "CarEvent-I")], outs=[("DormLink", "CarEvent-O")], fn=None),
    dict(name="CarReply（DormBot 收到／LINE 認領）", ins=[("DormLink", "CarReply-I")], outs=[("ControlDesk", "CarReply-O")], fn=None),
    dict(name="Join_PowerLow（電費偏低 → 燈慢閃）", ins=[("DormMeter", "Balance-I")], outs=[("AlarmStation", "PowerLow-O")], fn=join_power_low),
]
