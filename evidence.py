"""把小車的原始感測資料變成 Evidence-I 的五個 0/1（moving, near, impact, stalled, contact）。

純 Python，沒有 ROS：burger_bridge.py（真車）和 sim_car.py（電腦模擬）都用這一份，所以可以在電腦上測。
門檻都還沒有實測，先放估計值；錄了正常行駛和撞擊的資料之後改 CFG。
"""
import math

CFG = dict(
    front_deg=30.0,     # 只看車頭正前方左右各幾度的 LiDAR
    near_m=0.25,        # 前方最近距離小於這個值 = 太近
    near_frames=3,      # 連續幾幀都太近才算（擋單點雜訊）
    impact_ms2=6.0,     # 水平加速度偏離平均超過這個值 = 震一下（m/s^2）
    impact_alpha=0.05,  # 加速度平均的更新速度（低通）
    moving_ms=0.02,     # 速度指令或輪速超過這個值 = 正在前進（m/s）
    stall_cmd_ms=0.03,  # 速度指令至少這麼大，才檢查「叫它走卻沒動」
    stall_ratio=0.3,    # 輪速 < 指令 x 這個比例 = 沒動
    stall_s=1.0,        # 持續這麼久才算被擋住（秒）
    odom_fresh_s=0.5,   # 輪速超過這麼久沒更新就不判斷「被擋住」（沒有資料不等於沒動）
    # 12/19 實車：頂在牆腳時輪子在地上空轉，輪速看起來還在走，上面那條判不出來。所以再加一條只看 LiDAR 的：
    push_m=0.20,        # 前方這麼近（壓片大約在 LiDAR 前 0.13 m）還一直下前進指令
    push_s=1.5,         # 持續這麼久（秒）
    push_gain_m=0.015,  # 這段時間裡前方距離至少要再縮短這麼多；沒有縮短 = 頂住了
    hold_s=2.0,         # 震動和觸板是一下就過去的事：發生後連續送這麼久的 1（約四筆），控制台慢一點讀也不會漏
)


class EvidenceBuilder:
    def __init__(self, cfg=None):
        self.cfg = dict(CFG, **(cfg or {}))
        self.front_min = None       # 最近一幀前方最近距離（m），沒有有效點時是 None
        self.near_count = 0
        self.acc_mean = None        # (ax, ay) 的低通平均
        self.acc_peak = 0.0         # 這個時間窗內偏離平均的最大值
        self.cmd_v = 0.0
        self.odom_v = 0.0
        self.odom_t = None          # 最後一次收到輪速的時間
        self.stall_since = None
        self.push_since = None      # 「很近還在往前推」從什麼時候開始算
        self.push_ref = None        # 那時候的前方距離
        self.contact_now = False
        self.contact_latched = False
        self.impact_until = self.contact_until = float("-inf")

    # ---- 餵資料 ----
    def update_scan(self, ranges, angle_min, angle_increment, range_min=0.0, range_max=float("inf")):
        """LaserScan。角度 0 = 車頭正前方。量不到的點（0、負數、inf、nan、小於 range_min、大於 range_max）不算。"""
        lim = math.radians(self.cfg["front_deg"])
        best = None
        for i, r in enumerate(ranges):
            a = angle_min + i * angle_increment
            a = (a + math.pi) % (2 * math.pi) - math.pi
            if abs(a) > lim or r is None or not math.isfinite(r) or r <= 0 or r < range_min or r > range_max:
                continue
            if best is None or r < best:
                best = r
        self.front_min = best
        if best is not None and best < self.cfg["near_m"]:
            self.near_count += 1
        else:
            self.near_count = 0

    def update_imu(self, ax, ay):
        """IMU 的水平線性加速度（m/s^2）。壞掉的數值（nan、inf）直接丟掉，不然平均值會永遠壞掉。"""
        if not (math.isfinite(ax) and math.isfinite(ay)):
            return
        if self.acc_mean is None:
            self.acc_mean = (ax, ay)
            return
        mx, my = self.acc_mean
        self.acc_peak = max(self.acc_peak, math.hypot(ax - mx, ay - my))
        k = self.cfg["impact_alpha"]
        self.acc_mean = (mx + k * (ax - mx), my + k * (ay - my))

    def update_cmd(self, v, now):
        self.cmd_v = float(v)
        self._check_stall(now)

    def update_odom(self, v, now):
        if self.odom_t is not None and now - self.odom_t > self.cfg["odom_fresh_s"]:
            self.stall_since = None     # 輪速中間斷過：重新計時
        self.odom_v = float(v)
        self.odom_t = now
        self._check_stall(now)

    def update_contact(self, pressed):
        self.contact_now = bool(pressed)
        if pressed:
            self.contact_latched = True

    def _check_stall(self, now):
        c = self.cfg
        fresh = self.odom_t is not None and now - self.odom_t <= c["odom_fresh_s"]
        blocked = fresh and abs(self.cmd_v) >= c["stall_cmd_ms"] and abs(self.odom_v) < c["stall_ratio"] * abs(self.cmd_v)
        if not blocked:
            self.stall_since = None
        elif self.stall_since is None:
            self.stall_since = now
        # 只看 LiDAR 的那一條：很近、指令是往前、可是距離沒有再縮短（輪子空轉時輪速不可信）
        pushing = self.cmd_v >= c["stall_cmd_ms"] and self.front_min is not None and self.front_min < c["push_m"]
        if not pushing:
            self.push_since = None
        elif self.push_since is None or self.push_ref - self.front_min > c["push_gain_m"]:
            self.push_since, self.push_ref = now, self.front_min       # 剛開始，或還在靠近：重新計時

    # ---- 每個時間窗取一次 ----
    def snapshot(self, now):
        """回傳這個時間窗的五個 0/1 和原始數字，並把「窗內最大值」歸零。impact 和 contact 發生後會維持 hold_s 秒。"""
        c = self.cfg
        self._check_stall(now)
        if self.acc_peak > c["impact_ms2"]:
            self.impact_until = now + c["hold_s"]
        if self.contact_latched or self.contact_now:
            self.contact_until = now + c["hold_s"]
        out = dict(
            # 只算往前（near 看的是車頭）；輪速太久沒更新就不採用，免得停了還一直說在前進
            moving=int(self.cmd_v > c["moving_ms"] or (self.odom_v > c["moving_ms"] and self.odom_t is not None
                                                      and now - self.odom_t <= c["odom_fresh_s"])),
            near=int(self.near_count >= c["near_frames"]),
            impact=int(now < self.impact_until),
            stalled=int((self.stall_since is not None and now - self.stall_since >= c["stall_s"])
                        or (self.push_since is not None and now - self.push_since >= c["push_s"])),
            contact=int(now < self.contact_until),
            front_min=self.front_min, acc_peak=round(self.acc_peak, 2), cmd_v=self.cmd_v, odom_v=self.odom_v,
        )
        self.acc_peak = 0.0
        self.contact_latched = False
        return out


class Resend:
    """斷線補送用。網路斷了幾秒，中間撞了又彈開：恢復後送成功的那「一筆」帶著碰撞的 1，下一筆就回到 0，
    控制台 0.5 秒左右才讀一次，可能剛好沒讀到。所以補送成功後，之後 hold_s 秒的每一筆都再帶著那些 1。"""

    def __init__(self, hold_s):
        self.hold_s, self.ev, self.until = hold_s, None, 0.0

    def delivered_late(self, ev, now):
        if any(ev[4:7]):
            self.ev, self.until = list(ev), now + self.hold_s

    def apply(self, ev, now):
        if self.ev is None:
            return ev
        if now >= self.until:
            self.ev = None
            return ev
        return merge_evidence(self.ev, ev)


def to_evidence(session, seq, snap):
    """Evidence-I 的七個整數。"""
    return [int(session), int(seq), snap["moving"], snap["near"], snap["impact"], snap["stalled"], snap["contact"]]


def merge_evidence(old, new):
    """old 還沒送出去就來了 new：送 new，但 old 裡的震動、被擋住、觸板（一下就過去的事件）要留著，不能被蓋掉。"""
    out = list(new)
    for i in (4, 5, 6):
        out[i] = int(bool(old[i]) or bool(new[i]))
    return out
