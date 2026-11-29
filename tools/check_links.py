"""檢查 repo 裡的檔案參照有沒有指向不存在的東西。

為什麼需要這支：
    本 repo 的交互參照有兩種，壞掉的方式完全不同。

      1. markdown 連結 [文字](路徑)——約 20 個。壞掉就是 404，在 GitHub 上點下去
         會出錯，看得見。
      2. 反引號裡的檔名 `foo.md`、`tools/bar.py`——上百個，散文式引用。檔案改名後
         它不會 404，不會有任何徵兆，讀者只是找不到。

    第二種才是真正的風險：靜默失效（見 C-44）。2026/11 把檔案搬進子目錄之前，沒有
    任何方法能分辨「這個引用過期了」和「這裡是刻意提到舊名稱」。

    docs/lab-log/ 底下另外歸類：依 C-23，lab log 不回頭改寫，裡面指向舊路徑是預期
    行為，不算錯誤。只有這一區之外的壞連結會讓本程式回傳非零。

用法：
    python tools/check_links.py            # 在 repo 根目錄
    python tools/check_links.py <路徑>
"""

from __future__ import annotations

import os
import re
import subprocess
import sys

ROOT = sys.argv[1] if len(sys.argv) > 1 else "."

files = [
    f
    for f in subprocess.run(
        ["git", "-C", ROOT, "ls-files"], capture_output=True, text=True, check=True
    ).stdout.split("\n")
    if f
]
exists = set(files)
by_name: dict[str, list[str]] = {}
for f in files:
    by_name.setdefault(os.path.basename(f), []).append(f)

LINK = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
SPAN = re.compile(r"`([A-Za-z0-9_./-]+\.(?:md|py|c|h|json|csv|png|pptx|pdf))`")
SKIP = ("http://", "https://", "mailto:", "#")
# 依 .gitignore 不在版控，引用到是正常的
IGNORED_DIRS = ("datasheet/", "literature/", "build/")
# 佔位符不是真的檔名：weekNN.md、test_xxx.c 這類是在描述命名規則
PLACEHOLDER = re.compile(r"NN|xxx|XXX|<[^>]+>")

hard: list[str] = []  # 真的壞掉的連結（會讓本程式失敗）
soft: list[str] = []  # 反引號參照找不到檔案（警告）
hist: list[str] = []  # lab-log 裡的（C-23，預期）

for f in files:
    if not f.endswith((".md", ".h", ".c", ".py")):
        continue
    try:
        text = open(os.path.join(ROOT, f), encoding="utf-8").read()
    except (UnicodeDecodeError, OSError):
        continue

    historical = f.startswith("docs/lab-log/")
    here = os.path.dirname(f)

    # [文字](路徑) 只有在 markdown 裡才是連結。程式碼的註解與 docstring 裡出現
    # 這個形狀通常是在「說明語法」，不是在指向檔案——本檔自己的 docstring 就是
    # 第一個受害者，它解釋語法時寫了範例，於是被自己判定為指向「路徑」這個檔案的
    # 壞連結。一個永遠回報失敗的檢查器比沒有檢查器更糟，因為人會開始無視它。
    for m in (LINK.finditer(text) if f.endswith(".md") else ()):
        target = m.group(1).split("#")[0].strip()
        if not target or target.startswith(SKIP):
            continue
        p = os.path.normpath(os.path.join(here, target)).replace("\\", "/")
        if p not in exists and not os.path.isdir(os.path.join(ROOT, p)):
            (hist if historical else hard).append(f"{f}: 連結 → {target}")

    for m in SPAN.finditer(text):
        name = m.group(1)
        if name.startswith(IGNORED_DIRS):
            continue
        if PLACEHOLDER.search(name):
            continue
        if os.path.basename(name) in by_name:
            continue
        (hist if historical else soft).append(f"{f}: 參照 `{name}`")


def show(title: str, items: list[str]) -> None:
    print(f"\n{title}：{len(items)}")
    for i in items:
        print("   ", i)


show("✖ 壞掉的連結", hard)
show("△ 找不到檔案的反引號參照（警告，不一定是錯）", soft)
show("· lab-log 裡的舊參照（C-23，預期）", hist)

print()
if hard:
    print("不通過：上面的連結點下去會 404")
    sys.exit(1)
print(f"通過：無壞連結（{len(soft)} 則警告待人工判斷）")
