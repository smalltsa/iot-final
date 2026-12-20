"""自動測試：判斷邏輯 + 整條路（假小車 → 假 IoTtalk → 控制台 → 警報站 → 認領），以及和 DormBot 的連線。不需要車、不會真的傳 LINE。
用法：python test_all.py        （或 pytest test_all.py）
"""
import datetime
import math
import os
import tempfile
import time

import requests

import mock_iottalk
from alarm_station import AlarmStation
from control_desk import ControlDesk, Line, serve
import dormlink
from dormlink import DormLink, daily_use, event_text, parse_claim, photo_url, power_level, power_text
from evidence import EvidenceBuilder, Resend, merge_evidence, to_evidence
from sim_car import SimCar
import wiring
from wiring import GUI_JOIN_RISK, GUI_ODF_FLAGS, GUI_ODF_LEVEL, GUI_ODF_POWER, join_power, join_risk, reasons

HOST = os.environ.get("IOT_TEST_HOST", "127.0.0.1")    # 宿舍桌機用 [::1]（那台的 127.0.0.1 會被隨機斷線）


# ---------- 判斷邏輯 ----------
def test_join_levels():
    lv = lambda moving, near, impact, stalled, contact: join_risk([7, 1, moving, near, impact, stalled, contact])[2]
    assert lv(1, 0, 0, 0, 0) == 0
    assert lv(0, 1, 0, 0, 0) == 0          # 停著、旁邊有東西：不算
    assert lv(1, 1, 0, 0, 0) == 1
    assert lv(1, 0, 0, 1, 0) == 2
    assert lv(0, 0, 1, 0, 0) == 3
    assert lv(1, 1, 1, 1, 1) == 4          # 觸板最優先
    assert join_risk([7, 9, 1, 1, 0, 0, 1]) == [7, 9, 4, 1 + 8]
    assert reasons(1 + 8) == ["前方太近", "觸板壓下"]


def test_gui_join_same_as_local():
    """貼到 GUI 的那份文字，結果要和 wiring.join_risk 一樣（一個 list 或攤開的七個參數都可以）。"""
    ns = {}
    exec(GUI_JOIN_RISK, ns)
    for bits in range(32):
        ev = [3, bits] + [(bits >> k) & 1 for k in range(5)]
        assert ns["run"](ev) == join_risk(ev) == ns["run"](*ev)
        assert ns["run"]([ev]) == join_risk(ev)          # 多包一層也可以
    assert ns["run"]([1, 2]) is None and ns["run"]() is None and ns["run"](None) is None
    assert ns["run"]([1, 2, None, 0, 0, 0, 0]) is None        # 資料不對：回傳 None，不能出錯（出錯會讓整個專案停掉）


def test_gui_odf_functions_same_as_local():
    """正式 IoTtalk 上實際在用的兩個 ODF 函式（y3 等級、y4 原因），結果要和 wiring.join_risk 一樣。"""
    lv, fl = {}, {}
    exec(GUI_ODF_LEVEL, lv)
    exec(GUI_ODF_FLAGS, fl)
    for bits in range(32):
        ev = [3, bits] + [(bits >> k) & 1 for k in range(5)]
        want = join_risk(ev)
        assert [lv["run"](*ev), fl["run"](*ev)] == want[2:] == [lv["run"](ev), fl["run"](ev)]
        assert [lv["run"](*[float(x) for x in ev]), fl["run"](*[float(x) for x in ev])] == want[2:]     # 數字變成 float 也一樣
    for bad in ((), (None,), (1, 2), (1, 2, None, 0, 0, 0, 0)):
        assert lv["run"](*bad) == 0 and fl["run"](*bad) == 0        # 資料不對：回 0，不能出錯（出錯會讓整個 Project 停掉）


def scan(front, n=360):
    return [front if min(i, n - i) <= 20 else 2.0 for i in range(n)], 0.0, 2 * math.pi / n


def test_evidence_near_needs_three_frames_and_ignores_invalid():
    b = EvidenceBuilder()
    for _ in range(2):
        b.update_scan(*scan(0.18), range_min=0.12)
    assert b.snapshot(0)["near"] == 0
    b.update_scan(*scan(0.18), range_min=0.12)
    assert b.snapshot(0)["near"] == 1
    b.update_scan(*scan(0.12), range_min=0.12)       # 剛好等於 range_min 是有效的點
    assert b.front_min == 0.12
    b.update_scan(*scan(0.0), range_min=0.0)         # range_min 是 0 時，0 還是量不到
    assert b.front_min == 2.0
    b.update_scan(*scan(0.0), range_min=0.12)        # 0 = 量不到，不能當成「很近」
    assert b.snapshot(0)["near"] == 0 and b.front_min == 2.0      # 正前方量不到，只剩 21–30 度的 2.0 m
    side = [0.1 if 80 <= i <= 100 else 2.0 for i in range(360)]     # 側面的牆不算
    for _ in range(5):
        b.update_scan(side, 0.0, 2 * math.pi / 360, range_min=0.05)
    assert b.snapshot(0)["near"] == 0


def test_evidence_impact_stall_contact():
    b = EvidenceBuilder()
    for _ in range(50):
        b.update_imu(0.1, -0.1)
    assert b.snapshot(0)["impact"] == 0
    b.update_imu(12.0, 0.0)
    assert b.snapshot(0)["impact"] == 1
    assert b.snapshot(0.5)["impact"] == 1 and b.snapshot(1.5)["impact"] == 1    # 震一下之後維持 2 秒（四筆）
    assert b.snapshot(2.1)["impact"] == 0
    b.update_imu(float("nan"), 0.0); b.update_imu(0.0, float("inf"))            # 壞掉的數值不能讓之後都偵測不到
    b.update_imu(12.0, 0.0)
    assert b.snapshot(3.0)["impact"] == 1 and b.snapshot(5.1)["impact"] == 0
    b.update_cmd(0.1, 0.0)
    assert b.snapshot(5.0)["stalled"] == 0                           # 完全沒收到輪速：不能說它被擋住
    for k in range(13):                                              # 輪速一直回報 0
        b.update_odom(0.0, 5.0 + 0.1 * k)
        if k == 5:
            assert b.snapshot(5.5)["stalled"] == 0                   # 還不到 1 秒
    assert b.snapshot(6.25)["stalled"] == 1
    assert b.snapshot(7.5)["stalled"] == 0                           # 輪速斷了 1 秒以上：不判斷
    g = EvidenceBuilder()                                            # 輪速中間斷過（0 秒、0.99 秒各一筆）：要重新計時
    g.update_cmd(0.1, 0.0); g.update_odom(0.0, 0.0); g.snapshot(0.5); g.update_odom(0.0, 0.99)
    assert g.snapshot(1.0)["stalled"] == 0
    b.update_odom(0.1, 7.6)
    assert b.snapshot(7.7)["stalled"] == 0
    b.update_cmd(-0.1, 8.0); b.update_odom(-0.1, 8.0)                # 倒車不算「往前」
    assert b.snapshot(8.1)["moving"] == 0
    b.update_cmd(0.0, 8.2); b.update_odom(0.0, 8.2)
    b.update_contact(True); b.update_contact(False)                  # 很短的一下也要留到下一次送出
    s = b.snapshot(9.0)
    assert s["contact"] == 1 and b.snapshot(10.9)["contact"] == 1 and b.snapshot(11.1)["contact"] == 0
    f = EvidenceBuilder()                                            # 輪速回報過 0.1 之後就斷了：不能一直算「在前進」
    f.update_odom(0.1, 0.0)
    assert f.snapshot(0.2)["moving"] == 1 and f.snapshot(5.0)["moving"] == 0
    assert to_evidence(5, 6, s) == [5, 6, 0, 0, 0, 0, 1]
    # 還沒送出去的碰撞不能被下一筆正常資料蓋掉
    assert merge_evidence([5, 6, 1, 1, 1, 0, 1], [5, 7, 0, 0, 0, 0, 0]) == [5, 7, 0, 0, 1, 0, 1]
    assert merge_evidence([5, 6, 1, 0, 0, 1, 0], [5, 7, 1, 1, 0, 0, 0]) == [5, 7, 1, 1, 0, 1, 0]


JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64


def test_evidence_pushing_with_spinning_wheels():
    """12/19 實車：頂在牆腳、輪子空轉（輪速照樣有），只看輪速判不出「被擋住」。改看 LiDAR 距離有沒有再縮短。"""
    b = EvidenceBuilder()
    t = 0.0
    for d in (0.40, 0.33, 0.26, 0.19, 0.16):                        # 正常靠近：每 0.5 秒近幾公分，輪速正常
        b.update_scan(*scan(d), range_min=0.12); b.update_cmd(0.1, t); b.update_odom(0.1, t)
        assert b.snapshot(t)["stalled"] == 0
        t += 0.5
    for k in range(4):                                               # 頂住了：距離停在 0.14，輪子還在轉
        b.update_scan(*scan(0.14), range_min=0.12); b.update_cmd(0.1, t); b.update_odom(0.1, t)
        s = b.snapshot(t)
        assert s["stalled"] == (1 if k == 3 else 0), (k, s)          # 第 1.5 秒才算
        t += 0.5
    b.update_cmd(0.0, t)                                             # 指令停了就不算
    assert b.snapshot(t)["stalled"] == 0
    c = EvidenceBuilder()                                            # 離得還遠（0.30）慢慢開：距離不變也不算
    for k in range(8):
        c.update_scan(*scan(0.30), range_min=0.12); c.update_cmd(0.1, 0.5 * k); c.update_odom(0.1, 0.5 * k)
    assert c.snapshot(4.0)["stalled"] == 0
    d = EvidenceBuilder()                                            # 前方量不到（太近或太遠）：不判斷
    for k in range(8):
        d.update_scan(*scan(0.0), range_min=0.12); d.update_cmd(0.1, 0.5 * k); d.update_odom(0.1, 0.5 * k)
    assert d.snapshot(4.0)["stalled"] == 0


def test_desk_state_machine():
    """控制台的警報流程，不連網路：直接餵等級和時間。"""
    line = Line(dry=True)
    d = ControlDesk("http://127.0.0.1:1", line, public_url="https://example.invalid", photos_dir=tempfile.mkdtemp(),
                    clear_s=3.0, photo_wait_s=1.5, settle_s=1.0)
    d.on_ack(99.0)                                        # 沒有警報時按按鈕：沒事
    d.on_verdict([1, 0], 99.5)                            # 長度不對的資料：不理它
    d.on_verdict([[1, 1, 3, 2]], 100.0)                   # 3 級（多包一層也可以）：開警報、燈要亮，但先等一下再通知
    assert d.alarm["level"] == 3 and d.light_want == 1 and d._notify_if_ready(100.5) is None
    d.on_ack(100.2)                                       # 警報剛開 0.2 秒就來的按鈕：是之前按的，不算
    assert not d.alarm["acked"] and d.light_want == 1
    d.on_verdict([1, 2, 4, 10], 100.6)                    # 馬上升到 4 級：等照片
    assert d._notify_if_ready(100.7) is None
    first = d.on_photo(JPEG, 100.8)
    d.on_photo(JPEG, 100.85)                              # 觸板彈跳多拍的一張：不留
    text, url = d._notify_if_ready(100.9)                 # 照片到了：只有這一則，而且是 4 級
    assert url.endswith(first)
    assert "等級 4" in text and url.startswith("https://example.invalid/photos/") and d.pending_photo is None
    d.on_verdict([1, 3, 4, 8], 101.0)
    assert d._notify_if_ready(105.0) is None              # 同一筆警報不重複通知
    d.on_ack(106.0)
    assert d.alarm["acked"] and d.light_want == 0
    d.on_verdict([1, 4, 0, 0], 107.0); d._clear_if_done(109.0)
    assert d.alarm is not None                            # 回到正常還不到 3 秒
    d._clear_if_done(110.1)
    assert d.alarm is None and len(d.history) == 1

    d.on_verdict([1, 5, 2, 4], 120.0)                     # 第二筆：2 級，過了等待時間送一則
    assert d._notify_if_ready(120.5) is None and "等級 2" in d._notify_if_ready(121.1)[0]
    d.on_verdict([1, 6, 4, 8], 130.0)                     # 很久以後才升到 4 級：再通知一次；沒有照片就只有文字
    assert d._notify_if_ready(130.5) is None
    text, url = d._notify_if_ready(131.6)
    assert "等級 4" in text and url is None               # 上一筆用過的照片不會被拿來用
    d.on_verdict([1, 7, 0, 0], 140.0); d._clear_if_done(150.0)
    assert d.alarm is not None and not d.alarm["acked"]   # 沒人認領就一直留著
    d.on_ack(151.0); d._clear_if_done(151.1)
    assert d.alarm is None

    early = d.on_photo(JPEG, 160.0)                       # 照片比判斷結果早到：下一筆 4 級用它，而且只用一次
    d.on_verdict([1, 8, 4, 8], 160.5)
    assert d.alarm["photo"] == early and d.pending_photo is None and d._notify_if_ready(160.5)[1].endswith(early)
    d.on_ack(162.0); d.on_verdict([1, 9, 0, 0], 163.0); d._clear_if_done(166.1)
    d.on_verdict([1, 10, 4, 8], 167.0)                    # 7 秒後再撞：不能拿到上一筆的照片
    assert d.alarm["id"] == 4 and d.alarm["photo"] is None
    d.on_ack(168.0); d.on_verdict([1, 11, 0, 0], 169.0)
    d.on_verdict([1, 12, 3, 2], 170.0)                    # 認領後等級回到過正常，1 秒後又出事：算新的一筆
    assert d.alarm["id"] == 5 and not d.alarm["acked"] and d.light_want == 1 and len(d.history) == 4
    d.on_ack(171.0); d.on_verdict([1, 13, 4, 10], 171.5)  # 認領了但等級一直沒降下來：還是同一筆，不再通知
    assert d.alarm["id"] == 5 and d.alarm["level"] == 4 and d._notify_if_ready(180.0) is None


def test_resend_after_outage():
    """斷線幾秒、中間撞了又彈開：恢復後不能只有一筆帶著碰撞（控制台可能剛好沒讀到）。"""
    r = Resend(hold_s=2.0)
    quiet = [7, 20, 0, 0, 0, 0, 0]
    assert r.apply(quiet, 10.0) == quiet                             # 平常：不動
    r.delivered_late([7, 19, 1, 1, 0, 0, 0], 10.0)                   # 補送的那筆沒有碰撞類的 1：不用多送
    assert r.apply(quiet, 10.5) == quiet
    r.delivered_late([7, 21, 1, 1, 0, 1, 1], 11.0)                   # 補送成功，裡面有「被擋住」和「觸板」
    assert r.apply([7, 22, 0, 1, 0, 0, 0], 11.5) == [7, 22, 0, 1, 0, 1, 1]      # 之後的每一筆都帶著，其他欄位用新的
    assert r.apply([7, 25, 0, 0, 1, 0, 0], 12.9) == [7, 25, 0, 0, 1, 1, 1]
    assert r.apply(quiet, 13.0) == quiet and r.ev is None            # 滿 2 秒：結束


class FakeDev:
    """假的 IoTtalk 裝置：pull 照劇本回傳（"err" = 這次讀失敗），push 記下來。"""
    state = "RESUME"

    def __init__(self, script):
        self.script, self.pushed = {k: list(v) for k, v in script.items()}, []

    def register(self, tries=None):
        pass

    def pull(self, df):
        v = self.script[df].pop(0) if self.script.get(df) else None
        if v == "err":
            raise RuntimeError("連不上")
        return v

    def push(self, df, data):
        self.pushed.append((df, list(data)))
        return True

    def deregister(self):
        pass


def test_desk_restart_and_network():
    """12/20 Codex 審查出來的三件事，不連網路。"""
    def desk(script):
        d = ControlDesk("http://127.0.0.1:1", Line(dry=True), photos_dir=tempfile.mkdtemp(), min_ack_s=0.0)
        d.dev = FakeDev(script)
        d._baseline = {"Verdict-O", "Ack-O", "CarReply-O"}           # = start() 做的事（不開執行緒）
        for df in sorted(d._baseline):
            d._pull(df)
        return d

    # 1. 啟動時剛好讀失敗：之後第一次讀到的還是「上次留下的舊資料」，不能開警報、舊的按鈕也不能算
    d = desk({"Verdict-O": ["err", [9, 9, 4, 8], [9, 10, 4, 8]], "Ack-O": ["err", None, [1]]})
    d.step(100.0)
    assert d.alarm is None                                           # 舊的 4 級：丟掉
    d.step(100.5)
    assert d.alarm is not None and d.alarm["level"] == 4             # 這筆才是新的
    d.step(101.0)
    assert not d.alarm["acked"]                                      # 舊的按鈕：丟掉，不能把新警報關掉
    # 啟動時讀成功的話，之後的第一筆就要算
    d = desk({"Verdict-O": [[9, 9, 4, 8], [9, 10, 2, 4]]})
    d.step(100.0)
    assert d.alarm is not None and d.alarm["level"] == 2

    # 2. 燈的值沒變也要定時再送（警報站重開後伺服器上可能沒有值）
    d = desk({})
    for t in (100.0, 100.2, 101.0, 102.1, 102.3):
        d.step(t)
    assert [p for p in d.dev.pushed if p[0] == "Alarm-I"] == [("Alarm-I", [0]), ("Alarm-I", [0])]

    # 3. 上一筆已受理、等級也降下來了，但還沒過 3 秒就又撞：這張照片是下一筆的
    d = desk({})
    first = d.on_photo(JPEG, 199.5)
    d.on_verdict([1, 1, 4, 8], 200.0)
    d.on_ack(201.0); d.on_verdict([1, 2, 0, 0], 202.0)
    second = d.on_photo(JPEG, 203.0)
    d.on_verdict([1, 3, 4, 8], 203.3)
    assert d.alarm["id"] == 2 and d.alarm["photo"] == second and d.history[-1]["photo"] == first


def test_station_button():
    """按鈕：燈沒亮時不送；送失敗要講，不能印「已送出」。"""
    st = AlarmStation("http://127.0.0.1:1")
    st.dev = FakeDev({})
    assert st.press() == "idle" and st.dev.pushed == []              # 沒有警報：不送
    st.light = 1
    assert st.press() == "ack" and st.dev.pushed == [("Button-I", [1])]
    st.dev.push = lambda df, data: False                             # 專案暫停中
    assert st.press() == "fail"

    def boom(df, data):
        raise RuntimeError("連不上")
    st.dev.push = boom
    assert st.press() == "fail"


# ---------- 整條路 ----------
def wait(cond, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_end_to_end():
    port, desk_port = 19999, 18000
    mock_iottalk.serve(port)
    server = f"http://{HOST}:{port}"
    lights = []
    line = Line(dry=True)
    desk = ControlDesk(server, line, public_url="https://example.invalid", photos_dir=tempfile.mkdtemp(), clear_s=0.5,
                       photo_wait_s=1.0, settle_s=0.3, min_ack_s=0.1)
    desk.start(tries=3)
    serve(desk, desk_port)
    station = AlarmStation(server, lights.append)
    station.start(tries=3)
    car = SimCar(server, f"http://{HOST}:{desk_port}", push_s=0.2)
    car.start(tries=3)
    try:
        def scene(name, sec):
            car.set_scene(name)
            for _ in range(int(sec / 0.1)):
                car.tick(0.1)
                time.sleep(0.03)

        scene("normal", 1.0)
        assert wait(lambda: desk.view()["car_online"]) and desk.view()["level"] == 0 and desk.view()["alarm"] is None

        scene("near", 1.5)                                    # 等級 1：不開警報、不傳 LINE
        assert wait(lambda: desk.view()["level"] == 1)
        assert desk.view()["alarm"] is None and line.sent == [] and lights == []

        scene("normal", 0.5)
        scene("blocked", 2.5)                                 # 等級 2：開警報、燈亮、LINE 一則
        assert wait(lambda: desk.view()["alarm"] is not None)
        assert desk.view()["alarm"]["level"] == 2 and "沒有前進" in desk.view()["alarm"]["reasons"]
        assert wait(lambda: lights == [1]) and wait(lambda: len(line.sent) == 1)
        assert "等級 2" in line.sent[0]["text"] and line.sent[0]["image"] is None

        scene("stop", 1.0)                                    # 沒人認領：等級回到 0，警報還在
        assert desk.view()["level"] == 0 and desk.view()["alarm"] is not None and not desk.view()["alarm"]["acked"]

        station.press()                                       # 認領：燈熄、顯示已受理，之後這筆結束
        assert wait(lambda: lights == [1, 0])
        assert wait(lambda: desk.view()["alarm"] is None and len(desk.view()["history"]) == 1)
        assert desk.view()["history"][0]["acked"]

        scene("normal", 0.5)
        scene("crash", 2.0)                                   # 等級 4：新警報，LINE 附照片
        assert wait(lambda: desk.view()["alarm"] is not None and desk.view()["alarm"]["level"] == 4)
        assert wait(lambda: len(line.sent) == 2)
        assert "等級 4" in line.sent[1]["text"] and line.sent[1]["image"].startswith("https://example.invalid/photos/")
        assert desk.view()["alarm"]["photo"] and wait(lambda: lights == [1, 0, 1])
        assert len(line.sent) == 2                            # 同一筆警報不重複通知

        station.press(); scene("stop", 2.8)                   # 觸板的 1 會維持 2 秒，之後等級才回到 0
        assert wait(lambda: desk.view()["alarm"] is None and len(desk.view()["history"]) == 2)
        station.press()                                       # 沒有警報時按按鈕：沒事
        time.sleep(0.5)
        assert desk.view()["alarm"] is None and len(line.sent) == 2
    finally:
        car.stop(); station.stop(); desk.stop()


# ---------- 和 DormBot 的連線 ----------
def use_rows(balance, daily, days=7, end=1_800_000_000.0):
    """假的過去紀錄：每天用 daily 元，最後剩 balance。"""
    return [(end - 86400 * d, balance + daily * d) for d in range(days, -1, -1)]


def test_power_rule():
    """電費等級：一天 20 元 → 剩 140 以下閃、低於 70 更急。貼到 GUI 的函式、假 IoTtalk、DormLink 三邊要一樣；壞資料不能出錯。"""
    ns = {}
    exec(GUI_ODF_POWER, ns)
    run = ns["run"]
    cases = [(500, 20, 0), (140.5, 20, 0), (140, 20, 1), (70, 20, 1), (69.9, 20, 2), (0, 20, 2), (-3, 20, 2),
             (140, 50, 2), (300, 50, 1), (30, 2, 0),                       # 用得多的人早一點提醒，用得少的晚一點
             (101, 0, 0), (100, 0, 1), (49, 0, 2)]                         # 還不知道每天用多少：先用 100 元當 7 天份
    for balance, daily, want in cases:
        assert run(balance, daily) == run([balance, daily]) == run([[balance, daily]]) == want, (balance, daily)
        assert join_power([balance, daily]) == [want] and power_level(balance, daily) == want, (balance, daily)
    assert run() == run(None) == run("abc", 1) == run([]) == 0


def test_daily_use():
    """從過去的餘額紀錄推每天用多少：儲值不算、超過 7 天的不看、不到一天先不算。"""
    assert daily_use(use_rows(140, 20)) == 20
    assert daily_use(use_rows(100, 20, days=30)) == 20
    day = 86400
    assert daily_use([(0, 100), (day, 80), (2 * day, 560), (3 * day, 540)]) == 20      # 第二天儲值 500：那一段不算
    assert daily_use([(0, 100), (day, 500), (2 * day, 900)]) == 0                      # 每一段都有儲值：看不出來
    old_heavy = [(d * day, 5000 - 100 * d) for d in range(10)] + [((10 + d) * day, 4000 - 10 * d) for d in range(8)]
    assert daily_use(old_heavy) == 10                                      # 以前用得兇，最近 7 天省：看最近的
    assert daily_use([]) == 0 and daily_use([(0, 100)]) == 0 and daily_use([(0, 100), (day / 2, 80)]) == 0
    assert daily_use([("2026-12-18 20:00:00", 100), ("2026/12/20 20:00:00", 60), ("2026-12-19 20:00:00", None)]) == 20
    assert daily_use([(datetime.datetime(2026, 12, 20), 60), (datetime.datetime(2026, 12, 18), 100)]) == 20     # 順序反過來也可以
    assert daily_use([(datetime.date(2026, 12, 18), 100), (datetime.date(2026, 12, 20), 60)]) == 20
    assert daily_use([(t * 1000, b) for t, b in use_rows(140, 20)]) == 20                                      # 毫秒
    assert "135 元" in power_text(135, 20) and "6 天" in power_text(135, 20) and "請快加值" in power_text(60, 20)
    assert "天" not in power_text(90, 0)


def test_dormlink_power():
    """link.power：變嚴重才提醒一次；送失敗會重送，而且不影響小車事件；壞資料不會讓 Bot 當掉。"""
    got = []
    link = DormLink("http://127.0.0.1:1", got.append, power_resend_s=30)
    link.dev = FakeDev({})
    sent = lambda: [d for df, d in link.dev.pushed if df == "PowerUse-I"]
    assert link.power(500, use_rows(500, 20)) is None
    assert "記得加值" in link.power(135, use_rows(135, 20)) and link.power(130, use_rows(130, 20)) is None       # 同一級只提醒一次
    assert "請快加值" in link.power(60, use_rows(60, 20))
    assert link.power(560, use_rows(560, 20)) is None and "記得加值" in link.power(120, use_rows(120, 20))       # 儲值後又偏低：再提醒
    assert link.power("abc") is None and link.power(None) is None and link.power(float("nan")) is None       # 餘額看不懂：這筆不算
    for bad in (None, [("亂打", 1)], [(1, 2, 3)], [(datetime.datetime.min, 1)], [(0, float("nan")), (99999, 1)]):      # 紀錄看不懂：照樣送餘額
        link._power = None
        link.power(120, bad)
        assert link._power == [120.0, 0.0], bad
    link.power(120, use_rows(120, 20))
    link.step(100.0); link.step(101.0)
    assert sent() == [[120.0, 20.0]]                                        # 只送最新的一筆，不會每一輪都送
    link.step(131.0)
    assert len(sent()) == 2                                                 # 30 秒後重送
    ok_push = link.dev.push

    def boom(df, data):
        if df == "PowerUse-I":
            raise RuntimeError("連不上")
        return ok_push(df, data)
    link.dev.push = boom
    link.power(60, use_rows(60, 20))
    link.dev.script["CarEvent-O"] = [[531042, 4, 8, 1]]
    link.step(140.0)
    assert len(got) == 1 and ("CarReply-I", [531042, 1]) in link.dev.pushed      # 電費送不出去，小車事件照樣處理
    link.dev.push = ok_push
    link.step(141.0)
    assert len(sent()) == 2
    link.step(145.5)
    assert sent()[-1] == [60.0, 20.0]


def test_dormlink_no_lost_event():
    """12/20 Codex 審查：回覆送不出去、推播失敗、Bot 重開，都不能漏掉撞車通知。"""
    got, fail = [], [0]

    def on_event(ev):
        if fail[0]:
            fail[0] -= 1
            raise RuntimeError("LINE 連不上")
        got.append((ev["eid"], ev["status"]))

    def new(*events):
        got.clear()
        link = DormLink("http://127.0.0.1:1", on_event)
        link.dev = FakeDev({"CarEvent-O": [list(e) for e in events]})
        return link
    link = new([531042, 4, 8, 1])
    link.dev.push = lambda df, data: (_ for _ in ()).throw(RuntimeError("連不上"))
    link.step(100.0)
    assert got == [(531042, 1)]                                             # 回覆送不出去，通知照樣推播
    assert link.claim()[0]                                                  # 而且可以認領
    link = new([531042, 4, 8, 1])
    fail[0] = 2
    link.step(100.0); link.step(100.2); link.step(102.1)
    assert got == []
    link.step(104.2); link.step(106.5)
    assert got == [(531042, 1)]                                             # 失敗兩次，第三次成功，之後不重複
    link = new([531042, 4, 8, 1], [531042, 4, 8, 3], [600000, 4, 8, 1])
    link.step(1.0); link.step(2.0); link.step(3.0)
    assert got == [(531042, 1), (531042, 3), (600000, 1)]
    link = new([531042, 4, 8, 2])                                           # Bot 剛開，伺服器上是上次處理完的：不說
    link.step(1.0)
    assert got == [] and not link.claim()[0]


def test_station_red_first():
    """讀電費卡住或失敗時，紅燈已經亮了。"""
    lights = []
    st = AlarmStation("http://127.0.0.1:1", lights.append, on_power=lambda level: None)
    st.dev = FakeDev({"Light-O": [[1]]})
    pull = st.dev.pull

    def slow(df):
        if df == "PowerLow-O":
            assert lights == [1], "紅燈要先亮"
            raise RuntimeError("逾時")
        return pull(df)
    st.dev.pull = slow
    st.step()
    assert lights == [1]


def test_station_power_light():
    """一顆燈：慢閃 / 快閃，小車恆亮優先。兩顆燈：電費閃 / 恆亮，小車那顆不受影響。"""
    one, two, power = [], [], []
    a, b = AlarmStation("http://127.0.0.1:1", one.append), AlarmStation("http://127.0.0.1:1", two.append, on_power=power.append)
    for st in (a, b):
        st.dev = FakeDev({})

        def put(**kw):
            st.dev.script.update({k.replace("_", "-"): [[v]] for k, v in kw.items()})
            st.step()
        put(PowerLow_O=1)
        put(PowerLow_O=2)
        put(Light_O=1)                                   # 電費快用完時小車又撞了
        assert st.press() == "ack"                       # 按鈕先算小車的
        put(Light_O=0)
        assert st.press() == "low"                       # 再按才是電費「知道了」
        put(PowerLow_O=1); put(PowerLow_O=2)             # 儲值一點又用掉：重新提醒
        put(PowerLow_O=0)
    assert one == [2, 3, 1, 3, 0, 3, 0]
    assert two == [1, 0] and power == [1, 2, 0, 2, 0]


def test_dormlink_text():
    assert dormlink.LEVEL_NAME == wiring.LEVEL_NAME and dormlink.FLAG_NAME == wiring.FLAG_NAME     # 兩邊各有一份，要一樣
    for s in ("處理", "我來處理", " 我處理 ", "我來處理一下", "沒問題，我處理", "沒問題我處理", "沒事我處理", "處理了", "我来处理", "處理，10 分鐘後到"):
        assert parse_claim(s) == 0, s
    for s in ("處理 531042", "我來處理 531042", "處理#531042", "處理531042", "處理：531042", "處理 # 531042"):
        assert parse_claim(s) == 531042, s
    for s in ("查詢", "", None, "沒空處理", "不要處理", "無法處理", "誰要處理", "沒有人處理", "有人處理了嗎", "要處理嗎？", "處理?", "怎麼處理", "如何處理", "處理不了", "我處理不了", "處理費多少", "我沒有時間處理", "處理了沒", "誰能幫忙處理", "我無法馬上處理", "不是我處理"):
        assert parse_claim(s) is None, s
    ev = dict(eid=531042, level=4, flags=8 + 16, status=1)
    assert "等級 4 確定碰撞" in event_text(ev) and "觸板壓下" in event_text(ev) and "回覆「處理」" in event_text(ev)
    assert photo_url(ev, "https://x.example/") == "https://x.example/photos/e/531042.jpg" and photo_url(ev, None) is None
    assert photo_url(dict(ev, flags=8), "https://x.example") is None
    assert "現場" in event_text(dict(ev, status=2)) and "LINE" in event_text(dict(ev, status=3))


def test_desk_car_event():
    """控制台給 DormBot 的事件和 DormBot 的回覆，不連網路。"""
    d = ControlDesk("http://127.0.0.1:1", Line(dry=True), photos_dir=tempfile.mkdtemp(), settle_s=1.0, photo_wait_s=1.5)
    assert d.event_want == [0, 0, 0, 0]
    d.on_verdict([1, 1, 3, 2], 100.0)
    eid = d.alarm["eid"]
    assert d.event_want == [0, 0, 0, 0]                   # 還在等（可能馬上升級）：先不送
    d.on_verdict([1, 2, 4, 10], 100.3)
    d.on_photo(JPEG, 100.5)
    assert d._notify_if_ready(100.6) is not None
    assert d.event_want == [eid, 4, 10 + 16, 1]           # 只送一次，而且是 4 級、有照片
    assert d.photo_by_eid(eid) == d.alarm["photo"] and d.photo_by_eid(eid + 1) is None
    d.on_car_reply([eid + 1, 2], 101.0)                   # 編號不對的認領：不理
    d.on_car_reply([eid], 101.0); d.on_car_reply(None, 101.0); d.on_car_reply(["x", 2], 101.0)      # 壞資料：不能出錯
    assert not d.alarm["acked"] and not d.alarm["bot_seen"]
    d.on_car_reply([[eid, 1]], 101.2)                     # Bot 收到了：不算認領
    assert d.alarm["bot_seen"] and not d.alarm["acked"] and d.light_want == 1
    d.on_car_reply([eid, 2], 102.0)                       # LINE 認領：燈熄
    assert d.alarm["acked"] and d.alarm["ack_by"] == "LINE" and d.light_want == 0 and d.event_want == [eid, 4, 26, 3]
    d.on_ack(103.0)                                       # 之後再按實體按鈕：不變
    assert d.alarm["ack_by"] == "LINE" and d.view()["alarm"]["eid"] == eid
    d.on_verdict([1, 3, 0, 0], 104.0); d._clear_if_done(108.0)

    d.on_verdict([1, 4, 2, 4], 110.0)                     # 第二筆：實體按鈕認領
    eid2 = d.alarm["eid"]
    d.on_car_reply([eid, 2], 110.6)                       # 上一筆的舊認領：不能把這一筆關掉
    assert not d.alarm["acked"]
    assert d._notify_if_ready(111.1) is not None and d.event_want == [eid2, 2, 4, 1]
    d.on_ack(112.0)
    assert d.alarm["ack_by"] == "現場按鈕" and d.event_want == [eid2, 2, 4, 2]
    d.on_verdict([1, 5, 0, 0], 113.0); d._clear_if_done(117.0)

    d.on_verdict([1, 6, 2, 4], 120.0)                     # 第三筆：還沒通知就被按掉 → DormBot 那邊什麼都不用知道
    d.on_ack(120.6)
    assert d.alarm["acked"] and d._notify_if_ready(125.0) is None and d.event_want == [eid2, 2, 4, 2]


def test_dorm_end_to_end():
    """整條路加上 DormBot：撞到 → DormBot 收到事件 → LINE 認領 → 紅燈熄；電費偏低 → 電費燈閃 → 按鈕 = 知道了。兩顆燈互不影響。"""
    port, desk_port = 19998, 18001
    mock_iottalk.serve(port)
    server = f"http://{HOST}:{port}"
    lights, power, got = [], [], []          # 小車的紅燈、電費燈、Bot 收到的事件
    desk = ControlDesk(server, Line(dry=True), photos_dir=tempfile.mkdtemp(), clear_s=0.5, photo_wait_s=1.0, settle_s=0.3,
                       min_ack_s=0.1)
    desk.start(tries=3)
    serve(desk, desk_port)
    station = AlarmStation(server, lights.append, on_power=power.append)
    station.start(tries=3)
    link = DormLink(server, got.append)
    link.start(tries=3)
    balance = lambda b: link.power(b, use_rows(b, 20))        # 第 7 組的 Bot 拿到新的餘額（過去 7 天每天用 20 元）
    car = SimCar(server, f"http://{HOST}:{desk_port}", push_s=0.2)
    car.start(tries=3)
    try:
        def scene(name, sec):
            car.set_scene(name)
            for _ in range(int(sec / 0.1)):
                car.tick(0.1)
                time.sleep(0.03)

        scene("normal", 1.0)
        assert wait(lambda: desk.view()["car_online"])
        assert link.claim() == (False, "目前沒有等待處理的小車警報")

        assert balance(812.5) is None; time.sleep(0.8)        # 餘額正常：燈不動
        assert power == []
        assert "6 天" in balance(135)                         # 剩不到 7 天份：閃，Bot 提醒加值
        assert wait(lambda: power == [1])
        assert station.press() == "low" and power == [1, 0]   # 按鈕 = 知道了：不閃，也不會被當成小車認領
        assert balance(130) is None; time.sleep(0.8)          # 還是偏低：已經知道了，不再閃
        assert power == [1, 0] and desk.view()["alarm"] is None
        balance(60)                                           # 剩不到一半：變嚴重了，恆亮
        assert wait(lambda: power == [1, 0, 2])
        balance(500)                                          # 儲值：熄
        assert wait(lambda: power == [1, 0, 2, 0])
        balance(120)                                          # 又偏低：重新提醒
        assert wait(lambda: power == [1, 0, 2, 0, 1]) and lights == []

        scene("crash", 2.0)                                   # 撞到：紅燈亮，DormBot 收到 4 級、有照片
        assert wait(lambda: desk.view()["alarm"] is not None and desk.view()["alarm"]["level"] == 4)
        assert wait(lambda: lights == [1])
        assert wait(lambda: len(got) == 1)
        eid = desk.view()["alarm"]["eid"]
        assert got[0]["eid"] == eid and got[0]["level"] == 4 and got[0]["status"] == 1 and got[0]["flags"] & 8 and got[0]["flags"] & 16
        assert wait(lambda: desk.view()["alarm"]["bot_seen"]) and not desk.view()["alarm"]["acked"]
        r = requests.get(f"http://{HOST}:{desk_port}/photos/e/{eid}.jpg", timeout=5)      # DormBot 用事件編號拿照片
        assert r.status_code == 200 and r.content[:2] == b"\xff\xd8"
        assert requests.get(f"http://{HOST}:{desk_port}/photos/e/{eid + 1}.jpg", timeout=5).status_code == 404

        assert not link.claim(eid + 1)[0]                     # LINE 上打錯編號：不算
        time.sleep(0.5)
        assert not desk.view()["alarm"]["acked"]
        assert link.claim()[0]                                # LINE 上「處理」：紅燈熄，電費燈照樣閃
        assert wait(lambda: desk.view()["alarm"] and desk.view()["alarm"]["acked"] and desk.view()["alarm"]["ack_by"] == "LINE")
        assert wait(lambda: lights == [1, 0])
        assert wait(lambda: len(got) == 2) and got[1]["eid"] == eid and got[1]["status"] == 3
        assert link.claim() == (False, "目前沒有等待處理的小車警報")

        scene("stop", 2.8)
        assert wait(lambda: desk.view()["alarm"] is None and len(desk.view()["history"]) == 1)
        scene("normal", 0.5)
        scene("crash", 2.0)                                   # 再撞一次：這次按實體按鈕，DormBot 會知道現場有人處理了
        assert wait(lambda: len(got) == 3) and got[2]["status"] == 1 and got[2]["eid"] != eid
        assert wait(lambda: lights == [1, 0, 1])
        assert station.press() == "ack"                       # 兩顆都亮時，按鈕先算小車的
        assert wait(lambda: len(got) == 4) and got[3]["status"] == 2 and got[3]["eid"] == got[2]["eid"]
        assert wait(lambda: desk.view()["alarm"]["ack_by"] == "現場按鈕")
        assert wait(lambda: lights == [1, 0, 1, 0]) and power == [1, 0, 2, 0, 1]      # 這段時間電費燈都沒有變
        balance(600)                                          # 儲值了：電費燈熄
        assert wait(lambda: power == [1, 0, 2, 0, 1, 0]) and lights == [1, 0, 1, 0]
    finally:
        car.stop(); link.stop(); station.stop(); desk.stop()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("通過", name, flush=True)
    print("全部通過")
