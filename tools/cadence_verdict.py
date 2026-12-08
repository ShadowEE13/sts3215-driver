#!/usr/bin/env python3
"""
cadence_verdict.py — 把 cadence.py 的 run 檔讀成判決（W13 分析）

用途
    cadence.py 負責「記錄」，這支負責「判決」。輸入是 snapshots/cadence/ 底下
    成對的 .csv + .json，輸出是四個問題的答案，每個答案都附上它所根據的
    run 名稱與樣本數——沒有樣本數的結論不算結論。

v2 改了什麼（2026-12-08）
    v1 在 12/3 實驗室當場用過，暴露出三個錯：

    1. 只掃 teleop_ns。那天的長尾大多落在 observe_ns，v1 直接看不到。
       → 現在三個階段（observe / teleop / send）全掃，並且報出長尾落在哪一段。
          長尾在哪一段是有意義的：observe 與 teleop 是讀取（會重試），
          send 是寫入（不等回應），三者的失敗模式不同。

    2. 門檻用 5×中位數。中位數約 1.1 ms，5× 約 5.5 ms，於是把正常抖動
       也算成長尾；更糟的是 fake run 的 6.94 ms 被收進 Q3 的樣本池，
       害 Q3 的分布混進了一筆根本沒碰硬體的數字。
       → 改成絕對門檻 20 ms（--tail-ms 可改）。這個數字不是拍腦袋：
          60 Hz 的 frame 預算是 16.7 ms，超過一個 frame 才算「長尾」，
          門檻因此有物理意義，而不是跟著資料自己浮動。
          隨資料浮動的門檻會讓「資料越糟、門檻越高、看起來越正常」。

    3. fake run 沒有被排除。--port fake 不碰硬體，它的數字只能用來
       驗證 logger 本身，不能進任何關於硬體的結論。
       → 所有硬體結論一律排除 meta["fake"] 為真的 run，並在輸出中明講
          排除了幾個。

四個問題
    Q1  長尾盤點：有沒有、幾次、落在哪一段、發生率多少
    Q2  C-45 判決：retries=2 與 retries=0 的差別是什麼
    Q3  長尾長度 vs 逾時上界：長尾是否受 num_retry × default_timeout 約束
    Q4  殘差：長尾是「匯流排讓我們等」還是「OS 把 CPU 拿走」

    Q4 是只有 cadence 資料能回答的問題。單純量每段耗時無法分辨這兩者：
    前者 work_ns 變大，後者 work_ns 正常但週期間隔變大。
        殘差 = (t_start[i+1] - t_start[i]) - work_ns[i] - sleep_ns[i]
    殘差大而 work_ns 正常 = 被 OS 搶走；work_ns 大 = 真的在等匯流排。

不猜的原則
    retries 與 timeout 這兩個設定值，若 metadata 裡找不到，本工具**不會**
    預設成 2 與 50，而是標成 unknown 並在輸出中列出來。猜一個預設值會讓
    Q2 與 Q3 得到看起來合理但無從查核的結論——那比沒有結論更糟。

用法
    python tools/cadence_verdict.py                      # 預設讀 snapshots/cadence/
    python tools/cadence_verdict.py --dir <資料夾>
    python tools/cadence_verdict.py --tail-ms 16.7       # 改門檻
    python tools/cadence_verdict.py --include-fake       # 把 fake run 也列進來（僅供對照）
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np

SCRIPT_VERSION = "2.0 (2026-12-08：三階段全掃、絕對門檻、排除 fake)"

COLUMNS = [
    "tick", "t_start_ns", "observe_ns", "teleop_ns", "send_ns",
    "work_ns", "sleep_ns", "temp_read",
]
STAGES = ("observe_ns", "teleop_ns", "send_ns")

# metadata 裡 retries 可能的鍵名（不同版本的 cadence.py 寫法不同）
RETRY_KEYS = ("read_retries", "num_read_retries", "retries")
TIMEOUT_KEYS = ("default_timeout_ms", "default_timeout", "timeout_ms")


# ---------------------------------------------------------------------------
# 載入
# ---------------------------------------------------------------------------


class Run:
    """一個 run：csv 的逐週期資料 + json 的 metadata。"""

    def __init__(self, csv_path: Path, meta: dict, data: np.ndarray) -> None:
        self.path = csv_path
        self.name = csv_path.stem
        self.meta = meta
        self.data = data

        self.label = meta.get("label", "?")
        self.condition = meta.get("condition", "?")
        self.fake = bool(meta.get("fake", False))
        self.interrupted = bool(meta.get("interrupted", False))
        # aborted 是 cadence.py 1.2 才有的欄位：記錄迴圈是被哪個例外打斷的
        self.aborted = meta.get("aborted") or None

        self.retries = _first_key(meta, RETRY_KEYS)
        self.timeout_ms = _first_key(meta, TIMEOUT_KEYS)
        self.timeout_from_cli = False

        self.planned_ticks = None
        hz, secs = meta.get("target_hz"), meta.get("target_seconds")
        if hz and secs:
            self.planned_ticks = int(hz * secs)

    @property
    def short(self) -> str:
        return f"cond{self.condition}-{self.label}"

    def col(self, name: str) -> np.ndarray:
        return self.data[:, COLUMNS.index(name)]

    def clean(self) -> np.ndarray:
        """排除有讀溫度的週期：那些多了一次匯流排交易，不具代表性。"""
        return self.data[self.col("temp_read") == 0]

    def ended_early(self) -> bool:
        """迴圈是否提早結束（例外、中斷，或週期數明顯少於計畫）。"""
        if self.aborted or self.interrupted:
            return True
        if self.planned_ticks:
            return len(self.data) < self.planned_ticks * 0.9
        return False


def _first_key(meta: dict, keys: tuple[str, ...]):
    for k in keys:
        if k in meta and meta[k] is not None:
            return meta[k]
    # 有些版本把設定藏在巢狀結構裡
    for container in ("config", "args", "settings"):
        sub = meta.get(container)
        if isinstance(sub, dict):
            for k in keys:
                if sub.get(k) is not None:
                    return sub[k]
    return None


def load_runs(directory: Path) -> list[Run]:
    runs: list[Run] = []
    for csv_path in sorted(directory.glob("*.csv")):
        json_path = csv_path.with_suffix(".json")
        if not json_path.exists():
            print(f"[warn] {csv_path.name} 沒有對應的 .json，略過", file=sys.stderr)
            continue
        try:
            meta = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] {json_path.name} 讀不到：{exc}", file=sys.stderr)
            continue

        header = csv_path.read_text(encoding="utf-8").split("\n", 1)[0].strip()
        got = header.split(",")
        if got != COLUMNS:
            print(f"[warn] {csv_path.name} 欄位與預期不符，略過\n"
                  f"       預期 {COLUMNS}\n       實際 {got}", file=sys.stderr)
            continue

        data = np.loadtxt(csv_path, delimiter=",", skiprows=1,
                          dtype=np.int64, ndmin=2)
        if data.size == 0:
            print(f"[warn] {csv_path.name} 沒有資料列，略過", file=sys.stderr)
            continue
        runs.append(Run(csv_path, meta, data))
    return runs


# ---------------------------------------------------------------------------
# 長尾
# ---------------------------------------------------------------------------


def tails_of(run: Run, tail_ms: float) -> list[dict]:
    """掃三個階段，回傳每一筆超過門檻的紀錄。"""
    out = []
    clean = run.clean()
    if len(clean) == 0:
        return out
    thresh_ns = tail_ms * 1e6
    for stage in STAGES:
        col = clean[:, COLUMNS.index(stage)]
        for idx in np.flatnonzero(col > thresh_ns):
            out.append({
                "run": run.short,
                "stage": stage.removesuffix("_ns"),
                "tick": int(clean[idx, COLUMNS.index("tick")]),
                "ms": float(col[idx]) / 1e6,
            })
    out.sort(key=lambda r: r["ms"], reverse=True)
    return out


def _blame(rv: float | None) -> str:
    """由殘差的『正負號』判斷長尾的歸屬。大小不是依據，方向才是。

    等匯流排：work_ns 自己變大（時間記在那一段裡），迴圈為了追上進度
             把 sleep 壓掉，於是殘差變成負的。負得越多 = 那一段越久。
    OS 排程：work_ns 正常、sleep 正常，但下一個 t_start 遲到了——
             時間消失在兩個週期之間，殘差因此是明顯的正值。
    """
    if rv is None:
        return "—"
    if rv > 5.0:
        return "OS 排程"
    return "等匯流排"


def residual_ms(run: Run) -> np.ndarray:
    """殘差 = 實際週期間隔 − work − sleep。被 OS 搶走的時間。"""
    t = run.col("t_start_ns").astype(np.int64)
    work = run.col("work_ns").astype(np.int64)
    slp = run.col("sleep_ns").astype(np.int64)
    if len(t) < 2:
        return np.empty(0)
    return (np.diff(t) - work[:-1] - slp[:-1]) / 1e6


# ---------------------------------------------------------------------------
# 四個問題
# ---------------------------------------------------------------------------


def q1(runs: list[Run], tail_ms: float) -> list[dict]:
    print(f"\n{'='*72}\nQ1  長尾盤點（門檻 {tail_ms} ms，三個階段全掃）\n{'='*72}")
    all_tails: list[dict] = []
    total_ticks = 0

    print(f"{'run':<28}{'週期數':>8}{'長尾':>6}  {'落點':<28}")
    print("-" * 72)
    for r in runs:
        t = tails_of(r, tail_ms)
        all_tails.extend(t)
        n = len(r.clean())
        total_ticks += n
        if t:
            by_stage: dict[str, int] = {}
            for x in t:
                by_stage[x["stage"]] = by_stage.get(x["stage"], 0) + 1
            where = ", ".join(f"{k}×{v}" for k, v in sorted(by_stage.items()))
            where += f"  max {max(x['ms'] for x in t):.2f} ms"
        else:
            where = "—"
        flag = " ⚠提早結束" if r.ended_early() else ""
        print(f"{r.short:<28}{n:>8}{len(t):>6}  {where}{flag}")

    print("-" * 72)
    print(f"{'合計':<28}{total_ticks:>8}{len(all_tails):>6}")

    if all_tails:
        stage_count: dict[str, int] = {}
        for x in all_tails:
            stage_count[x["stage"]] = stage_count.get(x["stage"], 0) + 1
        print("\n長尾落在哪一段：")
        for k, v in sorted(stage_count.items(), key=lambda kv: -kv[1]):
            print(f"  {k:<10}{v:>4} 次  ({v/len(all_tails)*100:.0f}%)")
        if total_ticks:
            print(f"\n發生率：每 {total_ticks/len(all_tails):,.0f} 個週期 1 次")
        print("\n最長十筆：")
        for x in all_tails[:10]:
            print(f"  {x['ms']:>8.2f} ms   {x['run']:<24}{x['stage']:<10}tick {x['tick']}")
    else:
        print("\n沒有任何一筆超過門檻。")
    return all_tails


def q2(runs: list[Run], tail_ms: float) -> None:
    print(f"\n{'='*72}\nQ2  C-45 判決：retries 的作用\n{'='*72}")

    groups: dict[object, list[Run]] = {}
    for r in runs:
        groups.setdefault(r.retries, []).append(r)

    if list(groups) == [None]:
        print("metadata 裡找不到 retries 設定（試過："
              + ", ".join(RETRY_KEYS) + "）。")
        print("→ 無法判決。請確認 cadence.py 有把 --read-retries 寫進 metadata，")
        print("  或手動對照 run 名稱。本工具不替你猜預設值。")
        return

    print(f"{'retries':<10}{'run 數':>7}{'週期數':>10}{'長尾':>6}{'提早結束':>10}  說明")
    print("-" * 72)
    for key in sorted(groups, key=lambda k: (k is None, k)):
        grp = groups[key]
        ticks = sum(len(r.clean()) for r in grp)
        tails = sum(len(tails_of(r, tail_ms)) for r in grp)
        early = [r for r in grp if r.ended_early()]
        label = "unknown" if key is None else str(key)
        print(f"{label:<10}{len(grp):>7}{ticks:>10}{tails:>6}{len(early):>10}")
        for r in early:
            why = r.aborted or ("使用者中斷" if r.interrupted
                                else f"週期數 {len(r.data)} < 計畫 {r.planned_ticks}")
            print(f"{'':<33}└─ {r.short}：{why}")

    print("\n判讀：")
    print("  長尾多、硬失敗少  → 重試把『失敗』換成『延遲』")
    print("  長尾零、硬失敗多  → 沒有重試時，同一個事件直接變成連線中斷")
    print("  兩者都少          → 樣本不足，不要下結論")


def q3(runs: list[Run], tail_ms: float, include_fake: bool) -> None:
    print(f"\n{'='*72}\nQ3  長尾長度 vs 逾時上界\n{'='*72}")

    pool = [r for r in runs if include_fake or not r.fake]
    dropped = len(runs) - len(pool)
    if dropped:
        print(f"（已排除 {dropped} 個 fake run：不碰硬體的數字不能進硬體結論）\n")

    # 上界是「每一組設定」各自的，不是全體共用的。
    # 把 run 依 (timeout, retries) 分組後各自比對；混在一起比會把
    # retries=0 那組（本來就不該有上界）拿來否定 retries=2 那組的結論。
    configs: dict[tuple, list[Run]] = {}
    for r in pool:
        configs.setdefault((r.timeout_ms, r.retries), []).append(r)

    any_tail = False
    for (to, nr), grp in sorted(configs.items(), key=lambda kv: str(kv[0])):
        tails = [x for r in grp for x in tails_of(r, tail_ms)]
        desc = (f"default_timeout={to if to is not None else '?'} ms, "
                f"retries={nr if nr is not None else '?'}")
        ticks = sum(len(r.clean()) for r in grp)
        print(f"【{desc}】 {len(grp)} 個 run，{ticks} 個週期，長尾 {len(tails)} 筆")

        if not tails:
            print("   （無長尾，略過）\n")
            continue
        any_tail = True
        vals = np.array([x["ms"] for x in tails])
        print(f"   min {vals.min():.2f}   中位數 {np.median(vals):.2f}   "
              f"max {vals.max():.2f} ms")

        if to is not None and nr:
            ceiling = float(to) * int(nr)
            over = int((vals > ceiling).sum())
            print(f"   理論上界 = {to:g} × {nr} = {ceiling:g} ms")
            print(f"   實際最大 {vals.max():.2f} ms（上界的 {vals.max()/ceiling*100:.0f}%），"
                  f"超過上界 {over} 筆")
            print(f"   長尾/逾時比值：{vals.min()/float(to):.2f}× – {vals.max()/float(to):.2f}×")
            print("   → " + ("上界成立（F-76）" if over == 0
                             else "有長尾超過上界，F-76 需重新解釋"))
        else:
            miss = []
            if to is None:
                miss.append("default_timeout")
            if not nr:
                miss.append("retries")
            print(f"   無法比對上界：metadata 缺 {', '.join(miss)}。"
                  "本工具不替你猜預設值。")

        print("   分布（每 10 ms 一格）:")
        edges = np.arange(tail_ms, vals.max() + 10.0, 10.0)
        hist, _ = np.histogram(vals, bins=np.append(edges, edges[-1] + 10))
        for lo, n in zip(edges, hist):
            if n:
                print(f"     {lo:>6.0f}–{lo+10:<6.0f} {'█' * n} {n}")
        print()

    if not any_tail:
        print("樣本池裡沒有長尾，無法判讀。")


def q4(runs: list[Run], tail_ms: float, include_fake: bool) -> None:
    print(f"\n{'='*72}\nQ4  殘差：匯流排在等，還是 OS 把 CPU 拿走？\n{'='*72}")
    print("殘差 =（相鄰 t_start 的差）− work − sleep")
    print("  work 正常、殘差為正且大 → 被 OS 搶走 CPU，與馬達無關")
    print("  work 大、殘差接近 0     → 時間真的花在匯流排上")
    print("  殘差為負                → 這個週期超出了 16.7 ms 的預算，")
    print("                             迴圈靠壓縮後續的 sleep 把進度追回來。")
    print("                             負得越多 = 超時越嚴重，本身就是訊號。\n")

    pool = [r for r in runs if include_fake or not r.fake]
    print(f"{'run':<26}{'殘差 p50':>10}{'p99':>9}{'max':>9}{'>20ms':>7}{'超時週期':>9}")
    print("-" * 72)
    for r in pool:
        res = residual_ms(r)
        if len(res) == 0:
            continue
        print(f"{r.short:<26}{np.median(res):>10.3f}{np.percentile(res,99):>9.3f}"
              f"{res.max():>9.2f}{int((res>20).sum()):>7}{int((res<-1.0).sum()):>9}")

    # 對每一筆長尾，看同一個週期的殘差：區分「等匯流排」與「被搶走 CPU」
    print("\n每一筆長尾當下的殘差（判斷時間花在哪）：")
    tail_rows = []
    for r in pool:
        res = residual_ms(r)
        for x in tails_of(r, tail_ms):
            i = x["tick"]
            rv = res[i] if 0 <= i < len(res) else None
            tail_rows.append((x, rv))
            txt = f"{rv:+.2f}" if rv is not None else "—"
            print(f"  {x['ms']:>8.2f} ms  {x['stage']:<9}殘差 {txt:>9} ms  "
                  f"{_blame(rv):<10}{x['run']}")
    if not tail_rows:
        print("  （沒有長尾）")
        return

    bus = sum(1 for _, rv in tail_rows if _blame(rv) == "等匯流排")
    sched = sum(1 for _, rv in tail_rows if _blame(rv) == "OS 排程")
    print(f"\n等匯流排 {bus} 筆 / OS 排程 {sched} 筆 / 共 {len(tail_rows)} 筆")
    if bus and not sched:
        print("→ 這些長尾全部來自匯流排等待。與 F-65／F-76 一致：")
        print("  時間花在 rustypot 等逾時，不是 Windows 把行程換掉。")
    elif sched:
        print("→ 有長尾來自排程而非匯流排。這些不該算進 F-76 的上界討論。")

    # Q1 只掃三個階段，所以「work 正常但兩個 t_start 之間憑空消失一段時間」
    # 這種漏拍它看不到——那一段不記在任何階段裡。但它一樣吃掉 frame 預算，
    # 所以必須單獨點名，否則報告會少算一整類錯過的 frame。
    print(f"\n排程型漏拍（殘差 > {tail_ms} ms，Q1 掃不到的那一類）：")
    sched_rows = []
    for r in pool:
        res = residual_ms(r)
        for i in np.flatnonzero(res > tail_ms):
            sched_rows.append((float(res[i]), int(i), r.short))
    if not sched_rows:
        print("  無。所有超出預算的週期都記在某一個階段裡。")
    else:
        sched_rows.sort(reverse=True)
        for ms, i, name in sched_rows[:10]:
            print(f"  {ms:>8.2f} ms   tick {i:<8}{name}")
        print(f"  共 {len(sched_rows)} 次。")
        print("  這類漏拍與馬達、重試、逾時都無關，調 default_timeout 不會改善。")


# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="cadence run 檔的判決工具")
    ap.add_argument("directory", nargs="?", default=None,
                    help="run 檔資料夾，預設 repo 的 snapshots/cadence/")
    ap.add_argument("--dir", default=None, help="同上，具名寫法")
    ap.add_argument("--timeout-ms", type=float, default=None,
                    help="這批 run 的 default_timeout（ms）。"
                         "cadence.py 1.2 以前沒把它寫進 metadata，"
                         "舊資料要在這裡明講。本工具不替你猜。")
    ap.add_argument("--tail-ms", type=float, default=20.0,
                    help="長尾門檻，預設 20 ms（60 Hz 的 frame 預算 16.7 ms）")
    ap.add_argument("--include-fake", action="store_true",
                    help="把 fake run 也納入硬體結論（僅供對照，預設排除）")
    args = ap.parse_args(argv)

    where = args.dir or args.directory
    directory = Path(where) if where else \
        Path(__file__).resolve().parent.parent / "snapshots" / "cadence"
    if not directory.is_dir():
        print(f"找不到資料夾：{directory}", file=sys.stderr)
        return 1

    runs = load_runs(directory)
    if args.timeout_ms is not None:
        for r in runs:
            if r.timeout_ms is None:
                r.timeout_ms = args.timeout_ms
                r.timeout_from_cli = True
    if not runs:
        print(f"{directory} 裡沒有可用的 run。", file=sys.stderr)
        return 1

    print(f"cadence_verdict.py {SCRIPT_VERSION}")
    print(f"資料夾：{directory}")
    print(f"載入 {len(runs)} 個 run"
          f"（其中 fake {sum(r.fake for r in runs)} 個）")

    if any(r.timeout_from_cli for r in runs):
        print(f"[注意] default_timeout = {args.timeout_ms:g} ms 來自命令列，"
              f"不是 metadata。請確認這批 run 當時真的是這個設定。")
    missing = [r.short for r in runs if r.retries is None or r.timeout_ms is None]
    if missing:
        print(f"\n[注意] 以下 run 的 retries 或 default_timeout 不在 metadata 裡，"
              f"相關判決會標成 unknown 而不是猜一個值：")
        for m in missing:
            print(f"  {m}")

    q1(runs, args.tail_ms)
    q2(runs, args.tail_ms)
    q3(runs, args.tail_ms, args.include_fake)
    q4(runs, args.tail_ms, args.include_fake)

    print(f"\n{'='*72}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
