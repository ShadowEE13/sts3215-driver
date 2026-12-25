#!/usr/bin/env python3
"""
inject.py — 往控制層注入異常封包，驗收 pyctrl 第 4 步的安全層

為什麼需要這支工具
    壞掉的封包很難「正確地弄壞」。CRC 改一個 bit、`payload_len` 說謊、`seq` 倒退，
    每一種都有細微的寫法差異，自己刻錯了測試會通過但什麼都沒測到——
    那是 C-44 的靜默失效。

    本工具的正常封包直接沿用 `interface-spec.md` §7 的 build()，
    所以基準線與規格一致，壞封包是從這條基準線上精確地破壞出來的。

兩種模式
    assert（控制層開啟狀態埠 49201）
        收回應、比對錯誤碼，自動印 PASS / FAIL。
    script（49201 關閉，預設）
        照腳本送封包並印出「現在應該看到什麼」，由本人比對自己的 log。

    建議開 49201：§5 定義的錯誤碼若沒有回傳路徑就永遠送不出去，規格等於寫假的。

用法
    python tools/inject.py 1          # 單一情境
    python tools/inject.py 1 2 3 4    # 依序跑
    python tools/inject.py all
    python tools/inject.py 3 --assert-mode     # 收 49201 的回應並自動判定
    python tools/inject.py all --host 127.0.0.1 --port 49200

情境
    1  越界的 JOINT          → 夾限執行、OUT_OF_RANGE、仍重置 watchdog
    2  壞掉的 CRC            → 丟棄、BAD_CRC、不重置 watchdog
    3  停送 300 ms           → 保持狀態、扭矩開著、清 seq 基準、seq=1 被接受
    4  ESTOP → JOINT → RESUME → 拒絕執行但仍重置 watchdog
    5  說謊的 payload_len     → BAD_LENGTH（不是 BAD_CRC），測的是檢查順序
    6  RESUME 之後的跳動      → 規格未定義，單步幅度限制應夾住
    7  同週期 [ESTOP, JOINT]  → ESTOP 不可被「抽乾只留最新一包」丟掉（F-80）
    8  同週期 [JOINT, ESTOP]  → 先到的 JOINT 不可蓋掉保持位置（F-83）

回應碼看不到的東西
    回應包只帶狀態碼，看不到手臂位置，也看不到 watchdog 有沒有逾時。
    watchdog 用「seq 探針」間接判定：送一個 seq 比基準舊的 NOP，
    基準還在就回 STALE（沒逾時），基準被逾時清掉就回 OK（逾時了）。
    探針是 STALE 時不重置 watchdog、不推進基準，所以不會改變它要量的東西。
    手臂位置沒有辦法從回應判定，要看控制層每秒的摘要（情境 1、6、8 會印出要看什麼）。

驗收條件與每一項的陷阱見 `docs/pyctrl-step4-acceptance.md`。
本工具只負責送與收，不判斷你的安全層寫得對不對——它讓「測到了沒有」變成確定的事。
"""

from __future__ import annotations

import argparse
import socket
import struct
import sys
import time

MAGIC, VERSION = 0x5343, 0x01
CMD_NOP, CMD_JOINT, CMD_POSE, CMD_GRIPPER = 0x00, 0x01, 0x02, 0x03
CMD_ESTOP, CMD_RESUME = 0x10, 0x11

# §5 的狀態碼。**逐字對照 interface-spec.md §5 的表，不要憑記憶寫**——
# 2026/12/08 第一版就是憑記憶寫的，0x01–0x06 六個全錯，而當時的假控制層
# 照同一份誤解寫，兩邊互相吻合所以測試全綠。
CMD_ACK, CMD_NACK = 0x80, 0x81
STATUS = {
    0x00: "OK",
    0x01: "NOT_IMPLEMENTED",
    0x02: "OUT_OF_RANGE",
    0x03: "ESTOP_ACTIVE",
    0x04: "BAD_CRC",
    0x05: "BAD_VERSION",
    0x06: "STALE",
    0x07: "BAD_LENGTH",
    0x08: "UNKNOWN_CMD",
}
OK, NOT_IMPLEMENTED, OUT_OF_RANGE, ESTOP_ACTIVE = 0x00, 0x01, 0x02, 0x03
BAD_CRC, BAD_VERSION, STALE, BAD_LENGTH, UNKNOWN_CMD = 0x04, 0x05, 0x06, 0x07, 0x08


def parse_response(data: bytes) -> tuple[int | None, int | None, str]:
    """拆 §5 的回應包，回傳 (acked_seq, status, 說明)。

    回應包 = 20 bytes 標頭（與指令包同格式，cmd_type 為 0x80 ACK / 0x81 NACK）
             + 5 bytes payload（uint32 acked_seq + uint8 status）+ 2 bytes CRC
             = 27 bytes。

    不要用「取最後一個 byte」當狀態碼——最後一個 byte 是 CRC 的高位元組。
    """
    if len(data) < 27:
        return None, None, f"長度 {len(data)}，不足 27"
    m, v, cmd, seq, _ts, pl, _r = struct.unpack("<HBBIQB3s", data[:20])
    if m != MAGIC:
        return None, None, f"magic 0x{m:04X} 不是 0x{MAGIC:04X}"
    if cmd not in (CMD_ACK, CMD_NACK):
        return None, None, f"cmd_type 0x{cmd:02X} 不是 ACK/NACK"
    if pl != 5:
        return None, None, f"payload_len {pl} 不是 5"
    if crc16_ccitt(data[:-2]) != struct.unpack("<H", data[-2:])[0]:
        return None, None, "回應包自己的 CRC 不符"
    acked, status = struct.unpack("<IB", data[20:25])
    note = ""
    # ACK 配非零狀態、NACK 配 OK，都是兩個欄位互相矛盾，值得當場講出來
    if cmd == CMD_ACK and status != OK:
        note = f"（ACK 卻帶 {STATUS.get(status, status)}）"
    if cmd == CMD_NACK and status == OK:
        note = "（NACK 卻帶 OK）"
    return acked, status, note


def now_us() -> int:
    """Unix epoch 牆鐘微秒（§2.4）。

    不要換成 perf_counter / monotonic：epoch 不同，跨行程相減無意義。
    本工具只是當訊號源，解析度不影響驗收，所以不走 ctypes 版本。
    """
    return time.time_ns() // 1000


def crc16_ccitt(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def build(cmd_type: int, seq: int, payload: bytes = b"",
          *, lie_len: int | None = None, break_crc: bool = False,
          truncate: int | None = None) -> bytes:
    """照 §7 組一個封包；三個關鍵字參數用來精確地弄壞它。

    lie_len    寫進 payload_len 欄位的假值（datagram 的實際長度不變）
    break_crc  CRC 的最低位元翻轉。只翻一個 bit，確保其餘欄位完全合法——
               測試失敗時可以確定原因就是 CRC，不是別的欄位也壞了
    truncate   payload 只留這麼多 bytes，但 payload_len 欄位與 CRC 都照
               原本的完整長度算。用來構造「§2.5 第 1 項擋得下、第 4 項
               擋不下」的封包，見 scenario_5 的說明
    """
    declared = len(payload) if lie_len is None else lie_len
    header = struct.pack("<HBBIQB3s", MAGIC, VERSION, cmd_type, seq,
                         now_us(), declared, b"\x00\x00\x00")
    body = header + payload
    crc = crc16_ccitt(body)
    if break_crc:
        crc ^= 0x0001
    if truncate is not None:
        body = header + payload[:truncate]
    return body + struct.pack("<H", crc)


def joint_payload(degrees) -> bytes:
    # round() 而非 int()：int() 向零截斷，1.001 * 1000 在浮點下是 1000.9999999999999。
    return struct.pack("<6i", *(round(d * 1000) for d in degrees))


class Link:
    """送封包，並在 assert 模式下收回應。"""

    def __init__(self, host: str, port: int, assert_mode: bool,
                 status_port: int, timeout: float = 0.3) -> None:
        self.addr = (host, port)
        self.assert_mode = assert_mode
        self.seq = 0
        self.results: list[tuple[bool, str]] = []
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.rx = None
        if assert_mode:
            self.rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.rx.settimeout(timeout)
            try:
                self.rx.bind((host, status_port))
            except OSError as exc:
                print(f"[錯誤] 綁不住狀態埠 {status_port}：{exc}\n"
                      f"       控制層若已經綁走它，改用 script 模式（拿掉 --assert-mode）。",
                      file=sys.stderr)
                raise SystemExit(2)

    def send(self, pkt: bytes) -> None:
        self.sock.sendto(pkt, self.addr)

    def next_seq(self) -> int:
        self.seq += 1
        return self.seq

    def expect(self, what: str, want: int | None,
               for_seq: int | None = None) -> None:
        """script 模式只印出期待；assert 模式真的去收回應並比對。

        for_seq  指定要比對哪一包的回應。連送多包時不能假設回應依序抵達，
                 所以用 acked_seq 配對，最多多讀 4 包去找它。
        """
        if not self.assert_mode:
            print(f"      應看到：{what}")
            return
        name = STATUS.get(want, f"0x{want:02X}") if want is not None else "（無回應）"
        try:
            data, _ = self.rx.recvfrom(512)
        except socket.timeout:
            ok = want is None
            self._record(ok, f"{what}｜收到：無回應（等 {name}）")
            return
        for _ in range(4):
            acked, got, note = parse_response(data)
            if got is None:
                self._record(False, f"{what}｜回應包不合規格：{note}")
                return
            if for_seq is None or acked == for_seq:
                break
            try:                      # 不是要找的那一包，再讀一個
                data, _ = self.rx.recvfrom(512)
            except socket.timeout:
                self._record(False, f"{what}｜沒收到 seq={for_seq} 的回應")
                return
        else:
            self._record(False, f"{what}｜連讀 4 包都不是 seq={for_seq} 的回應")
            return
        got_name = STATUS.get(got, f"0x{got:02X}")
        tag = f"（acked_seq={acked}）" if for_seq is not None else ""
        self._record(got == want, f"{what}｜收到：{got_name}{tag}{note}")

    def _record(self, ok: bool, msg: str) -> None:
        self.results.append((ok, msg))
        print(f"      {'PASS' if ok else 'FAIL'}  {msg}")

    def drain(self) -> None:
        """丟掉殘留的回應，避免上一個情境的尾巴污染下一個。"""
        if not self.assert_mode:
            return
        self.rx.settimeout(0.02)
        try:
            while True:
                self.rx.recvfrom(512)
        except (socket.timeout, OSError):
            pass
        self.rx.settimeout(0.3)


# ---------------------------------------------------------------------------
# 情境
# ---------------------------------------------------------------------------


def probe_baseline(L: Link, timed_out: bool, why: str) -> None:
    """用一個舊 seq 的 NOP 探 watchdog 有沒有逾時（§6.2）。

    基準還在 → STALE：期間沒有逾時。
    基準被清 → OK：期間逾時過，探針被當成新基準接受。
    探針被判 STALE 時不重置 watchdog、不推進基準，不會干擾後面的步驟；
    被接受時它成為新基準（seq 1），之後 next_seq() 一定比它大，也不干擾。
    """
    L.send(build(CMD_NOP, 1))
    L.expect(why, OK if timed_out else STALE)


def warm_up(L: Link, seconds: float = 0.5, hz: float = 100.0) -> None:
    """先送一段正常封包，讓控制層進入穩定狀態並建立 seq 基準。

    沒有這一段，有些情境測到的會是「剛啟動」而不是「運行中遇到異常」，
    那是兩種不同的狀態。
    """
    n = int(seconds * hz)
    for _ in range(n):
        L.send(build(CMD_JOINT, L.next_seq(), joint_payload([0] * 6)))
        time.sleep(1.0 / hz)
    L.drain()


def scenario_1(L: Link, args) -> None:
    print("\n[1] 越界的 JOINT —— 夾限執行、OUT_OF_RANGE、仍重置 watchdog")
    warm_up(L)
    print("  送第 1 軸 = 999 度的 JOINT（必定超出任何校正行程），間隔 120 ms 送兩次")
    # 兩次之間只有越界的 JOINT。從暖身最後一包算起超過 200 ms，
    # 所以越界的 JOINT 若沒有重置 watchdog，到探針時一定已經逾時。
    for _ in range(2):
        L.send(build(CMD_JOINT, L.next_seq(), joint_payload([999, 0, 0, 0, 0, 0])))
        L.expect("OUT_OF_RANGE（夾限後執行）", OUT_OF_RANGE)
        time.sleep(0.12)
    print("      應看到：控制層摘要的 J1 往限位走（每週期一步），不是停在原地。")
    print("              回應碼只說「被夾限」，手臂有沒有動要看摘要；")
    print("              走到限位停住要另外測，見驗收文件情境一。")
    probe_baseline(L, timed_out=False,
                   why="探針回 STALE：越界的 JOINT 有重置 watchdog。"
                       "回 OK 代表期間逾時了，越界被當成不合法")

    print("  送一個正常 JOINT，回到 0")
    L.send(build(CMD_JOINT, L.next_seq(), joint_payload([0] * 6)))
    L.expect("OK", OK)


def scenario_2(L: Link, args) -> None:
    print("\n[2] 壞掉的 CRC —— 丟棄、BAD_CRC、不重置 watchdog")
    warm_up(L)
    print("  送一個其餘欄位完全合法、只有 CRC 翻了一個 bit 的 JOINT")
    L.send(build(CMD_JOINT, L.next_seq(), joint_payload([0] * 6), break_crc=True))
    L.expect("BAD_CRC，而且這一包不執行、seq 基準不前進", BAD_CRC)

    print("  連送 250 ms 的壞 CRC —— watchdog 應該要逾時")
    end = time.perf_counter() + 0.25
    while time.perf_counter() < end:
        L.send(build(CMD_JOINT, L.next_seq(), joint_payload([0] * 6), break_crc=True))
        time.sleep(0.01)
    L.drain()
    probe_baseline(L, timed_out=True,
                   why="探針回 OK：250 ms 只有壞 CRC，watchdog 逾時、基準被清。"
                       "回 STALE 代表壞 CRC 被當成「有收到東西」而重置了 watchdog")


def scenario_3(L: Link, args) -> None:
    print("\n[3] 停送 300 ms —— 保持狀態、扭矩開著、清 seq 基準")
    warm_up(L, seconds=1.0)
    high = L.seq
    print(f"  已送到 seq = {high}，現在停送 300 ms")
    time.sleep(0.30)
    print("      應看到：200 ms 時進入保持狀態，而且**扭矩仍然開啟**")
    print("              （扭矩關掉手臂會因自重垮下，第 5 步接真機時就是掉下去）")

    print("  送一個 seq = 1 的 JOINT —— 模擬 B 的橋接程式重啟")
    L.send(build(CMD_JOINT, 1, joint_payload([0] * 6)))
    L.expect(f"**被接受**（不是 STALE）。seq 1 遠小於 {high}，"
             f"但 watchdog 逾時已清掉基準", OK)
    print("      這一項是整組測試裡最值錢的：前三項寫對、這一項寫錯的程式，")
    print("      單機測試完全正常，要等下學期 B 重啟那一刻才爆。")


def scenario_4(L: Link, args) -> None:
    print("\n[4] ESTOP → JOINT → RESUME —— 拒絕執行但仍重置 watchdog")
    warm_up(L)
    print("  送 ESTOP")
    L.send(build(CMD_ESTOP, L.next_seq()))
    L.expect("OK，手臂立即停止並保持位置", OK)

    print("  急停期間送 3 個 JOINT，每個間隔 80 ms（總共 240 ms > watchdog）")
    for _ in range(3):
        L.send(build(CMD_JOINT, L.next_seq(), joint_payload([10, 0, 0, 0, 0, 0])))
        L.expect("ESTOP_ACTIVE，不執行", ESTOP_ACTIVE)
        time.sleep(0.08)
    probe_baseline(L, timed_out=False,
                   why="探針回 STALE：240 ms 只有被拒的 JOINT，仍沒有逾時。"
                       "回 OK 代表被拒的封包沒有重置 watchdog，急停與逾時同時成立")

    print("  送 NOP")
    L.send(build(CMD_NOP, L.next_seq()))
    L.expect("OK —— 急停期間 NOP 照常接受", OK)

    print("  送 RESUME，再送一個正常 JOINT")
    L.send(build(CMD_RESUME, L.next_seq()))
    L.expect("OK，急停解除", OK)
    L.send(build(CMD_JOINT, L.next_seq(), joint_payload([0] * 6)))
    L.expect("OK，恢復正常執行", OK)


def scenario_5(L: Link, args) -> None:
    print("\n[5] 說謊的 payload_len —— 測 §2.5 的檢查順序")
    warm_up(L)

    # 第一發：payload_len 宣稱 200。這一發兩道關都擋得下
    # （第 1 項 datagram 不自洽，第 4 項 200 != JOINT 規定的 24），
    # 所以它只確認「有擋」，不區分順序。
    print("  (a) payload_len 宣稱 200，datagram 實際 46 —— 兩道關都該擋下")
    L.send(build(CMD_JOINT, L.next_seq(), joint_payload([0] * 6), lie_len=200))
    L.expect("BAD_LENGTH", BAD_LENGTH)

    # 第二發才是真正測順序的。payload_len = 24，**完全符合 JOINT 的規定**，
    # 所以第 4 項放行；但 datagram 被截短，只有第 1 項抓得到。
    #   順序正確（先驗自洽）→ BAD_LENGTH
    #   順序錯誤（先算 CRC）→ CRC 算在截短後的範圍上、對不起來 → BAD_CRC
    # 2026/12/08 第一版只有 (a)，而 (a) 無法分辨這兩種實作——
    # 一個測不出它聲稱要測的東西的測試，比沒有更糟。
    print("  (b) payload_len = 24（符合 JOINT 規定），但 datagram 被截短")
    L.send(build(CMD_JOINT, L.next_seq(), joint_payload([0] * 6), truncate=10))
    L.expect("BAD_LENGTH。若回 BAD_CRC，代表第 1 項（datagram 自洽）"
             "被放在 CRC 之後——這一發第 4 項放行，只有第 1 項抓得到",
             BAD_LENGTH)
    print("      行為上都是丟棄，光看手臂看不出差別；錯的是回報給 B 的理由。")
    print("      §2.5 要求第 1 項排在 CRC 之前，因為 CRC 的涵蓋範圍由 payload_len")
    print("      決定——先信一個造假的長度再去算，在 C 裡會直接讀到 buffer 之外。")


def scenario_6(L: Link, args) -> None:
    print("\n[6] RESUME 之後的跳動 —— 規格未定義，單步幅度限制應夾住")
    warm_up(L)
    print("  ESTOP，然後送一串越來越遠的 JOINT（全部會被拒）")
    L.send(build(CMD_ESTOP, L.next_seq()))
    L.drain()
    for d in (5, 15, 30, 50):
        L.send(build(CMD_JOINT, L.next_seq(), joint_payload([d, 0, 0, 0, 0, 0])))
        time.sleep(0.02)
    L.drain()

    print("  RESUME，然後送最後那個很遠的目標")
    L.send(build(CMD_RESUME, L.next_seq()))
    L.drain()
    L.send(build(CMD_JOINT, L.next_seq(), joint_payload([50, 0, 0, 0, 0, 0])))
    time.sleep(0.05)
    print("      應看到：手臂**分多個週期**走過去，不是一步跳到 50 度")
    print("      （單步幅度限制要夾住它。急停期間手臂停在 0，操作者的手卻移到了 50，")
    print("        這個落差規格沒有規定怎麼處理。）")
    print("      若你的實作不是這樣，把實際行為寫進 lab log —— 這是規格的缺口，不是 bug")


def scenario_7(L: Link, args) -> None:
    print("\n[7] 同週期 [ESTOP, JOINT] —— ESTOP 不可被抽乾丟掉（F-80）")
    warm_up(L)

    # 關鍵：兩包之間不等回應、不 sleep。localhost 上兩包相差數十微秒，
    # 100 Hz 的控制層必定在同一個週期裡抽到它們。
    # 情境 4 每送一包就等一個回應，間隔遠大於一個週期，所以永遠測不到這件事。
    s_estop = L.next_seq()
    s_joint = L.next_seq()
    print("  連送 ESTOP 與 JOINT，中間不等回應（兩包相差數十 µs）")
    L.send(build(CMD_ESTOP, s_estop))
    L.send(build(CMD_JOINT, s_joint, joint_payload([30, 0, 0, 0, 0, 0])))

    L.expect("ESTOP 回 OK", OK, for_seq=s_estop)
    L.expect("JOINT 回 **ESTOP_ACTIVE**。若回 OK，代表 ESTOP 被"
             "「抽乾只留最新一包」丟掉了，手臂會照著 JOINT 動（F-80）",
             ESTOP_ACTIVE, for_seq=s_joint)

    print("  收拾：送 RESUME，讓後面的情境不是從急停狀態開始")
    L.send(build(CMD_RESUME, L.next_seq()))
    L.expect("OK", OK)


def scenario_8(L: Link, args) -> None:
    print("\n[8] 同週期 [JOINT, ESTOP] —— 先到的 JOINT 不可蓋掉保持位置（F-83）")
    warm_up(L)

    # F-80 的反方向。JOINT 先到、先被收下；ESTOP 接著設好保持位置。
    # 週期結束時若照常採用「這一週期最後的 JOINT 目標」，保持位置就被蓋掉，
    # 手臂照著急停前的那一包走。
    #
    # 這一項的判定**看不出來**：JOINT 處理當下急停還沒生效，回 OK 是對的；
    # ESTOP 也回 OK。有沒有這個錯，回應碼完全一樣，只能看手臂位置。
    s_joint = L.next_seq()
    s_estop = L.next_seq()
    print("  連送 JOINT（第 1 軸 30 度）與 ESTOP，中間不等回應")
    L.send(build(CMD_JOINT, s_joint, joint_payload([30, 0, 0, 0, 0, 0])))
    L.send(build(CMD_ESTOP, s_estop))
    L.expect("JOINT 回 OK（處理它的當下急停還沒生效）", OK, for_seq=s_joint)
    L.expect("ESTOP 回 OK", OK, for_seq=s_estop)

    # 撐過一個每秒摘要，讓急停中的位置印得出來。NOP 在急停期間照常接受，
    # 會重置 watchdog，所以摘要顯示的是急停，不是逾時保持。
    print("  急停中持續送 NOP 1.2 秒，等控制層印出一行摘要")
    end = time.perf_counter() + 1.2
    while time.perf_counter() < end:
        L.send(build(CMD_NOP, L.next_seq()))
        time.sleep(0.01)
    L.drain()
    print("      應看到：急停那一行摘要的 J1 是 0.000°（急停前的位置）。")
    print("              J1 若往 30° 走，就是 F-83：先到的 JOINT 把保持位置蓋掉了。")

    print("  收拾：送 RESUME")
    L.send(build(CMD_RESUME, L.next_seq()))
    L.expect("OK", OK)


SCENARIOS = {
    "1": scenario_1, "2": scenario_2, "3": scenario_3,
    "4": scenario_4, "5": scenario_5, "6": scenario_6,
    "7": scenario_7, "8": scenario_8,
}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="往控制層注入異常封包，驗收 pyctrl 第 4 步")
    ap.add_argument("which", nargs="+",
                    help="情境編號 1–8，或 all")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=49200, help="指令埠")
    ap.add_argument("--status-port", type=int, default=49201)
    ap.add_argument("--assert-mode", action="store_true",
                    help="綁 49201 收回應並自動判定（控制層要有送回應）")
    args = ap.parse_args(argv)

    names = list(SCENARIOS) if "all" in args.which else args.which
    bad = [n for n in names if n not in SCENARIOS]
    if bad:
        ap.error(f"沒有這些情境：{bad}；可用的是 {list(SCENARIOS)} 或 all")

    L = Link(args.host, args.port, args.assert_mode, args.status_port)
    print(f"目標 {args.host}:{args.port}　模式："
          f"{'assert（自動判定）' if args.assert_mode else 'script（看自己的 log）'}")

    for n in names:
        SCENARIOS[n](L, args)
        time.sleep(0.3)
        L.drain()

    if args.assert_mode and L.results:
        passed = sum(1 for ok, _ in L.results if ok)
        print(f"\n{'='*60}\n{passed} / {len(L.results)} 通過")
        for ok, msg in L.results:
            if not ok:
                print(f"  FAIL  {msg}")
        return 0 if passed == len(L.results) else 1

    print("\n（script 模式：本工具只負責送，判定看你的 log。"
          "驗收條件見 docs/pyctrl-step4-acceptance.md）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
