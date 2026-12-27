#!/usr/bin/env python3
"""
timeout_probe.py — 全速 sync_read 的逾時量測（V-35，12/03 劑量反應實驗的進版控版本）

用途
    把 LeRobot 匯流排的 default_timeout 設成指定值，以全速連續 sync_read 讀
    follower 六顆馬達的 Present_Position，逐筆記下每一次讀取的耗時與成敗。

    V-35 問的是：default_timeout = 8 ms 時，重試還救不救得回來？
    由 F-76，成功讀取的最壞延遲 = read_retries × default_timeout，
    8 ms 是把最壞情況壓進 60 Hz 一個 frame（16.7 ms）的上限值。

    12/03 做過同一種實驗（50／20／100 ms 與 20 ms 延長 600 秒，week13 §12），
    但那天的腳本與原始資料都沒有進版控（week16 §4.3）。這支工具補上這個缺口：
    做法相同，而且輸出的 metadata 會記下所有會影響結果的設定。

唯讀（conventions §7 的兩道防線）
    1. 只呼叫 bus.connect() 與 bus.sync_read()，不呼叫 follower.connect()——
       後者會走 configure()，離開 torque_disabled() 時把扭矩強制打開（F-67）
    2. 匯流排包在 ReadOnlyBus 裡，它只暴露 read()，而且每次讀取前都檢查暫存器
       名稱在 ALLOWED_REGISTERS 裡；斷線時明確要求 disable_torque=False，
       不讓 LeRobot 的預設值在收尾時改動扭矩
    所以這支工具不改變手臂的任何狀態：扭矩原本開著就維持開著，關著就維持關著。
    開頭與結尾各讀一次 Torque_Enable 寫進 metadata，讓資料自己說明當時的扭矩狀態。

量測不干擾（沿用 cadence.py 的原則）
    - 迴圈中不寫檔、不配置記憶體：結果寫進預配置的 numpy 陣列，跑完才寫出
    - 計時只包住 sync_read 這一個呼叫；每分鐘一行的進度輸出落在兩次讀取之間，
      不在任何量到的區間裡
    - 間隔用 perf_counter_ns()；牆鐘只在開頭取一次

門檻（C-48：一律用絕對值，並寫明來由）
    TAIL_MS = 6.0　「長尾」的門檻。12/03 的 100 ms 組 11.2 萬次讀取中，沒有重試的
                   讀取最慢是 4.41 ms；8 ms 下第一次重試的讀取至少約 9 ms。
                   6 ms 落在兩者之間，20 ms 的舊門檻在 8 ms 下會漏掉所有長尾
    BOUND_MARGIN_MS = 5.0　超界檢查的餘裕。上界只算等待逾時的時間，成功那一次
                   讀取本身還要再加上去（12/03：20 ms 組 max 40.58，比 40 多 0.58）；
                   取 5 ms 是因為它大於上面那個 4.41 ms

    超過 retries × timeout + 5 ms 的成功讀取不應該存在。出現了就表示逾時設定
    沒有生效（例如 LeRobot 改版、設定的時機不對），結論不能用——C-44：
    工具要能偵測自己的前提失效。

失敗的代價
    sync_read 用完所有重試會丟 ConnectionError。這種讀取也計時並保留，
    它的耗時就是 F-77 推出來、還沒量過的 (retries + 1) × timeout。

用法
    # 先驗證工具本身（不需硬體，不 import LeRobot）
    python tools/timeout_probe.py --port fake --timeout-ms 8 --seconds 20 --label fake-check

    # V-35：8 ms，600 秒（V-35 要求至少 600 秒）
    python tools/timeout_probe.py --port COM15 --timeout-ms 8 --label v35

    # 有時間再補的對照組（week16 §4.3：資料不在 repo 時，20 ms 與 50 ms 一起重跑）
    python tools/timeout_probe.py --port COM15 --timeout-ms 20 --seconds 120 --label rerun-20

    輸出寫到 snapshots/timeout/：<時間>_<label>_<逾時>ms.csv 與 .json。
    Ctrl+C 可提前結束，已記錄的資料仍會寫檔。
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import platform
import signal
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

SCRIPT_VERSION = "1.0 (2026-12-27)"

TAIL_MS = 6.0
BOUND_MARGIN_MS = 5.0
POSITION_REGISTER = "Present_Position"
ALLOWED_REGISTERS = frozenset({POSITION_REGISTER, "Torque_Enable"})

# 讀取結果的狀態碼
ST_OK = 0
ST_CONNECTION = 1   # ConnectionError：重試用完
ST_OTHER = 2        # 其他例外（例如馬達拒絕這次讀取的 RuntimeError）

# 連續失敗到這個次數就停：那已經不是在量逾時，是線掉了或手臂斷電
MAX_CONSECUTIVE_FAIL = 50

# 預配置的容量：每秒最多幾次讀取。12/03 實測約 930 次／秒（11 萬次／120 秒），
# 取兩倍多。滿了就提前結束並在 metadata 標明，不在迴圈中擴充陣列
MAX_READS_PER_S = 2500


# ---------------------------------------------------------------------------
# 匯流排
# ---------------------------------------------------------------------------


class ReadOnlyBus:
    """包住 LeRobot 的 bus，只允許讀 ALLOWED_REGISTERS（第二道防線）。"""

    def __init__(self, port: str, robot_id: str, timeout_ms: int) -> None:
        from lerobot.robots.so_follower import SO101Follower, SO101FollowerConfig

        follower = SO101Follower(SO101FollowerConfig(port=port, id=robot_id))
        self._bus = follower.bus
        bus_cls = type(self._bus)
        self.timeout_before = getattr(bus_cls, "default_timeout", None)
        if self.timeout_before is None:
            raise RuntimeError(f"{bus_cls.__name__} 沒有 default_timeout，"
                               "LeRobot 可能改版了，先跑 tools/probe_lerobot.py")
        # 12/03 的做法（verification-list V-35）：改類別屬性，而且要在 connect 之前。
        # connect 時才把逾時交給底層，之後再改不會生效
        bus_cls.default_timeout = timeout_ms
        self.timeout_set = bus_cls.default_timeout
        self.bus_class = f"{bus_cls.__module__}.{bus_cls.__qualname__}"
        self._bus.connect()

    def read(self, register: str, num_retry: int, normalize: bool = True):
        if register not in ALLOWED_REGISTERS:
            raise PermissionError(f"timeout_probe 是唯讀工具，不允許讀寫 {register}")
        return self._bus.sync_read(register, normalize=normalize, num_retry=num_retry)

    def close(self) -> None:
        try:
            self._bus.disconnect(disable_torque=False)
        except TypeError:
            # 這個版本的 disconnect 不收這個參數。不呼叫它，讓行程結束時關掉序列埠，
            # 避免它照預設把扭矩關掉、手臂垂下來
            print("[warn] disconnect() 不支援 disable_torque=False，"
                  "略過，序列埠在程式結束時關閉", file=sys.stderr)


class FakeBus:
    """不碰硬體的替身，用來驗證工具本身。

    行為照 12/03 的實測與 F-76、F-77 的模型：一次嘗試約 1.06 ms；
    每 2000 次嘗試約有一次不回應，等滿逾時再重試；重試用完丟 ConnectionError。
    """

    timeout_before = 50
    bus_class = "fake"

    def __init__(self, timeout_ms: int, p_miss: float = 1 / 2000, seed: int = 1) -> None:
        self.timeout_set = timeout_ms
        self._timeout_s = timeout_ms / 1000
        self._p_miss = p_miss
        self._rng = np.random.default_rng(seed)

    @staticmethod
    def _spin(seconds: float) -> None:
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            pass

    def read(self, register: str, num_retry: int, normalize: bool = True):
        if register not in ALLOWED_REGISTERS:
            raise PermissionError(f"timeout_probe 是唯讀工具，不允許讀寫 {register}")
        if register == "Torque_Enable":
            return {f"motor_{i}": 1 for i in range(1, 7)}
        for attempt in range(num_retry + 1):
            if self._rng.random() < self._p_miss:
                time.sleep(self._timeout_s)
                continue
            self._spin(0.00106)
            return {f"motor_{i}": 0.0 for i in range(1, 7)}
        raise ConnectionError(f"Failed to sync read '{register}' after {num_retry + 1} tries.")

    def close(self) -> None:
        pass


# ---------------------------------------------------------------------------
# 量測
# ---------------------------------------------------------------------------

_stop = False


def _on_sigint(signum, frame) -> None:  # noqa: ARG001
    # 只設旗標（F-84：Python 3.12 下 Ctrl+C 落在 except 與 break 之間會收不了尾）
    global _stop
    _stop = True


def run(bus, retries: int, seconds: float):
    cap = int(seconds * MAX_READS_PER_S) + 1000
    lat = np.zeros(cap, dtype=np.int64)
    status = np.zeros(cap, dtype=np.int8)
    first_errors: list[str] = []   # 只在失敗時才 append，最多 5 筆
    n = 0
    consecutive_fail = 0
    end_reason = "time"

    t_begin = time.perf_counter_ns()
    t_end = t_begin + int(seconds * 1e9)
    next_report = t_begin + 60_000_000_000

    while True:
        if _stop:
            end_reason = "interrupted"
            break
        if n >= cap:
            end_reason = "buffer_full"
            break
        t0 = time.perf_counter_ns()
        if t0 >= t_end:
            break
        err = None
        try:
            bus.read(POSITION_REGISTER, num_retry=retries)
            st = ST_OK
        except ConnectionError as exc:
            st, err = ST_CONNECTION, exc
        except Exception as exc:  # noqa: BLE001 — 其他失敗也是資料，記下來繼續
            st, err = ST_OTHER, exc
        t1 = time.perf_counter_ns()
        lat[n] = t1 - t0
        status[n] = st
        # 錯誤訊息的格式化放在計時之後，不算進這次讀取的耗時
        if err is not None and len(first_errors) < 5:
            first_errors.append(f"#{n} {type(err).__name__}: {err}")
        n += 1

        if st == ST_OK:
            consecutive_fail = 0
        else:
            consecutive_fail += 1
            if consecutive_fail >= MAX_CONSECUTIVE_FAIL:
                end_reason = "consecutive_failures"
                break

        if t1 >= next_report:
            # 這行在兩次讀取之間，不在任何量到的區間裡
            print(f"  {(t1 - t_begin) / 1e9:5.0f} 秒　{n} 次讀取　"
                  f"失敗 {int(np.count_nonzero(status[:n]))}", flush=True)
            next_report += 60_000_000_000

    elapsed_s = (time.perf_counter_ns() - t_begin) / 1e9
    return lat[:n].copy(), status[:n].copy(), end_reason, elapsed_s, first_errors


def summarise(lat: np.ndarray, status: np.ndarray, retries: int, timeout_ms: float) -> dict:
    ok = lat[status == ST_OK] / 1e6
    fail_conn = lat[status == ST_CONNECTION] / 1e6
    fail_other = lat[status == ST_OTHER] / 1e6
    bound_ms = retries * timeout_ms
    over_bound = ok[ok > bound_ms + BOUND_MARGIN_MS]

    out: dict = {
        "reads": int(len(lat)),
        "ok": int(len(ok)),
        "connection_errors": int(len(fail_conn)),
        "other_errors": int(len(fail_other)),
        "bound_ms": bound_ms,
        "bound_check_ms": bound_ms + BOUND_MARGIN_MS,
        "over_bound": int(len(over_bound)),
        "tail_threshold_ms": TAIL_MS,
    }
    if len(ok):
        tails = np.sort(ok[ok > TAIL_MS])
        out.update({
            "p50_ms": round(float(np.percentile(ok, 50)), 4),
            "p99_ms": round(float(np.percentile(ok, 99)), 4),
            "p99_9_ms": round(float(np.percentile(ok, 99.9)), 4),
            "max_ms": round(float(ok.max()), 4),
            "over_tail": int(len(tails)),
            "over_20ms": int(np.count_nonzero(ok > 20.0)),
            "tail_values_ms": [round(float(v), 3) for v in tails[-200:]],
        })
    if len(fail_conn):
        out["connection_error_cost_ms"] = {
            "expected": (retries + 1) * timeout_ms,
            "min": round(float(fail_conn.min()), 3),
            "p50": round(float(np.percentile(fail_conn, 50)), 3),
            "max": round(float(fail_conn.max()), 3),
        }
    return out


def git_rev() -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=Path(__file__).resolve().parent, stderr=subprocess.DEVNULL, text=True,
        ).strip()
    except Exception:  # noqa: BLE001
        return None


def lerobot_version() -> str | None:
    try:
        import lerobot  # noqa: PLC0415
        return getattr(lerobot, "__version__", "unknown")
    except Exception:  # noqa: BLE001
        return None


def read_torque(bus, retries: int):
    """讀 Torque_Enable 當作 metadata；讀不到回 None，不中斷實驗。"""
    try:
        values = bus.read("Torque_Enable", num_retry=retries, normalize=False)
        return {k: int(v) for k, v in dict(values).items()}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="全速 sync_read 的逾時量測（V-35）")
    ap.add_argument("--port", required=True, help="follower 的 COM port；或 fake（不碰硬體）")
    ap.add_argument("--timeout-ms", type=int, required=True,
                    help="default_timeout（ms）。V-35 用 8；12/03 用過 50、20、100")
    ap.add_argument("--retries", type=int, default=2,
                    help="sync_read 的 num_retry，預設 2 = LeRobot 的值（2 次重試 = 3 次嘗試，F-77）")
    ap.add_argument("--seconds", type=float, default=600.0, help="預設 600 秒（V-35 的最低要求）")
    ap.add_argument("--label", required=True, help="檔名標籤，例如 v35、rerun-20")
    ap.add_argument("--id", default="my_follower", help="LeRobot 的 robot id（找校正檔用）")
    ap.add_argument("--note", default="", help="自由備註，例如『teleop 之後、未斷電』")
    ap.add_argument("--out", default=None, help="輸出資料夾，預設 repo 的 snapshots/timeout/")
    args = ap.parse_args(argv)

    if args.timeout_ms <= 0 or args.retries < 0 or args.seconds <= 0:
        ap.error("--timeout-ms 與 --seconds 要大於 0，--retries 不能是負的")

    fake = args.port == "fake"
    bus = FakeBus(args.timeout_ms) if fake else ReadOnlyBus(args.port, args.id, args.timeout_ms)

    started = _dt.datetime.now().astimezone()
    wall_anchor_ns = time.time_ns()
    print(f"default_timeout：{bus.timeout_before} → {bus.timeout_set} ms（{bus.bus_class}）")
    print(f"重試 {args.retries} 次，上界 {args.retries * args.timeout_ms} ms；"
          f"跑 {args.seconds:g} 秒，Ctrl+C 可提前結束\n")

    torque_start = read_torque(bus, args.retries)
    signal.signal(signal.SIGINT, _on_sigint)
    try:
        lat, status, end_reason, elapsed_s, first_errors = run(bus, args.retries, args.seconds)
    finally:
        signal.signal(signal.SIGINT, signal.default_int_handler)
    torque_end = read_torque(bus, args.retries)
    bus.close()

    out_dir = Path(args.out) if args.out else \
        Path(__file__).resolve().parent.parent / "snapshots" / "timeout"
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{started:%Y%m%d_%H%M%S}_{args.label}_{args.timeout_ms}ms"
    csv_path = out_dir / f"{stem}.csv"
    np.savetxt(csv_path, np.column_stack([lat, status]), fmt="%d", delimiter=",",
               header="latency_ns,status", comments="")

    summary = summarise(lat, status, args.retries, args.timeout_ms)
    meta = {
        "script": "timeout_probe.py",
        "script_version": SCRIPT_VERSION,
        "git_rev": git_rev(),
        "started": started.isoformat(),
        "wall_anchor_ns": wall_anchor_ns,
        "label": args.label,
        "note": args.note,
        "fake": fake,
        "port": args.port,
        "robot_id": args.id,
        "register": POSITION_REGISTER,
        "default_timeout_ms": args.timeout_ms,
        "default_timeout_before_ms": bus.timeout_before,
        "bus_class": bus.bus_class,
        "read_retries": args.retries,
        "target_seconds": args.seconds,
        "elapsed_s": round(elapsed_s, 3),
        "end_reason": end_reason,
        "torque_enable_start": torque_start,
        "torque_enable_end": torque_end,
        "first_errors": first_errors,
        "status_codes": {"0": "OK", "1": "ConnectionError", "2": "其他例外"},
        "env": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "numpy": np.__version__,
            "lerobot": None if fake else lerobot_version(),
        },
        "clock": "time.perf_counter_ns() 只包住 sync_read；time.time_ns() 只取一次當錨點",
        "summary": summary,
    }
    json_path = out_dir / f"{stem}.json"
    json_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    s = summary
    print(f"\n結束原因：{end_reason}，{elapsed_s:.1f} 秒")
    print(f"讀取 {s['reads']} 次：成功 {s['ok']}、ConnectionError {s['connection_errors']}、"
          f"其他例外 {s['other_errors']}")
    if s["ok"]:
        print(f"成功的讀取：p50 {s['p50_ms']:.3f}　p99 {s['p99_ms']:.3f}　max {s['max_ms']:.3f} ms")
        print(f"超過 {TAIL_MS:g} ms 的長尾 {s['over_tail']} 筆（超過 20 ms 的 {s['over_20ms']} 筆）")
    if "connection_error_cost_ms" in s:
        c = s["connection_error_cost_ms"]
        print(f"ConnectionError 的耗時：{c['min']}–{c['max']} ms（F-77 預期 {c['expected']:g} ms）")
    print(f"Torque_Enable：開始 {torque_start}　結束 {torque_end}")
    for line in first_errors:
        print(f"  {line}")
    print(f"\n  {csv_path}\n  {json_path}")

    if s["over_bound"]:
        print(f"\n[警告] {s['over_bound']} 筆成功的讀取超過 {s['bound_check_ms']:g} ms"
              f"（上界 {s['bound_ms']:g} + 餘裕 {BOUND_MARGIN_MS:g}）。"
              "逾時設定可能沒有生效，這次的結論不能用。", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
