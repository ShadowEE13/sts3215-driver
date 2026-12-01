import socket
import struct

ADDR = ("127.0.0.1", 49200)
BUFSIZE = 512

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
    try:
        ##### Main #####
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(ADDR) #分配地址
            sock.settimeout(1) #設定逾時

            ##### Loop #####
            while True:
                try:
                    data, addr = sock.recvfrom(BUFSIZE)
                except TimeoutError:                # F-48：必須在 OSError 前面
                    continue
                except OSError as e:                # F-33：WinError 10040，丟掉這包繼續跑
                    print(f"recvfrom() OSError: {e}")
                    continue

                print(f"{len(data)} bytes from {addr}: {data.hex(' ')}")
                status, pkt = parse(data)
                if status != ST_OK:
                    print(f"失敗：{STATUS_NAMES[status]}，len={len(data)}")
                else:
                    line = "OK"
                    line += f", cmd_type={CMD_NAMES[pkt['cmd_type']]}"
                    line += f", seq={pkt['seq']}"
                    if 'joints' in pkt:
                        for i, joint in enumerate(pkt['joints'], start=1):
                            line += f", J{i}={joint / 1000:.3f}°"
                    if 'opening' in pkt:
                        line += f", opening={pkt['opening']}"
                    print(line)

    except KeyboardInterrupt:
        print("已停止")