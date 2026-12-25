import ctypes
import signal
import socket
import struct
import sys
import time

ADDR = ("127.0.0.1", 49200)
BUFSIZE = 512

##### 主迴圈常數 #####
LOOP_HZ = 100                           # 暫定（§6.1）：12/03 的資料若判定六軸做不完 10 ms，只改這一個數字
PERIOD_NS = 1_000_000_000 // LOOP_HZ    # 由 LOOP_HZ 算，整數奈秒（//）
MAX_DRAIN = 64                          # 每週期最多嘗試 recvfrom 幾次（含壞包）
MEASURE_CYCLES = 60 * LOOP_HZ           # 量測只存前 60 秒
MISS_NS = 20_000_000                    # 排程型漏拍：殘差 > 20 ms（定義同 week13.md）
SUMMARY_NS = 1_000_000_000              # 一秒是幾奈秒：每秒印一行摘要

##### 安全層常數（第 4 步）#####
STATUS_ADDR = ("127.0.0.1", 49201)      # §1 狀態埠（C → B）
RESPOND = True                          # §5 選用、預設關閉；驗收與 bring-up 時開（week14 §3.2）
WATCHDOG_NS = 200_000_000               # §6.3：超過 200 ms 沒有合法封包就保持
# 單步幅度限制：用「每秒」定、除以 LOOP_HZ，改頻率時手臂速度不變。兩個都是暫定值，第 5 步接真機再調。
MAX_STEP_MDEG = 100_000 // LOOP_HZ      # 每軸 100 °/s → 100 Hz 下每週期 1°
MAX_STEP_OPENING = 20_000 // LOOP_HZ    # 夾爪單位不是角度，要另外定：全閉到全開 0.5 秒

# 每軸限位，單位 0.001 度。暫定：follower post-cal 快照（snapshots/20261124_164904_follower-postcal.json）
# 的 0x09/0x0B，以行程中點 = 0° 換算（tick × 360 / 4096）；第 5 步對照 LeRobot 後核對。
# J6 保留不用、收到時忽略（12/25 決定，選項 A）；夾爪只由 GRIPPER 控制。
JOINT_LIMITS = [
    (-107930, 107930),                  # J1 shoulder_pan    787–3243
    (-104106, 104106),                  # J2 shoulder_lift   852–3221
    (-97251, 97251),                    # J3 elbow_flex      852–3065
    (-103052, 103052),                  # J4 wrist_flex      908–3253
    (-179956, 179956),                  # J5 wrist_roll      0–4095（LeRobot 刻意不限）
]
GRIPPER_MIN, GRIPPER_MAX = 0, 10000     # §4.3：0 = 全閉、10000 = 全開

##### 協定常數 #####
# §2.1 標頭
MAGIC = 0x5343
VERSION = 0x01

# §3 指令類型
CMD_NOP = 0x00
CMD_JOINT = 0x01
CMD_POSE = 0x02
CMD_GRIPPER = 0x03
CMD_ESTOP = 0x10
CMD_RESUME = 0x11
CMD_STATE_REQ = 0x20

# §5 回應包的 cmd_type
CMD_ACK = 0x80                          # status 為 OK
CMD_NACK = 0x81                         # 其餘

# §5 狀態碼
ST_OK = 0x00
ST_NOT_IMPLEMENTED = 0x01
ST_OUT_OF_RANGE = 0x02
ST_ESTOP_ACTIVE = 0x03
ST_BAD_CRC = 0x04
ST_BAD_VERSION = 0x05
ST_STALE = 0x06
ST_BAD_LENGTH = 0x07
ST_UNKNOWN_CMD = 0x08

# §5 狀態碼的 print 名稱
STATUS_NAMES = {
    ST_OK: "OK",
    ST_NOT_IMPLEMENTED: "NOT_IMPLEMENTED",
    ST_OUT_OF_RANGE: "OUT_OF_RANGE",
    ST_ESTOP_ACTIVE: "ESTOP_ACTIVE",
    ST_BAD_CRC: "BAD_CRC",
    ST_BAD_VERSION: "BAD_VERSION",
    ST_STALE: "STALE",
    ST_BAD_LENGTH: "BAD_LENGTH",
    ST_UNKNOWN_CMD: "UNKNOWN_CMD",
}

# §3 指令類型的 print 名稱
CMD_NAMES = {
    CMD_NOP: "NOP",
    CMD_JOINT: "JOINT",
    CMD_POSE: "POSE",
    CMD_GRIPPER: "GRIPPER",
    CMD_ESTOP: "ESTOP",
    CMD_RESUME: "RESUME",
    CMD_STATE_REQ: "STATE_REQ",
}

# §3 cmd_type 的 payload 長度對照
PAYLOAD_LENGTHS = {
    CMD_NOP: 0,
    CMD_JOINT: 6 * 4,
    CMD_POSE: 6 * 4,
    CMD_GRIPPER: 1 * 4,
    CMD_ESTOP: 0,
    CMD_RESUME: 0,
    CMD_STATE_REQ: 0,
}

# §2.1 標頭格式、§2.3 CRC
HEADER_FMT = "<HBBIQB3x" 
HEADER_SIZE = struct.calcsize(HEADER_FMT)
CRC_SIZE = 2


def crc16_ccitt(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def parse(data: bytes):
    """依 interface-spec §2.5 驗證第 1–4 項，通過後解出標頭與 payload。

    第 5 項（seq 是否大於已接受的最新值）需要「目前的基準」這個狀態，
    不在這裡做，由主迴圈負責。

    參數：
        data: recvfrom 收到的一整個 datagram

    回傳：(status, pkt)
        status: §5 的狀態碼
            ST_OK           第 1–4 項全部通過
            ST_BAD_LENGTH   第 1 項（datagram 長度與 payload_len 不符）
                            或第 4 項（payload_len 與 cmd_type 規定的長度不符）
            ST_BAD_VERSION  第 2 項（magic 或 version 不符）
            ST_BAD_CRC      第 3 項
            ST_UNKNOWN_CMD  第 4 項（cmd_type 不在 §3）
        pkt: 失敗時為 None；成功時為 dict：
            "cmd_type"      int，§3 的指令碼
            "seq"           int，uint32
            "timestamp_us"  int，Unix epoch 微秒（§2.4）
            "joints"        僅 JOINT：6 個 int 的 tuple，J1–J6，單位 0.001 度
            "opening"       僅 GRIPPER：int，0 = 全閉、10000 = 全開，未夾限

    POSE、STATE_REQ 會回傳 ST_OK：它們通過驗證，NOT_IMPLEMENTED 是執行階段的事。
    """

    # ---- 第 1 項：長度 ----
    if len(data) < HEADER_SIZE + CRC_SIZE:
        return ST_BAD_LENGTH, None
    magic, version, cmd_type, seq, timestamp_us, payload_len = struct.unpack_from(HEADER_FMT, data)
    if len(data) != HEADER_SIZE + payload_len + CRC_SIZE:
        return ST_BAD_LENGTH, None

    # ---- 第 2 項：magic / version ----
    if magic != MAGIC or version != VERSION:
        return ST_BAD_VERSION, None

    # ---- 第 3 項：CRC ----
    crc_received = struct.unpack_from("<H", data, HEADER_SIZE + payload_len)[0]
    crc_calculated = crc16_ccitt(data[:-CRC_SIZE])
    if crc_received != crc_calculated:
        return ST_BAD_CRC, None

    # ---- 第 4 項：cmd_type 與長度 ----
    if cmd_type not in PAYLOAD_LENGTHS:
        return ST_UNKNOWN_CMD, None
    if payload_len != PAYLOAD_LENGTHS[cmd_type]:
        return ST_BAD_LENGTH, None

    # ---- 全部通過：解 payload ----
    pkt = {
        "cmd_type": cmd_type,
        "seq": seq,
        "timestamp_us": timestamp_us,
    }
    if cmd_type == CMD_JOINT:
        pkt["joints"] = struct.unpack_from("<6i", data, HEADER_SIZE)
    elif cmd_type == CMD_GRIPPER:
        pkt["opening"] = struct.unpack_from("<i", data, HEADER_SIZE)[0]
    return ST_OK, pkt


# ---- 第 4 步 ① 回應埠 ----

# interface-spec §2.4：Unix epoch 牆鐘微秒，與 sender_demo.py 同一段（理由見該檔）。
# 不要換成 perf_counter / monotonic：epoch 不同，跨行程相減無意義。
if sys.platform == "win32" and sys.version_info < (3, 13):
    _ft = ctypes.c_uint64()  # FILETIME 為 low、high 兩個 DWORD，little-endian 下等同一個 uint64
    _get = ctypes.windll.kernel32.GetSystemTimePreciseAsFileTime

    def now_us() -> int:
        _get(ctypes.byref(_ft))
        return (_ft.value - 116444736000000000) // 10
else:
    def now_us() -> int:
        return time.time_ns() // 1000


def peek_seq(data: bytes) -> int:
    """給 NACK 用：標頭讀得出來就回標頭的 seq（即使 CRC 不符），不夠長就回 0。

    parse 失敗時拿不到 seq，但 §5 的 NACK 要帶 seq。不改 parse 的介面。
    """
    if len(data) < HEADER_SIZE:
        return 0
    return struct.unpack_from(HEADER_FMT, data)[3]      # magic, version, cmd_type, seq, ...


def build_response(acked_seq: int, status: int, resp_seq: int) -> bytes:
    """§5 的回應包：20 bytes 標頭 + 5 bytes payload + 2 bytes CRC = 27 bytes。

    acked_seq  被回應那一包的 seq
    status     §5 的狀態碼；ST_OK 用 ACK，其餘用 NACK
    resp_seq   控制層自己的回應序號（不是對方的）
    """
    cmd_type = CMD_ACK if status == ST_OK else CMD_NACK
    payload = struct.pack("<IB", acked_seq, status)
    header = struct.pack(HEADER_FMT, MAGIC, VERSION, cmd_type, resp_seq, now_us(), len(payload))
    body = header + payload
    return body + struct.pack("<H", crc16_ccitt(body))


def send_response(resp_sock, acked_seq: int, status: int, resp_seq: int) -> int:
    """送一個回應，回傳更新後的 resp_seq。RESPOND 關閉時什麼都不做。

    回應是選用的（§5），送不出去不能讓控制迴圈停下來，所以吃掉 OSError。
    序號照樣 +1：對端會看到序號跳號，知道掉了回應。
    """
    if not RESPOND:
        return resp_seq
    resp_seq += 1
    try:
        resp_sock.sendto(build_response(acked_seq, status, resp_seq), STATUS_ADDR)
    except OSError:
        pass
    return resp_seq


# ---- 第 4 步 ③ 執行階段 ----

def clamp_joints(joints):
    """把 J1–J5 夾進 JOINT_LIMITS，J6 忽略。

    回傳：(夾好的 5 軸 tuple, 有沒有任何一軸被夾)
    有被夾 → OUT_OF_RANGE，但仍以夾好的值執行（§2.5「驗證之後的處置」、§5）
    """
    clamped = []
    for value, (low, high) in zip(joints, JOINT_LIMITS):    # JOINT_LIMITS 只有 5 軸，zip 走完就停，J6 因此被忽略
        clamped.append(max(low, min(high, value)))
    clamped = tuple(clamped)
    return clamped, clamped != joints[:len(JOINT_LIMITS)]


# ---- 第 4 步 ⑤ 假手臂 ----

def step_toward(current: int, target: int, max_step: int) -> int:
    """單軸往目標走一步，一步最多 max_step。

    被這個函式限制住不算 OUT_OF_RANGE（v1.6 §5：只有關節限位才回）。
    """
    diff = target - current
    if abs(diff) <= max_step:
        return target
    if diff > 0:
        return current + max_step
    return current - max_step


# ---- Ctrl+C ----

stop = False                            # Ctrl+C 只設這個旗標，主迴圈做完手上的週期才結束


def on_sigint(signum, frame):
    """不讓 KeyboardInterrupt 直接在迴圈裡拋出來。

    Python 3.12 的 `except ...: break` 有一小段不受外層 try / with 保護，Ctrl+C 剛好落在那裡時，
    except KeyboardInterrupt 接不到、with 也不收尾（100 Hz 實測約 0.8%）。第 5 步的收尾不能靠運氣。
    第二次 Ctrl+C 恢復成直接中斷，萬一某個週期卡死還停得下來。
    """
    global stop
    stop = True
    signal.signal(signal.SIGINT, signal.default_int_handler)


if __name__ == "__main__":
    # ---- 量測緩衝：迴圈前一次配置好，迴圈中只寫入、不 append（F-81、cadence.py 原則 2）----
    buf_start = [0] * MEASURE_CYCLES    # 每個週期開始的時刻
    buf_work = [0] * MEASURE_CYCLES     # 工作花的時間（含每秒摘要的 print）
    buf_sleep = [0] * MEASURE_CYCLES    # 實際睡了多久
    buf_summary = [0] * MEASURE_CYCLES  # 1 = 這個週期有 print（摘要或 watchdog 逾時），統計時排除（C-50）
    n = 0                               # 已記錄的週期數

    try:
        ##### Main #####
        # resp_sock 只用來送回應（V-38）：不 bind、永遠不 recvfrom。49201 沒人聽時的
        # WinError 10054 會排進它自己的佇列，不會混進 sock 的抽乾
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock, \
             socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as resp_sock:
            sock.bind(ADDR) #分配地址
            sock.settimeout(0)          # 非阻塞：佇列空時立刻拋 BlockingIOError
            resp_sock.settimeout(0)     # 送不出去就放棄，不能卡住控制迴圈

            # 每秒摘要用的計數器，印完歸零
            cycles = 0                  # 週期數
            max_gap_ns = 0              # 相鄰兩個 t_start 的最大差
            overruns = 0                # 超時：sleep 前就已經過了喚醒點
            received = 0                # recvfrom 成功的包數 = 壞包 + STALE + 採用 + 跳過 + 其他（NOP、急停中被拒的等）
            errors = 0                  # recvfrom 拋 OSError（F-33）
            bad = 0                     # parse 不是 ST_OK
            stale = 0                   # §2.5 第 5 項不過
            adopted = 0                 # 成為該週期最新目標的
            skipped = 0                 # 被同週期較新的同類目標覆蓋，或被同週期的 ESTOP 作廢的
            idle_cycles = 0             # 沒有新目標的週期

            # 跨秒保留，不歸零
            last_error = None           # 最近一次 OSError，摘要裡才印，不在抽乾時印
            latest_seq = None           # 最近採用的 seq
            prev_start = None           # 上一個週期的 t_start；第 0 個週期沒有

            # 目前的運動目標：夾好的 5 軸 tuple 與 opening。None = 還沒收到過，第 5 步接手臂時
            # 必須解讀成「不動」，不能當成 0 度（§6.5）。
            # JOINT 與 GRIPPER 分開存：同週期 [JOINT, GRIPPER] 是兩個不同的目標，
            # 共用一個變數會讓 GRIPPER 把 JOINT 蓋掉（與 F-80 同類）。
            target_joint = None
            target_gripper = None

            # ---- 安全層狀態（第 4 步）：每個變數只有表裡列的地方可以改它 ----
            #
            # | 變數          | 意義                                 | 誰改它                                   |
            # |---------------|--------------------------------------|------------------------------------------|
            # | seq_base      | §6.2 已接受的最新 seq；None = 沒有基準 | ② 每包通過五項時；④ watchdog 逾時時清除   |
            # | last_valid_ns | §6.3 最後一個合法封包的時刻           | ② 每包通過五項時（STALE、壞包都不算）     |
            # | holding       | §6.3 保持狀態                         | ④ 逾時時設；② 收到合法封包時解除          |
            # | estop         | §6.4 急停                             | ② ESTOP 設、RESUME 解除                   |
            # | torque_on     | §6.3 扭矩；保持時也必須維持開啟       | 沒有人。假手臂上只是旗標，永遠是開         |
            # | resp_seq      | 回應包自己的序號                       | ① 每送一個回應 +1                         |
            # | arm_joint     | 假手臂 J1–J5 目前位置（0.001 度）      | ⑤ 每週期往目標走一步                      |
            # | arm_opening   | 假手臂夾爪目前開度                     | ⑤ 同上                                    |
            #
            seq_base = None             # 啟動時沒有基準，等同已清除（v1.6 §6.2）
            last_valid_ns = None        # 還沒收到過；holding 為 False 時一定有值，watchdog 才會拿它來減
            holding = True              # §6.5：收到第一個合法封包前不動
            estop = False
            torque_on = True
            resp_seq = 0
            arm_joint = (0, 0, 0, 0, 0)     # 第 5 步改成讀真機的實際角度（§6.5）
            arm_opening = 0

            t0 = time.perf_counter_ns()
            next_deadline = t0 + PERIOD_NS
            next_summary = t0 + SUMMARY_NS

            signal.signal(signal.SIGINT, on_sigint)

            ##### Loop #####
            while not stop:
                t_start = time.perf_counter_ns()
                cycles += 1
                if prev_start is not None:
                    max_gap_ns = max(max_gap_ns, t_start - prev_start)
                prev_start = t_start
                did_summary = 0                 # 本週期有沒有 print（C-50）

                # ---- 抽乾佇列（實驗 4）----
                tries = 0
                new_joint = None                # 本週期最新的目標
                new_gripper = None
                while tries < MAX_DRAIN:        # 上限：對端狂送時也一定出得來，剩的留給下個週期
                    tries += 1
                    try:
                        data, addr = sock.recvfrom(BUFSIZE)
                    except BlockingIOError:     # 佇列空了：正常結束（必須在 OSError 前面）
                        break
                    except OSError as e:        # F-33：WinError 10040，丟掉這包、繼續抽
                        errors += 1
                        last_error = e
                        continue
                    received += 1

                    status, pkt = parse(data)
                    if status != ST_OK:
                        bad += 1
                        # 不重置 watchdog、不推進基準（§2.5）
                        resp_seq = send_response(resp_sock, peek_seq(data), status, resp_seq)
                        continue

                    # ---- ② 逐包處理狀態效果（v1.6 §6.1、F-80）----
                    # 每一包都在這裡依序處理，不能延後到抽乾之後：同週期的 [ESTOP, JOINT] 會把 ESTOP 丟掉。

                    # §2.5 第 5 項。沒有基準時視為通過；比較用的是上一包留下的基準，所以要排在推進之前
                    if seq_base is not None and pkt["seq"] <= seq_base:
                        stale += 1
                        # 不重置 watchdog、不推進基準（§6.2），B 重啟後才等得到逾時清除基準
                        resp_seq = send_response(resp_sock, pkt["seq"], ST_STALE, resp_seq)
                        continue

                    # 通過五項：以下三件事與「執行階段會不會被拒絕」無關（§2.5「驗證之後的處置」）
                    seq_base = pkt["seq"]
                    last_valid_ns = time.perf_counter_ns()
                    holding = False

                    # 執行階段：決定這一包的回應狀態。只有運動目標取最新一包（§6.1）
                    cmd_type = pkt["cmd_type"]
                    status = ST_OK                  # NOP 不進任何分支，就是 OK
                    if cmd_type == CMD_ESTOP:
                        estop = True
                        target_joint = arm_joint    # 停在目前位置，不是走完最後一個目標
                        target_gripper = arm_opening
                        # F-80 的反方向：同週期 [JOINT, ESTOP]，JOINT 已經先被收下。
                        # 不作廢的話，抽乾後會照常採用它，把上面兩行的保持位置蓋掉。
                        if new_joint is not None:
                            skipped += 1
                            new_joint = None
                        if new_gripper is not None:
                            skipped += 1
                            new_gripper = None
                    elif cmd_type == CMD_RESUME:
                        estop = False               # 目標還是急停時的位置，等下一個 JOINT 才動
                    elif cmd_type == CMD_STATE_REQ:
                        status = ST_NOT_IMPLEMENTED
                    elif estop and cmd_type != CMD_NOP:     # JOINT / GRIPPER / POSE（§6.4）
                        status = ST_ESTOP_ACTIVE
                    elif cmd_type == CMD_POSE:
                        status = ST_NOT_IMPLEMENTED
                    elif cmd_type == CMD_JOINT:
                        if new_joint is not None:
                            skipped += 1
                        new_joint, clamped = clamp_joints(pkt["joints"])
                        latest_seq = pkt["seq"]
                        if clamped:
                            status = ST_OUT_OF_RANGE        # 夾限後照樣執行，不是丟棄
                    elif cmd_type == CMD_GRIPPER:
                        if new_gripper is not None:
                            skipped += 1
                        new_gripper = max(GRIPPER_MIN, min(GRIPPER_MAX, pkt["opening"]))
                        latest_seq = pkt["seq"]
                        if new_gripper != pkt["opening"]:
                            status = ST_OUT_OF_RANGE        # 規格只講關節，夾爪比照（暫定）

                    # 每一包剛好回一個，acked_seq 是這一包自己的 seq
                    resp_seq = send_response(resp_sock, pkt["seq"], status, resp_seq)

                # ---- ④ watchdog（§6.2、§6.3）：每個週期都要檢查，不是收到封包才檢查 ----
                # 只在「剛進入保持」時成立，所以只印一次；啟動時已經是保持，不會拿 None 去減
                if not holding and time.perf_counter_ns() - last_valid_ns > WATCHDOG_NS:
                    holding = True
                    target_joint = arm_joint        # 停在目前位置；torque_on 不動，關掉手臂會垮下來
                    target_gripper = arm_opening
                    new_joint = None                # 保持中不採用新目標
                    new_gripper = None
                    seq_base = None                 # B 重啟後 seq 從 1 開始，不清就永遠 STALE（§6.2）
                    print(f"watchdog 逾時：保持目前位置，扭矩{'開' if torque_on else '關'}，seq 基準已清除")
                    did_summary = 1

                # 沒有新目標時沿用舊的，不清掉
                if new_joint is not None:
                    target_joint = new_joint
                    adopted += 1
                if new_gripper is not None:
                    target_gripper = new_gripper
                    adopted += 1
                if new_joint is None and new_gripper is None:
                    idle_cycles += 1

                # ---- ⑤ 假手臂：每週期每軸往目標走一步（單步幅度限制）----
                # 目標是 None（從沒收到過）時不動。急停與保持時目標就是目前位置，走一步等於不動
                if target_joint is not None:
                    arm_joint = tuple(step_toward(now, goal, MAX_STEP_MDEG)
                                      for now, goal in zip(arm_joint, target_joint))
                if target_gripper is not None:
                    arm_opening = step_toward(arm_opening, target_gripper, MAX_STEP_OPENING)

                # ---- 每秒摘要（C-50：有額外 I/O 的週期加旗標，統計時排除）----
                if next_deadline >= next_summary:
                    if estop:
                        state = "ESTOP"         # 急停與保持同時成立時顯示急停：它要 RESUME 才解得開
                    elif holding:
                        state = "HOLD"
                    else:
                        state = "RUN"
                    line = f"{state} | 週期 {cycles}, 最長間隔 {max_gap_ns / 1e6:.2f} ms, 超時 {overruns}"
                    line += f" | 收到 {received}, 錯誤 {errors}, 壞包 {bad}, STALE {stale}"
                    line += f", 採用 {adopted}, 跳過 {skipped}, 無新包週期 {idle_cycles}"
                    line += f" | 最新 seq {latest_seq}, 基準 {seq_base}"
                    line += f" | J1 {arm_joint[0] / 1000:.3f}°, 夾爪 {arm_opening}"
                    if errors > 0:
                        line += f" | {last_error}"
                    print(line)
                    did_summary = 1
                    cycles = max_gap_ns = overruns = 0
                    received = errors = bad = stale = adopted = skipped = idle_cycles = 0
                    while next_summary <= next_deadline:    # 卡住超過一秒時，跳過錯過的那幾行
                        next_summary += SUMMARY_NS

                work_end = time.perf_counter_ns()

                # ---- 絕對喚醒點 + resync（實驗 2 的寫法 C）----
                remaining = next_deadline - time.perf_counter_ns()
                if remaining > 0:
                    time.sleep(remaining / 1e9)             # sleep 吃秒
                else:
                    overruns += 1
                    next_deadline = time.perf_counter_ns()  # 放棄錯過的週期，從現在重新起算
                next_deadline += PERIOD_NS                  # 從上一個 deadline 推，不是從 now 推
                sleep_ns = time.perf_counter_ns() - work_end

                if n < MEASURE_CYCLES:
                    buf_start[n] = t_start
                    buf_work[n] = work_end - t_start
                    buf_sleep[n] = sleep_ns
                    buf_summary[n] = did_summary
                    n += 1                                  # 最後才加：中途中斷不會留下寫一半的週期

    except KeyboardInterrupt:           # 進迴圈前就按了，或按了第二次
        pass
    print("已停止")

    # ---- 量測結果（迴圈外，跑完才算）----
    # 殘差[i] = (t_start[i+1] - t_start[i]) - work[i] - sleep[i]，定義同 week13.md
    # 及格線（12/03 底噪）：p50 0.065 ms ／ p99 ≤ 0.195 ms ／ max 0.91 ms ／ 漏拍 0
    residuals = []
    excluded = 0
    for i in range(n - 1):              # 最後一個週期沒有下一個 t_start，算不出殘差
        if buf_summary[i] == 1:
            excluded += 1
            continue
        residuals.append(buf_start[i + 1] - buf_start[i] - buf_work[i] - buf_sleep[i])
    residuals.sort()

    m = len(residuals)
    if m == 0:
        print("週期數不足，沒有殘差可算")
    else:
        p50 = residuals[m * 50 // 100]
        p99 = residuals[m * 99 // 100]
        misses = sum(1 for r in residuals if r > MISS_NS)
        print(f"殘差（{m} 筆，排除 {excluded}）：p50 {p50 / 1e6:.3f} ms, p99 {p99 / 1e6:.3f} ms"
              f", max {residuals[-1] / 1e6:.3f} ms, 排程型漏拍 {misses} 次")
