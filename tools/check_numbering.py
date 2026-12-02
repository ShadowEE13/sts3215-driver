"""檢查 F / V / C 編號有沒有被引用卻沒有定義，或序列中途缺號。

為什麼需要這支：
    2026/12/02 的人工稽核發現 13 個編號處於壞掉的狀態——六個 F 與兩個 C 被當成既成
    事實引用卻從未定義，五個 C 完全沒有引用。它們全部配於四個對話封存的那段時間：
    統籌記錄了各對話補進 repo 的檔案，但沒有記錄它們配出去的號。

    規則本身一直存在（「配號的同時就要寫進檔案」），它失效了十三次，而**沒有任何
    東西會報錯**。這是 C-44 那一類：靠紀律的防護會靜默失效。

    V 當時只壞了一個（V-32 漏列在表上），不是因為 V 比較小心，而是因為 V 有
    verification-list.md 這張表——少一列看得出來。F 和 C 沒有，所以少十三個也看不
    出來。docs/findings.md 補上了那張表，本程式則讓它真的會報錯。

定義來源：
    F / C → docs/findings.md 的表格列
    V     → docs/verification-list.md 的表格列

用法：
    python tools/check_numbering.py
    python tools/check_numbering.py <repo 路徑>
"""

from __future__ import annotations

import collections
import os
import re
import subprocess
import sys

ROOT = sys.argv[1] if len(sys.argv) > 1 else "."
INDEX = {"F": "docs/findings.md", "C": "docs/findings.md", "V": "docs/verification-list.md"}
SCAN_EXT = (".md", ".py", ".c", ".h", ".txt")

files = [
    f
    for f in subprocess.run(
        ["git", "-C", ROOT, "ls-files"], capture_output=True, text=True, check=True
    ).stdout.split("\n")
    if f.endswith(SCAN_EXT)
]


def read(path: str) -> str:
    try:
        return open(os.path.join(ROOT, path), encoding="utf-8").read()
    except (OSError, UnicodeDecodeError):
        return ""


# ── 定義：表格列開頭的編號；標成（空號）的另外記 ──
defined: dict[str, set[int]] = {k: set() for k in "FVC"}
void: dict[str, set[int]] = {k: set() for k in "FVC"}
for kind, path in INDEX.items():
    body = read(path)
    if not body:
        print(f"✖ 找不到定義來源 {path}")
        sys.exit(1)
    # findings.md 的「孤兒號的處理」一節是說明，不是定義表
    body = body.split("## 孤兒號的處理")[0]
    for m in re.finditer(
        r"^\|\s*\*{0,2}" + kind + r"-(\d{2})\*{0,2}\s*\|([^|]*)\|", body, re.M
    ):
        n, desc = int(m.group(1)), m.group(2)
        defined[kind].add(n)
        if "空號" in desc:
            void[kind].add(n)

# ── 引用 ──
ref: dict[str, dict[int, list[str]]] = {
    k: collections.defaultdict(list) for k in "FVC"
}
for f in files:
    if f in set(INDEX.values()):
        continue  # 索引本身不算引用
    for kind, n in re.findall(r"\b([FVC])-(\d{2})\b", read(f)):
        ref[kind][int(n)].append(f)

hard: list[str] = []
warn: list[str] = []

for kind in "FVC":
    dfn, used = defined[kind], set(ref[kind])
    if not dfn:
        hard.append(f"{kind}：索引裡一列都沒讀到，格式可能變了")
        continue
    for n in sorted(used - dfn):
        where = ", ".join(sorted(set(ref[kind][n]))[:3])
        hard.append(f"{kind}-{n:02d} 被引用但索引裡沒有　（{where}）")
    for n in range(1, max(dfn) + 1):
        if n not in dfn:
            hard.append(f"{kind}-{n:02d} 在序列中間缺號，索引裡沒有這一列")
    for n in sorted(void[kind] & used):
        where = ", ".join(sorted(set(ref[kind][n]))[:3])
        warn.append(f"{kind}-{n:02d} 是空號卻被引用　（{where}）")
    for n in sorted(dfn - used - void[kind]):
        warn.append(f"{kind}-{n:02d} 已定義但沒有任何地方引用")

print(f"\n索引：F {len(defined['F'])}　V {len(defined['V'])}　C {len(defined['C'])}")
print(f"\n✖ 必須處理：{len(hard)}")
for h in hard:
    print("   ", h)
print(f"\n△ 參考用：{len(warn)}")
for w in warn:
    print("   ", w)

print()
if hard:
    print("不通過")
    sys.exit(1)
print("通過")
