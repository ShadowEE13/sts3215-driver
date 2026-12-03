"""讀 W13 場次的 CSV，直接回答三個是非題。

cadence_plot.py 畫的是「數字長怎樣」，本程式算的是「所以呢」。三題都是 12/03 場次
當初設計時要回答的，不是事後想到的：

  Q1  F-59 的長尾重現了嗎？（11/24 觀察到單筆 teleop 73.49 ms）
  Q2  C-45：--read-retries 0 之後長尾消失了嗎？
  Q3  F-65：長尾的長度是否叢集在 50 ms 的倍數附近？
  Q4  V-33：teleop 是一次 SYNC READ 還是逐顆讀？（證據薄弱，誠實標註）

Q3 是最有鑑別力的一題。若長尾來自 rustypot 重試 + 50 ms 逾時
（SerialMotorsBus.default_timeout），長度應該叢集在 50 的倍數附近；若是 OS 排程或
其他原因，長度會連續分布。這個差別用統計量判得出來，不必靠肉眼看圖。

用法：
    python tools/cadence_verdict.py snapshots/cadence/
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

TIMEOUT_MS = 50.0          # SerialMotorsBus.default_timeout（F-65）
F59_MS = 73.49             # 11/24 觀察到的長尾
RTT_SINGLE_MS = (0.34, 0.63)  # 單顆 READ 往返時間（F-37）


class Run:
    def __init__(self, csv: Path):
        self.path = csv
        self.name = csv.stem
        a = np.genfromtxt(csv, delimiter=",", names=True, dtype=np.int64)
        self.n = len(a)
        keep = a["temp_read"] == 0 if "temp_read" in a.dtype.names else slice(None)
        self.work = a["work_ns"][keep] / 1e6
        self.teleop = a["teleop_ns"][keep] / 1e6
        self.observe = a["observe_ns"][keep] / 1e6
        self.t = (a["t_start_ns"][keep] - a["t_start_ns"][0]) / 1e9
        meta = csv.with_suffix(".json")
        self.meta = json.loads(meta.read_text("utf-8")) if meta.exists() else {}
        self.retries = self.meta.get("read_retries")
        self.condition = self.meta.get("condition", "?")
        self.fake = self.meta.get("fake", "fake" in self.name)
        self.aborted = self.meta.get("aborted")
        self.planned = self.meta.get("seconds")

    def tails(self, field: str = "teleop", factor: float = 5.0) -> np.ndarray:
        v = getattr(self, field)
        return v[v > np.median(v) * factor]


def section(t: str) -> None:
    print(f"\n{'─' * 70}\n{t}\n{'─' * 70}")


def q1(runs: list[Run]) -> None:
    section("Q1　F-59 的長尾重現了嗎")
    print(f"{'run':<34}{'teleop p50':>11}{'max':>10}{'≥5×中位數':>11}")
    any_tail = False
    for r in runs:
        tl = r.tails("teleop")
        any_tail |= len(tl) > 0
        print(f"{r.name[:33]:<34}{np.median(r.teleop):>10.3f}{r.teleop.max():>10.2f}{len(tl):>11}")
    print()
    if not any_tail:
        print("→ 沒有任何 run 出現長尾。Q2、Q3 無從判定——當天沒重現 F-59。")
        print("  下次要延長時間或加大負載（多軸同時快速移動）。")
    else:
        mx = max(r.teleop.max() for r in runs)
        print(f"→ 重現。最大 {mx:.2f} ms（11/24 為 {F59_MS} ms）。")


def q2(runs: list[Run]) -> None:
    section("Q2　C-45：--read-retries 0 之後長尾消失了嗎")
    real = [r for r in runs if not r.fake and r.retries is not None]
    byc: dict[str, dict[int, Run]] = {}
    for r in real:
        byc.setdefault(r.condition, {})[r.retries] = r
    pairs = {c: d for c, d in byc.items() if 0 in d and 2 in d}
    if not pairs:
        print("→ 找不到同一條件下 retries=2 與 retries=0 的配對，無法判定。")
        print(f"  目前有：{[(r.condition, r.retries, r.name) for r in real]}")
        return
    for cond, d in pairs.items():
        a, b = d[2], d[0]
        print(f"\n條件 {cond}")
        for lbl, r in (("retries=2", a), ("retries=0", b)):
            done = ""
            if r.aborted:
                done = f"　⚠ 例外中斷"
            elif r.planned:
                expect = r.planned * (r.meta.get("hz") or 60)
                if r.n < expect * 0.9:
                    done = f"　⚠ 提早結束（{r.n} / 約 {int(expect)} 個週期）"
            print(f"  {lbl:<11}長尾 {len(r.tails('teleop')):>3} 筆　"
                  f"max {r.teleop.max():>7.2f} ms{done}")
        ta, tb = len(a.tails("teleop")), len(b.tails("teleop"))
        print()
        if ta > 0 and tb == 0:
            print("  → 假設成立：關掉重試後長尾消失。長尾 = rustypot 重試 + 逾時。")
            print("     對照提早結束的週期數：若與 retries=2 的長尾筆數相當，更強。")
        elif ta > 0 and tb > 0:
            print("  → 假設不成立：關掉重試長尾照舊。嫌犯回到 Python 迴圈、USB 排程或 OS。")
        elif ta == 0:
            print("  → retries=2 這一組就沒有長尾，這次對照無效。")
        for r in (a, b):
            if r.aborted:
                print(f"\n  {r.name} 的例外全文：\n    {r.aborted}")
                print("  → V-33：看訊息裡提到幾顆馬達。提到全部六顆＝整次 SYNC READ")
                print("     失敗；只提到一顆＝逐顆讀。這比時間分布可靠得多。")


def q3(runs: list[Run]) -> None:
    section(f"Q3　F-65：長尾長度是否叢集在 {TIMEOUT_MS:.0f} ms 的倍數附近")
    allt = np.concatenate([r.tails("teleop") for r in runs if len(r.tails("teleop"))]) \
        if any(len(r.tails("teleop")) for r in runs) else np.array([])
    if len(allt) < 3:
        print(f"→ 長尾樣本只有 {len(allt)} 筆，太少，不做統計判定。")
        if len(allt):
            print(f"  實際值：{', '.join(f'{v:.2f}' for v in np.sort(allt))} ms")
        return

    # 每筆長尾離「最近的 50 ms 倍數」有多遠。若來自逾時，應該系統性地偏小。
    k = np.maximum(1, np.round(allt / TIMEOUT_MS))
    resid = np.abs(allt - k * TIMEOUT_MS)
    # 若長度與逾時無關，殘差應該近似均勻分布在 [0, 25]，期望值 12.5
    expect_random = TIMEOUT_MS / 4
    print(f"長尾 {len(allt)} 筆，中位數 {np.median(allt):.2f} ms，"
          f"範圍 {allt.min():.2f} – {allt.max():.2f} ms")
    print(f"離最近的 {TIMEOUT_MS:.0f} ms 倍數：中位數 {np.median(resid):.2f} ms"
          f"（若無關聯應約 {expect_random:.1f} ms）")
    print(f"倍數 k 的分布：{dict(zip(*np.unique(k.astype(int), return_counts=True)))}")
    print()
    if np.median(resid) < expect_random * 0.5:
        print("→ 支持 F-65：長尾長度明顯貼齊逾時的倍數。")
    elif np.median(resid) > expect_random * 0.9:
        print("→ 不支持 F-65：長尾長度與逾時無明顯關聯，像是連續分布。")
    else:
        print("→ 不明確。樣本可能太少，或混有兩種成因。")
    print("  註：11/24 的 73.49 ms 離 50 與 100 都有約 23 ms，單筆本來就對不齊——")
    print("      這正是當初說「還不是證明」的原因。要看的是多筆的統計傾向。")


def q4(runs: list[Run]) -> None:
    section("Q4　V-33：teleop 是一次 SYNC READ 還是逐顆讀（證據薄弱）")
    real = [r for r in runs if not r.fake]
    if not real:
        print("→ 沒有真機 run。")
        return
    p50 = float(np.median(np.concatenate([r.teleop for r in real])))
    lo, hi = RTT_SINGLE_MS
    print(f"teleop p50 = {p50:.3f} ms")
    print(f"  若為一次 SYNC READ，預期約 {lo:.2f} – {hi:.2f} ms（F-37 單顆 RTT）")
    print(f"  若為逐顆讀 6 次，預期約 {6*lo:.2f} – {6*hi:.2f} ms")
    print()
    if p50 < hi * 1.5:
        print("→ 比較接近「一次 SYNC READ」。")
    elif p50 > 6 * lo * 0.8:
        print("→ 比較接近「逐顆讀 6 次」。")
    else:
        print("→ 落在兩者之間，時間證據判不出來。")
    print("  **這一題時間證據本來就弱。** 決定性的判準是失敗的粒度：一顆沒回應時，")
    print("  整次讀取失敗（SYNC）還是只有那一顆沒值（逐顆）。retries=0 那一組若有")
    print("  例外，看例外訊息裡提到幾顆馬達——那比時間分布可靠得多。")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="從 W13 的 CSV 直接得出判定")
    ap.add_argument("inputs", nargs="+", help="CSV 檔或含 CSV 的資料夾")
    ap.add_argument("--spike-factor", type=float, default=5.0)
    args = ap.parse_args(argv)

    csvs: list[Path] = []
    for p in map(Path, args.inputs):
        csvs.extend(sorted(p.glob("*.csv")) if p.is_dir() else [p])
    if not csvs:
        print("找不到 CSV")
        return 1
    runs = [Run(c) for c in csvs]
    print(f"讀入 {len(runs)} 個 run：")
    for r in runs:
        tag = "fake" if r.fake else f"條件 {r.condition}, retries={r.retries}"
        print(f"   {r.name[:46]:<48}{r.n:>7} 週期　{tag}")
    q1(runs)
    q2(runs)
    q3(runs)
    q4(runs)
    print("\n判定寫進 docs/lab-log/week13.md。數字請連同 run 名稱一起抄，不要只抄結論。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
