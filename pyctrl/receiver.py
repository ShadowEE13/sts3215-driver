import socket
import struct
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


if __name__ == "__main__":
    # ---- 量測緩衝：迴圈前一次配置好，迴圈中只寫入、不 append（F-81、cadence.py 原則 2）----
    buf_start = [0] * MEASURE_CYCLES    # 每個週期開始的時刻
    buf_work = [0] * MEASURE_CYCLES     # 工作花的時間（含每秒摘要的 print）
    buf_sleep = [0] * MEASURE_CYCLES    # 實際睡了多久
    buf_summary = [0] * MEASURE_CYCLES  # 1 = 這個週期印了摘要，統計時排除（C-50)
    n = 0                               # 已記錄的週期數

    try:
        ##### Main #####
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(ADDR) #分配地址
            sock.settimeout(0)          # 非阻塞：佇列空時立刻拋 BlockingIOError；Ctrl+C 由週期末的 sleep 負責

            # 每秒摘要用的計數器，印完歸零
            cycles = 0                  # 週期數
            max_gap_ns = 0              # 相鄰兩個 t_start 的最大差
            overruns = 0                # 超時：sleep 前就已經過了喚醒點
            received = 0                # recvfrom 成功的包數 = 壞包 + 採用 + 跳過 + 非運動指令（NOP 等）
            errors = 0                  # recvfrom 拋 OSError（F-33）
            bad = 0                     # parse 不是 ST_OK
            adopted = 0                 # 成為該週期最新目標的
            skipped = 0                 # 被同週期較新的同類目標覆蓋的
            idle_cycles = 0             # 沒有新目標的週期

            # 跨秒保留，不歸零
            last_error = None           # 最近一次 OSError，摘要裡才印，不在抽乾時印
            latest_seq = None           # 最近採用的 seq
            prev_start = None           # 上一個週期的 t_start；第 0 個週期沒有

            # 目前的運動目標（parse 回傳的 pkt）。None = 還沒收到過，第 5 步接手臂時
            # 必須解讀成「不動」，不能當成 0 度（§6.5）。
            # JOINT 與 GRIPPER 分開存：同週期 [JOINT, GRIPPER] 是兩個不同的目標，
            # 共用一個變數會讓 GRIPPER 把 JOINT 蓋掉（與 F-80 同類）。
            target_joint = None
            target_gripper = None

            t0 = time.perf_counter_ns()
            next_deadline = t0 + PERIOD_NS
            next_summary = t0 + SUMMARY_NS

            ##### Loop #####
            while True:
                t_start = time.perf_counter_ns()
                cycles += 1
                if prev_start is not None:
                    max_gap_ns = max(max_gap_ns, t_start - prev_start)
                prev_start = t_start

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
                        continue

                    # 第 4 步在這裡逐包處理狀態效果：§2.5 第 5 項、watchdog、seq 基準、ESTOP/RESUME。
                    # 不能延後到抽乾之後：同週期的 [ESTOP, JOINT] 會把 ESTOP 丟掉（v1.6、F-80）。
                    # 第 3 步先空著。

                    # 只有運動目標取最新一包（§6.1），其他指令不碰目標
                    if pkt["cmd_type"] == CMD_JOINT:
                        if new_joint is not None:
                            skipped += 1
                        new_joint = pkt
                        latest_seq = pkt["seq"]
                    elif pkt["cmd_type"] == CMD_GRIPPER:
                        if new_gripper is not None:
                            skipped += 1
                        new_gripper = pkt
                        latest_seq = pkt["seq"]

                # 沒有新目標時沿用舊的，不清掉
                if new_joint is not None:
                    target_joint = new_joint
                    adopted += 1
                if new_gripper is not None:
                    target_gripper = new_gripper
                    adopted += 1
                if new_joint is None and new_gripper is None:
                    idle_cycles += 1

                # ---- 每秒摘要（C-50：有額外 I/O 的週期加旗標，統計時排除）----
                did_summary = 0
                if next_deadline >= next_summary:
                    line = f"週期 {cycles}, 最長間隔 {max_gap_ns / 1e6:.2f} ms, 超時 {overruns}"
                    line += f" | 收到 {received}, 錯誤 {errors}, 壞包 {bad}"
                    line += f", 採用 {adopted}, 跳過 {skipped}, 無新包週期 {idle_cycles}"
                    line += f" | 最新 seq {latest_seq}"
                    if errors > 0:
                        line += f" | {last_error}"
                    print(line)
                    did_summary = 1
                    cycles = max_gap_ns = overruns = 0
                    received = errors = bad = adopted = skipped = idle_cycles = 0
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
                    n += 1                                  # 最後才加：中途 Ctrl+C 不會留下寫一半的週期

    except KeyboardInterrupt:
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
