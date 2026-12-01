"""假發送端：代替 B 的橋接程式，照 interface-spec.md 組封包送到 49200。

直接執行：以約 100 Hz 持續送 JOINT，角度見 TEST_ANGLES。
被 import：只提供 build()、joint_payload() 等函式，給 REPL 做測試封包。
"""
import ctypes
import socket
import struct
import sys
import time

MAGIC, VERSION = 0x5343, 0x01
CMD_JOINT, CMD_NOP = 0x01, 0x00
ADDR = ("127.0.0.1", 49200)

# 六個值互不相同、正負交錯：軸序、有號/無號、位移錯誤都會現形。
# J5 = 5.001 刻意挑會被 int() 截斷的值（F-46）；J6 = -0.006 測小的負數。
TEST_ANGLES = [1.5, -2.25, 3.0, -45.0, 5.001, -0.006]


# interface-spec §2.4：Unix epoch 牆鐘微秒。
# lerobot 環境是 Python 3.12.16（F-50），Windows 上 time.time_ns() 解析度只有
# 約 15.6 ms，所以 3.13 以前改走 ctypes 直接呼叫 GetSystemTimePreciseAsFileTime()。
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


def crc16_ccitt(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def build(cmd_type: int, seq: int, payload: bytes = b"") -> bytes:
    header = struct.pack(
        "<HBBIQB3s",
        MAGIC, VERSION, cmd_type, seq,
        now_us(),
        len(payload), b"\x00\x00\x00",
    )
    body = header + payload
    return body + struct.pack("<H", crc16_ccitt(body))


def joint_payload(degrees) -> bytes:
    # round() 而非 int()：int() 向零截斷，1.001 * 1000 在浮點下是
    # 1000.9999999999999，int() 得 1000（F-46，interface-spec §7 v1.3）。
    return struct.pack("<6i", *(round(d * 1000) for d in degrees))


if __name__ == "__main__":
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            print(f"送往 {ADDR}，角度 {TEST_ANGLES}，Ctrl+C 停止")
            seq = 0
            while True:
                seq += 1
                sock.sendto(build(CMD_JOINT, seq, joint_payload(TEST_ANGLES)), ADDR)
                time.sleep(0.01)    # 實測約 10.8 ms（F-35）；固定頻率是第 3 步的事
    except KeyboardInterrupt:
        print("已停止")
