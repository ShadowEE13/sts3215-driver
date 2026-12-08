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

# §5 的錯誤碼。assert 模式用來把回應的數字翻成名字；
# 不在這裡列全也沒關係，未知的碼會原樣印出來。
ERR_NAMES = {
    0x00: "OK", 0x01: "BAD_VERSION", 0x02: "BAD_CRC", 0x03: "STALE",
    0x04: "OUT_OF_RANGE", 0x05: "ESTOP_ACTIVE", 0x06: "NOT_IMPLEMENTED",
    0x07: "BAD_LENGTH", 0x08: "UNKNOWN_CMD",
}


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
          *, lie_len: int | None = None, break_crc: bool = False) -> bytes:
    """照 §7 組一個封包；兩個關鍵字參數用來精確地弄壞它。

    lie_len    寫進 payload_len 欄位的假值（datagram 的實際長度不變）
    break_crc  CRC 的最低位元翻轉。只翻一個 bit，確保其餘欄位完全合法——
               這樣測試失敗時可以確定原因就是 CRC，不是別的欄位也壞了
    """
    declared = len(payload) if lie_len is None else lie_len
    header = struct.pack("<HBBIQB3s", MAGIC, VERSION, cmd_type, seq,
                         now_us(), declared, b"\x00\x00\x00")
    body = header + payload
    crc = crc16_ccitt(body)
    if break_crc:
        crc ^= 0x0001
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

    def expect(self, what: str, want: int | None) -> None:
        """script 模式只印出期待；assert 模式真的去收回應並比對。"""
        if not self.assert_mode:
            print(f"      應看到：{what}")
            return
        name = ERR_NAMES.get(want, f"0x{want:02X}") if want is not None else "（無回應）"
        try:
            data, _ = self.rx.recvfrom(512)
        except socket.timeout:
            ok = want is None
            self._record(ok, f"{what}｜收到：無回應（等 {name}）")
            return
        got = data[-1] if data else None          # 回應包最後一個 byte 是錯誤碼
        got_name = ERR_NAMES.get(got, f"0x{got:02X}" if got is not None else "?")
        ok = (got == want)
        self._record(ok, f"{what}｜收到：{got_name}")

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
# 六個情境
# ---------------------------------------------------------------------------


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
    print("  送一個第 1 軸 = 999 度的 JOINT（必定超出任何校正行程）")
    L.send(build(CMD_JOINT, L.next_seq(), joint_payload([999, 0, 0, 0, 0, 0])))
    L.expect("OUT_OF_RANGE，而且手臂走到限位停住（不是忽略這一包）", 0x04)

    print("  等 150 ms（< 200 ms watchdog）後送一個正常 JOINT")
    time.sleep(0.15)
    L.send(build(CMD_JOINT, L.next_seq(), joint_payload([0] * 6)))
    L.expect("OK —— 若回保持狀態或逾時，代表上一包錯誤地沒有重置 watchdog", 0x00)


def scenario_2(L: Link, args) -> None:
    print("\n[2] 壞掉的 CRC —— 丟棄、BAD_CRC、不重置 watchdog")
    warm_up(L)
    print("  送一個其餘欄位完全合法、只有 CRC 翻了一個 bit 的 JOINT")
    L.send(build(CMD_JOINT, L.next_seq(), joint_payload([0] * 6), break_crc=True))
    L.expect("BAD_CRC，而且這一包不執行、seq 基準不前進", 0x02)

    print("  連送 250 ms 的壞 CRC —— watchdog 應該要逾時")
    end = time.perf_counter() + 0.25
    while time.perf_counter() < end:
        L.send(build(CMD_JOINT, L.next_seq(), joint_payload([0] * 6), break_crc=True))
        time.sleep(0.01)
    L.drain()
    print("      應看到：進入保持狀態（壞封包不重置 watchdog，所以 200 ms 後必定逾時）")
    print("      這一步若沒逾時，代表壞 CRC 被錯誤地當成「有收到東西」")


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
             f"但 watchdog 逾時已清掉基準", 0x00)
    print("      這一項是整組測試裡最值錢的：前三項寫對、這一項寫錯的程式，")
    print("      單機測試完全正常，要等下學期 B 重啟那一刻才爆。")


def scenario_4(L: Link, args) -> None:
    print("\n[4] ESTOP → JOINT → RESUME —— 拒絕執行但仍重置 watchdog")
    warm_up(L)
    print("  送 ESTOP")
    L.send(build(CMD_ESTOP, L.next_seq()))
    L.expect("OK，手臂立即停止並保持位置", 0x00)

    print("  急停期間送 3 個 JOINT，每個間隔 80 ms（總共 240 ms > watchdog）")
    for _ in range(3):
        L.send(build(CMD_JOINT, L.next_seq(), joint_payload([10, 0, 0, 0, 0, 0])))
        L.expect("ESTOP_ACTIVE，不執行", 0x05)
        time.sleep(0.08)
    print("      應看到：**沒有**進入 watchdog 逾時。這些封包通過了 §2.5 五項驗證，")
    print("              只是執行階段被政策拒絕，所以照常重置 watchdog。")
    print("              若同時出現急停與逾時兩種狀態，就是這裡寫錯了。")

    print("  送 NOP")
    L.send(build(CMD_NOP, L.next_seq()))
    L.expect("OK —— 急停期間 NOP 照常接受", 0x00)

    print("  送 RESUME，再送一個正常 JOINT")
    L.send(build(CMD_RESUME, L.next_seq()))
    L.expect("OK，急停解除", 0x00)
    L.send(build(CMD_JOINT, L.next_seq(), joint_payload([0] * 6)))
    L.expect("OK，恢復正常執行", 0x00)


def scenario_5(L: Link, args) -> None:
    print("\n[5] 說謊的 payload_len —— 應回 BAD_LENGTH 而不是 BAD_CRC")
    warm_up(L)
    print("  payload 實際 24 bytes，但 payload_len 欄位宣稱 200")
    L.send(build(CMD_JOINT, L.next_seq(), joint_payload([0] * 6), lie_len=200))
    L.expect("BAD_LENGTH（0x07）。若回 BAD_CRC，代表檢查順序錯了——"
             "先信了造假的長度才算 CRC", 0x07)
    print("      行為上兩者都是丟棄，所以光看手臂看不出差別；")
    print("      錯的是回報給 B 的理由，B 會往錯的方向除錯。")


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
    print("      若你的實作不是這樣，把實際行為寫進 week14.md —— 這是規格的缺口，不是 bug")


SCENARIOS = {
    "1": scenario_1, "2": scenario_2, "3": scenario_3,
    "4": scenario_4, "5": scenario_5, "6": scenario_6,
}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="往控制層注入異常封包，驗收 pyctrl 第 4 步")
    ap.add_argument("which", nargs="+",
                    help="情境編號 1–6，或 all")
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
