# 程式慣例與設計決策

**範圍**：本檔規定 `sts3215-driver` 各目錄的程式撰寫規範、已定案的設計決策，以及建置與測試方式。
決策的完整理由見 `architecture.md`；協定細節見 `protocol-notes.md`。

---

## 1. 適用範圍

| 目錄 | 語言 | 適用章節 |
|---|---|---|
| `src/`、`sim/`、`tests/` | C11 | §3 硬性規範、§4 HAL、§5 模擬器獨立性 |
| `pyctrl/` | Python | §6 控制層 |
| `tools/` | Python | §7 量測與輔助工具 |

C 的硬性規範**不適用**於 Python，反之亦然。兩邊的規則不同是刻意的，理由寫在各自章節。

---

## 2. 建置與測試（Windows）

- 編譯：**MSYS2 UCRT64** 終端機，`gcc` + `make`
- git：Git for Windows（已加進 UCRT64 的 PATH）
- 換行一律 LF（`.gitattributes` 規定 `eol=lf`）。不要大量轉換換行，避免整檔 diff
- 從零設定的步驟與每個「不要」的理由見 `dev-setup.md`

```
make test        # 編譯並執行 tests/test_*.c 與 sim/demo.c
make demo        # 只連模擬器，不連驅動
make layers      # 分層檢查：src/ 不可引用 sim/、平台 API、malloc
make strict      # 加嚴檢查：額外警告 + 以 C++ 編譯器逐一 include 每個 header
make SAN=1 test  # ASan + UBSan
```

`tests/check.h` 是現成的測試框架（`CHECK`、`CHECK_EQ`、`CHECK_BYTES`、`CHECK_SUMMARY`）。
新增 `tests/test_xxx.c` 會被 `make test` 自動抓到，不需改 Makefile。

Python 在 MSYS2 bash 裡不在 PATH 上，要跑 `tools/` 或 `pyctrl/` 的腳本改用
Miniforge Prompt（`conda activate lerobot`）。

**在 Miniforge Prompt 裡一律用 `python`，不要用 `py`**（F-71）。`py` 是 Windows 的
版本啟動器，它查的是註冊的 Python 安裝，不看 `PATH`、也不管 conda 啟動了哪個環境——
在 `(base)` 下執行 `py` 會拿到系統的 3.12.10 而不是 lerobot 環境的 3.12.16（F-50）。
兩者版本號只差一位，測試照樣通過，但那不是第 5 步會 import lerobot 的那個直譯器。

---

## 3. C 的硬性規範（`src/`、`sim/`、`tests/`）

- 純 C11；`-Wall -Wextra -Werror -Wconversion` 零警告，gcc 與 clang 都要編過
  （兩者 `-Wconversion` 的檢查範圍不同，F-21）
- **不使用 `malloc`**；buffer 一律靜態配置或由呼叫者提供
- `src/` 不依賴作業系統。唯一例外是 PC 端 HAL 實作（Windows 版為 `src/hal_win32.c`，
  已依 C-26 移至下學期）
- **Protocol 層零全域變數**；所有狀態放在呼叫者提供的 struct
  （leader / follower 兩條 bus 要能同時存在）
- 所有 header 加 `extern "C"` 包裝
- 時間比較一律 `(uint32_t)(now - start) >= timeout`（處理溢位）
- 負數一律 sign-magnitude，**方向位依暫存器而定**：位置／速度 BIT15、負載 BIT10、
  Homing Offset BIT11。不是二補數，也不是一律最高位
- 不引入第三方函式庫或測試框架
- 縮排 4 格

---

## 4. HAL 介面：已定案的設計決策

`include/sts_hal.h` 依下列決策實作，每條理由寫進 header 註解：

1. **`read` 非阻塞**：有多少回多少，沒有就回 0。逾時判斷統一放在 Protocol 層，以 `millis()` 計算
2. **`write` 回傳時代表 bytes 已全部送出、bus 可開始接收**。半雙工方向切換是 HAL 實作的責任，
   上層不知情
3. **時間**：`uint32_t millis(void *ctx)`，單位毫秒
4. **`ctx`**：每個函式的第一個參數都是 `void *ctx`，Protocol 層只轉交、不解讀
5. **函式表與實例分開**：
   ```c
   typedef struct { /* 4 個函式指標 */ } hal_ops_t;               // 函式表，可宣告為 static const
   typedef struct { const hal_ops_t *ops; void *ctx; } sts_hal_t; // 一條 bus 的實例
   ```
   理由：函式表是 `const`，在 STM32 上可放進 flash；leader 與 follower 共用同一張函式表，
   各自帶不同的 `ctx`。這也是 Linux kernel `struct file_operations` 的模式
6. **回傳型別**：`write` / `read` 回傳 `int`（實際送出／讀到的 byte 數，`< 0` 代表錯誤），
   長度參數用 `size_t`。Length 欄位只有 1 byte，整包最長 4 + 255 = 259 bytes
   （SDK 合理性檢查更限制 Length ≤ 250），遠小於 `INT_MAX`，轉型安全

分層的完整界定、三條邊界規則與移植時各層的命運見 `architecture.md`。

---

## 5. 模擬器與驅動的獨立性（最重要的規則）

模擬器（`sim/`）與驅動（`src/`）出自同一個對協定的理解，同一份誤解可能同時出現在兩邊、
互相吻合而不被發現。因此：

- **`sim/` 與 `src/` 不共用任何程式碼**，彼此不 include 對方的 header。
  兩邊唯一的共同點是 `include/sts_hal.h`
- 模擬器的 parser 刻意寫得簡單直白，不要「重用」驅動的 parser
- **驗收用的封包一律逐 byte 照抄 `protocol-notes.md` 第 4 節**，寫成常數陣列。
  **不可**用受測程式碼產生預期值

> **這條同樣適用於 `pyctrl/`。** 驗證接收端時，預期值要來自 `interface-spec.md` §2.3
> 的範例封包與 CRC 檢查值，不能只拿 `sender_demo.py` 的輸出來比對——發送端與接收端
> 若出自同一個來源，同一份誤解會在兩邊同時出現、互相吻合而不被發現。
> `sender_demo.py` 可以由 AI 代寫（它是測試腳手架，不是交付物），前提是驗證的預期值
> 來自規格。
- 驗收順序：A（手冊 → 模擬器）→ B（驅動組包 vs 手冊）→ C（手冊回應 → 驅動解析）→
  D（驅動 ↔ 模擬器）。D 只證明兩邊彼此同意，不能取代 A/B/C
- RESET 範例：手冊印 `F6`，正確為 `F2`（已驗證，驗算腳本見 `../tools/verify.py`），
  測試以 `F2` 為準

---

## 6. Python 控制層（`pyctrl/`）

- **Python 3.12.16**（F-50）。第 5 步會 import lerobot，控制層必須跑在同一個環境
- **時間戳走 ctypes**：依 `interface-spec.md` §2.4 直接呼叫 `GetSystemTimePreciseAsFileTime()`。
  3.13 以前的 Windows 上 `time.time_ns()` 解析度只有約 15.6 ms，比要量的數毫秒迴路還粗
- **不用 numpy**。理由是學習目的：控制迴圈要能逐行說出在做什麼，`struct` 與 list 就夠
- 不用 asyncio、多執行緒、類別繼承、任何框架；單一同步迴圈
- 縮排 4 格

**不上自動格式化工具（black / ruff），2026/12/02 決定。** 理由不是工具不好，是現在
用不划算：`pyctrl/` 預計 150–250 行、單一作者、而且本人正在藉由手寫它來學 Python
（C-13）。自動格式化會把排版這件事從他手上拿走，而排版本身就是在學的東西之一。
重新評估的時機：`pyctrl/` 超過約 500 行，或有第二個人開始改它。

## 7. 量測與輔助工具（`tools/`）

- **可以用 numpy**，而且量測迴圈內應該用。理由與 §6 相反：工具的目的是**不干擾被量測的對象**，
  迴圈內不可配置記憶體，預配置 numpy 陣列是必要手段
- 量測迴圈內不寫檔、不配置記憶體、不做單位換算。有緩衝的檔案物件會週期性自動 flush，
  製造出等間隔尖峰，剛好偽裝成 OS 排程特徵
- 間隔一律用 monotonic 的 `perf_counter_ns()`；牆鐘只在開頭取一次當錨點
- 唯讀工具（如 `snapshot.py`）要有兩道防線：組包時限制指令碼、送出前再檢查一次

---

## 8. 檔案歸屬與命名

- **`datasheet/` 唯讀**。原廠規格書、協定手冊、記憶體表不編輯、不整理、不改名，
  保持拿到時的原樣。自己消化後寫的東西一律進 `docs/`

  理由：本專題至今抓到四處原廠文件錯誤（F-02 印刷、F-16 自相矛盾、F-36 與 F-43
  實測不符），另有兩處是**自己誤讀手冊**（F-15、F-17），而後者正是驗收 A 存在的
  理由——文件錯了可以讀仔細一點抓到，自己讀錯只有靠獨立對照才抓得到。
  分類見 `report-outline.md`。
  每一次都要能分辨「原廠是這樣寫的」和「我抄錯了」，兩邊混在一起就查不出來

- **`ppt/` 的簡報 commit 前先剝字型**：

  ```
  python tools/strip_pptx_fonts.py ppt/week13/XXX.pptx --in-place
  ```

  Canva 匯出 pptx 時會把整套中文字型嵌進檔案，一份八頁的簡報因此從 3 MB 變成 25 MB。
  pptx 是二進位檔，git 不做差分壓縮，每 commit 一次就是完整一份**永久**留在歷史裡——
  之後刪檔也拿不回來。實測三份簡報剝掉後省 72–91%，媒體檔一個 byte 都沒動。

  剝掉後在沒裝那套字型的電腦上會改用系統字型渲染。可以接受，因為 Canva 上的設計才是
  母版（報告時用 Canva 投），repo 裡這份是存檔用的。

  工具預設不覆寫原檔，而且剝完會重新開檔驗證所有關聯都指得到，驗不過就不產出。

- **`ppt/` 一律 `weekNN` 小寫補零，檔名用 ASCII**：
  `ppt/week05/week05-report.pptx`、`week05-speaker-notes.md`。

  補零是因為 `Week12` 會排在 `Week5` 前面；用 ASCII 是因為中文檔名在 URL 裡會被
  百分號編碼，`git ls-files` 也會把整個路徑加引號輸出（`"ppt/...`），在腳本裡
  處理起來多一層麻煩。這個 repo 會公開，檔名越單純越好。

- **新增 F / C / V 編號時，配號的同時就寫進索引**：F 與 C 進 `findings.md`，
  V 進 `verification-list.md`。2026/12/02 的稽核發現十三個號沒做到這件事（見
  `lab-log/week13.md` §4），而規則一直都在——失效是靜默的。跑
  `python tools/check_numbering.py` 可以當場抓出來

- **移動或改名檔案後跑 `python tools/check_links.py`**。本 repo 的交互參照有兩種：
  真正的 markdown 連結（約 20 個），以及反引號裡的檔名（上百個，散文式引用）。
  前者壞掉是 404，後者壞掉不會有任何徵兆，讀者只是找不到。檢查器兩種都查，
  並把 `docs/lab-log/` 底下的另外歸類——依 C-23 lab log 不回頭改寫，裡面指向舊路徑
  是預期行為

- **新增檔案或資料夾時避開 `capstone`、`project`、`nycu` 這類字樣**。這個 repo 會跟著
  進履歷與面試，`sts3215-driver` 讀起來是一個驅動程式，`nycu-capstone-2026` 讀起來
  是一份作業。內容一樣，預期不同

---

## 9. commit 訊息

**格式**：第一行寫做了什麼，空一行，之後寫為什麼。
前綴沿用 `docs:` / `tools:` / `data:` / `chore:` / `fix:` / `pyctrl:`，含 `docs(spec):` 這種 scope。

這不是標準的 Conventional Commits——標準類型裡沒有 `data:` 與 `tools:`。那套規範是為
有版本號、要自動產 changelog 的軟體產品設計的；這個 repo 的主要讀者是三個月後寫報告
的我自己，「11/24 的真機快照」塞進 `feat` 或 `chore` 都不對，它就是 `data:`。

**標題上限 50 格**（中文一字算兩格）。前綴會先吃掉十幾格，超過就把細節搬進 body。

### 正文寫什麼：只寫 commit 才裝得下的東西

「為什麼」那段最值錢，但**值錢的是判斷，不是敘事**。

判準：

> **這段話在 lab log 裡也有嗎？有的話 commit 不該重複它，指過去就好。**

- **改動層級的判斷** → commit。為什麼是這個做法、否決了什麼、當時知道什麼不知道什麼
- **一週的敘事** → `lab-log/`。發生了什麼、數據、脈絡

重複的代價不只是多打字：`git log` 一屏只放得下兩三個 commit 時，它就不再是可以掃的
歷史，而三個月後翻素材庫靠的正是「掃得動」。

### 什麼時候長是對的

**有些理由沒有別的家。** 例如 `make layers` 的 C-44 修正（commit `fa3ddbe` 之後那次），
正文 14 行講「第一版對策被自己否決，因為它犯了同一個病」——那段推理在 lab log 裡只有
壓縮版，commit 才是完整的。這種就該有 14 行。

所以規則是**內容導向，不是長度導向**。砍掉的應該是 lab log 已經寫過的東西，不是判斷。

### 2026/11/30 的檢討

當時最近 15 個 commit 裡有 **7 個標題超過 50 格**（最長 67 格），而這條規則是自己寫的。
規則存在、寫得清楚、沒有任何東西報錯——與 C-44 同一類。正文中位數 13 行其實不算長，
真正的問題是與 lab log 重複，典型案例約有六成內容是重述。

曾考慮加 `commit-msg` hook 擋過長標題，暫不採用：它需要 `core.hooksPath` 的一次性設定，
而那個設定換電腦時同樣會靜默失效。若標題超標再次成為常態，再回來做這件事。
