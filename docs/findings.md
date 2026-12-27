# 發現（F）與計畫變更（C）總表

**更新**：2026/12/28
**維護**：本人

F 與 C 的編號原本散在八篇 lab log 裡，沒有任何一處可以一眼看完。2026/12/02 的稽核
因此發現 **13 個號處於壞掉的狀態**：六個 F 與兩個 C 被當成既成事實引用卻從未定義，
五個 C 完全沒有引用。它們全部落在 11/17（C-33）到 W12 之間——正是四個對話封存的那段
時間。當時統籌記錄了各對話補進 repo 的**檔案**，但沒有記錄它們配出去的**號**。

`verification-list.md` 早就為 V 解決了同樣的問題（「查詢要跨檔翻找，已經造成過一次
引用錯誤」）。本表是 F 與 C 的對應物。

- 各條的完整定義與當初的理由留在原 lab log，本表只記一句話與出處
- lab log 依 C-23 不回頭改寫，本表不是副本而是索引
- **新增 F / C 編號時，配號的同時就要寫進本表**
- `tools/check_numbering.py` 會檢查「被引用但本表沒有」與「序列缺號」
- **lab log 裡標為「待補」的項目若後來決定不做，改在本表的該列註明**，不回頭改 lab log
  （C-23）。否則三個月後分不出「忘了做」與「決定不做」

---

## F — 發現

| 編號 | 一句話 | 出處 |
|---|---|---|
| F-01 | 負數採 sign-magnitude，非二補數 | week05 |
| F-02 | 手冊 RESET 範例的 checksum 印錯 | week05 |
| F-03 | LeRobot 的鮑率對照表與原廠不符 | week05 |
| F-04 | 運行時間暫存器 0x2C 的用途已釐清 | week05 |
| F-05 | Phase 暫存器 0x12 的 BIT4 影響位置回授範圍 | week05 |
| F-06 | LeRobot 的遙操作迴圈不檢查馬達回報的錯誤狀態（**已被 F-31 更正**） | week05 |
| F-07 | 扭力常數 Kt 經驗算自洽，可用電流推估扭力 | week05 |
| F-08 | 過載保護為三暫存器構成的鏈 | week05 |
| F-09 | 兩版本工作電壓範圍不同，電源不可互換 | week05 |
| F-10 | 舵機回應延遲不隨鮑率縮短 | week05 |
| F-11 | MCU 轉發封包反而比純 USB 轉序列慢 | week05 |
| F-12 | USB 轉序列晶片的 latency timer 會主導小封包的延遲（**已被 F-37 否證**） | week05 |
| F-13 | 套用 Bestmann 模型估算本系統 | week05 |
| F-14 | 兩篇文獻皆未涵蓋 MCU 獨立控制的架構 | week05 |
| F-15 | Lock（0x37）控制的是「是否存進 flash」，不是「能否寫入」 | week09a |
| F-16 | 原廠記憶體表自相矛盾 | week09a |
| F-17 | Goal_Velocity = 0 的行為由 Phase（0x12）BIT3 決定 | week09a |
| F-18 | LeRobot 使用的 SDK 與原廠 SDK 是兩套不相容的 API（降級為 10/03 版本的觀察） | week09a |
| F-19 | SDK 的 `ping()` 實際送出兩包（同上，降級） | week09a |
| F-20 | SDK 的 parser 會把 echo 當成合法回應（同上，降級；F-37 證實本硬體無 echo） | week09a |
| F-21 | gcc 與 clang 的 `-Wconversion` 檢查範圍不同 | week09a |
| F-22 | 兩端時間戳的時鐘定義不一致，會使延遲量測失效（**已被 F-26 更正**） | week09a |
| F-23 | LeRobot 在 Windows 上的兩個相容性問題 | week06 |
| F-24 | 新版 LeRobot 把正規化從模型拆出，存成獨立的 processor 檔 | week06 |
| F-25 | Diffusion policy 一次推論、分 8 步執行（action chunking）。`week06.md` 標的兩項待補（`avg_max_reward`、`n_obs_steps`）**降級為下學期**：只有用到 policy 時才有意義 | week06 |
| F-26 | `time.time_ns()` 和 `time.time()` 讀的是同一個時鐘，15.6 ms 是 Python 版本造成的（更正 F-22） | week09b |
| F-27 | `magic` 的註解和位元組序互相矛盾 | week09b |
| F-28 | 發送端重啟時，`seq` 規則會讓手臂一直鎖住 | week09b |
| F-29 | watchdog 恢復或 `RESUME` 之後，手臂會直接移向最新目標（未決） | week09b |
| F-30 | 本機 LeRobot 已不使用 `scservo_sdk`，改用 `rustypot` | week11 |
| F-31 | 新版 LeRobot 會讀 error byte，但警報不拋例外（更正 F-06） | week11 |
| F-32 | SO-101 leader 使用三種減速比的馬達 | week11 |
| F-33 | Windows 上 UDP 封包大於 `recvfrom` 緩衝區 → `WinError 10040`，超出部分丟棄 | week11 |
| F-34 | Windows 上阻塞中的 `recvfrom` 按 Ctrl+C 無反應 | week11 |
| F-35 | `sleep(0.01)` 的實際週期是 10.833 ms | week11 |
| F-36 | 全新套件馬達的 `0x07` 出廠即為 0，不是規格書的 250（500 µs） | week11 |
| F-37 | 轉接板晶片為 WCH CH343P，不是 FTDI（否證 F-12） | week11 |
| F-38 | Phase（`0x12`）依減速比不同；型號碼無法區分減速比 | week11 |
| F-39 | 電壓門檻依型號不同 | week11 |
| F-40 | Follower 出廠 homing offset 為 85，leader 為 0 | week11 |
| F-41 | 位址 `0x50–0x56` 的名稱（V-15） | week11 |
| F-42 | FD 改 ID 只動了 ID；C-31 的時機判斷得到驗證 | week11 |
| F-43 | 上電時 Lock（`0x37`）為 1，與原廠表不符 | week11 |
| F-44 | 出廠暫存器依型號分兩大族（V-24 大致有答案） | week11 |
| F-45 | FD 把 `0x07` 標為「Reserved」 | week11 |
| **F-46** | `int()` 向零截斷，發送端換算角度要用 `round()` | **孤兒號，見下方** |
| **F-47** | CRC 的涵蓋範圍由 `payload_len` 決定，所以長度檢查必須排在 CRC 之前 | **孤兒號，見下方** |
| F-48 | `TimeoutError` 是 `OSError` 的子類別，`except` 順序寫反會把逾時當成封包錯誤 | learning/python-02 §四 |
| **F-49** | 上電後 `0x2A` 為 0 而非當前位置 | **孤兒號，見下方** |
| **F-50** | lerobot 環境是 Python 3.12.16 | **孤兒號，見下方** |
| **F-51** | C001 可由 Phase=12、`0x0E`=80、`0x18`=16 辨識；分不出的是 C044 與 C046（修正 F-38） | **孤兒號，見下方** |
| F-52 | （空號） | week12 §1.4 |
| F-53 | LeRobot 的 calibrate 會把 Phase 從 92 改成 76 | week12 |
| F-54 | leader 的 gripper 被設成扭矩 500。⚠ **歸屬待查**：`so_follower.py` 的 `configure()` 持有 500，而 leader gripper 實測 1000，可能記反了；查清前引用需帶此但書 | week12 |
| F-55 | 11/24 的 leader 快照是過渡狀態，不是穩態 | week12 |
| F-56 | calibrate 之後 `Goal_Position` 仍為 0 | week12 |
| F-57 | 匯流排只佔週期預算的 15% | week12 |
| F-58 | 剩下的 85% 在等，不是在忙 | week12 |
| F-59 | teleop 最差 73.49 ms，是唯一的異常 | week12 |
| F-60 | `0x43–0x44` 在扭矩關閉時是位置的複本 | week12 |
| F-61 | LeRobot 從頭到尾沒有寫過 `Goal_Velocity` | week12 |
| F-62 | LeRobot 斷線後 Lock 留在 0，直到下次斷電 | week12 |
| F-63 | 熱沒有問題 | week12 |
| F-64 | LeRobot 0.6.2 模組改名，類別名以別名保留 | week12 |
| F-65 | `num_read_retries` 預設 2 + 50 ms 逾時，F-59 長尾的頭號嫌犯 | week12 |
| F-66 | rustypot 的 `sync_read` 對 Feetech SCS 是逐顆讀，不保證同時快照。**適用範圍僅 SCS；STS3215 不適用**，見 V-33（week13 §11.2） | week12 |
| F-67 | LeRobot 的連線路徑不寫 `Goal_Position`，而且結束時扭矩是開的 | week13 |
| F-68 | 兩端馬達 key 完全一致，`.pos` 後綴是刻意的 | week13 |
| F-69 | 本機對 CPU-bound 迴圈幾乎不製造抖動 | week13 |
| F-70 | 用無號型別表示「不會是負的」量，會把可偵測的錯誤變成靜默的錯誤 | week13 |
| F-71 | Windows 的 `py` 啟動器不理會 conda 環境 | week13 |
| F-72 | 夾爪 MIN = 2047 是校正程序的必然結果，不是漏錄（V-32）。12/03 再得 2030、2034 兩筆，同樣落在中點附近 | week13 |
| F-73 | 長尾長度受 `default_timeout` 約束並隨其縮放，不是更底層的固定延遲 | week13 |
| F-74 | 純讀取、無寫入、單一匯流排仍出現長尾 → 寫入流量不是必要條件 | week13 |
| F-75 | （對照組）p50 不隨 `default_timeout` 變動，該設定只影響失敗路徑 | week13 |
| F-76 | 成功讀取的最壞延遲上界 = `read_retries` × `default_timeout`（66.9 萬次零例外） | week13 |
| F-77 | `read_retries = N` 代表 N+1 次嘗試；長尾必以成功收尾，故逾時次數 ≤ N | week13 |
| F-78 | OS 排程不是長尾成因：十個真機 run、97,754 週期，殘差 max 0.91 ms、排程型漏拍 0 次。week13 原寫「11.9 萬週期」，含兩個 fake run（week16 §5 更正） | week13 |
| F-79 | Windows 的 sleep 必定晚於喚醒點（F-35），超時只能在 sleep **之前**以 `remaining <= 0` 判定；以「醒來晚於喚醒點」判定會每週期 resync，退化成相對計時（約 92 Hz） | week14 |
| F-80 | 「抽乾只留最新一包」套用到全部封包會丟掉同週期的 `ESTOP`；狀態效果須逐包處理，只有運動目標取最新 | week14 |
| F-81 | 每秒一行的 print 整筆計入殘差；100 Hz 下每 100 週期一次恰好等於最差 1%，會獨占 p99 | week14 |
| F-82 | `JOINT` 與 `GRIPPER` 若共用一格「最新目標」，同週期的 `GRIPPER` 會蓋掉 `JOINT`；兩者須各自取最新（interface-spec v1.7 §6.1） | week16 |
| F-83 | 同週期 `[JOINT, ESTOP]`：先被收下的 `JOINT` 會在週期結束時蓋掉 `ESTOP` 設的保持位置（F-80 的反方向）；`ESTOP` 須作廢同週期已收下的目標（interface-spec v1.8 §6.4） | week16 |
| F-84 | Python 3.12 下 Ctrl+C 落在 `except` 與 `break` 之間時外層接不到、`with` 不收尾（100 Hz 約 0.8%）；改用 signal 旗標。第 5 步的收尾依賴它 | week16 |
| F-85 | 回應包只帶狀態碼，看不到 watchdog 與手臂位置；`inject.py` 12/08 版情境 1、2、4 的 watchdog 項因此從未被判定。watchdog 以 seq 探針間接判定，位置只能看摘要 | week16 |
| F-86 | 假手臂的 `JOINT_LIMITS` 取自 11/24 快照，follower 已於 12/03 重新校正；舊的每軸半行程都比新的小（偏保守、無立即危險），真手臂後端改由 `bus.calibration` 計算 | week16 |
| F-87 | LeRobot DEGREES 模式：角度 = (raw − mid) × 360 / **4095**，mid 為行程中點；送出時不夾限，軟體限位只有安全層。夾爪為 RANGE_0_100。V-39 因此成立 | week16 |
| F-88 | 關節 0° 對應的物理姿勢隨每次校正改變（homing offset 與行程中點都重寫）；影響問題 15 的座標系定義 | week16 |
| F-89 | `SOFollowerConfig.disable_torque_on_disconnect` 預設 True：控制層結束時關扭矩、手臂垮下，與 §6.3「保持不斷電」相反；第 5 步設 False | week16 |
| F-90 | 讀取期間迴圈阻塞，急停最壞延遲 = 一次讀取的最壞耗時：成功 retries × timeout（預設 100 ms）、失敗 (retries + 1) × timeout（150 ms） | week16 |
| F-91 | wrist_roll 行程 0–4095，上電時的 Goal = 0 是合法值，V-29 的「被校正下限擋住」對它不成立；開扭矩前必須先把 Goal 寫成目前位置 | week16 |
| F-92 | `seq` 基準只有一個：兩個發送端各自從 1 數時，序號較小的一方會一直被判 `STALE`，而另一方持續重置 watchdog，基準永遠不清——從第二個來源送的 `ESTOP` 等於無效 | week16 |
| F-93 | `bus.connect()` 之後不能再呼叫 `follower.connect()`（`DeviceAlreadyConnectedError`），所以「開扭矩前寫 Goal」要自己展開 `connect()` 的步驟；receiver 因此依賴 LeRobot 0.6.2 的 `connect()` 內部順序 | week16 |

---

## C — 計畫變更

| 編號 | 一句話 | 出處 |
|---|---|---|
| C-01 | 實作語言由「C/C++」收斂為純 C11 | week05 |
| C-02 | 架構分層由第 8 週提前至第 5 週定案 | week05 |
| C-03 | STM32 週邊預習提前 | week05 |
| C-04 | 新增虛擬馬達模擬器作為測試工具 | week05 |
| C-05 | 新增 A / B / C 三組對照實驗 | week05 |
| C-06 | 構想：以 STM32 扮演假馬達，進行硬體在環測試 | week05 |
| C-07 | 優先級調整：團隊保底線與個人交付物分開 | week09a |
| C-08 | STM32 移至下學期 | week09a |
| C-09 | 真機相關工作集中至 W10 | week09a |
| C-10 | 上層介面傳輸方式定為 localhost UDP | week09a |
| C-11 | 原廠文件與論文移出公開 repo | week09a |
| C-12 | 開發環境定為 MSYS2 UCRT64；PC 端 HAL 改用 Win32 API | week09a |
| C-13 | 程式碼由 AI 撰寫，本人負責理解、設計決策與審查 | week09a |
| C-14 | HAL 函式表與實例分開 | week09a |
| C-15 | HAL 不加 µs 計時 | week09a |
| C-16 | 時間戳統一為 Unix epoch 牆鐘微秒 | week09a |
| C-17 | 明確區分本學期可量測與不可量測的延遲區段 | week09a |
| C-18 | 週次編號慣例（**已被 C-29 取代**） | week09a |
| C-19 | Windows 上的 Python 必須 ≥ 3.13，否則以 ctypes 呼叫 `GetSystemTimePreciseAsFileTime()` | week09b |
| C-20 | `magic` 數值不變，只改註解 | week09b |
| C-21 | watchdog 逾時後清除 `seq` 基準；STALE 封包不重置 watchdog | week09b |
| C-22 | 規格附上驗證用資料，兩端在整合前先各自對照 | week09b |
| C-23 | 已交付的文件用新版號修正；lab-log 不回頭改寫 | week09b |
| C-24 | 手臂第三次延後；改為專題生專用手臂 | week10 |
| C-25 | 大方向調整：本學期以 Python 建立可對接的系統為主線 | week10 |
| C-26 | C 驅動收在驗收 A/B 與模擬器，其餘移至下學期 | week10 |
| C-27 | 延遲量測改以 Python 實作 | week10 |
| C-28 | 題目範圍待與教授確認（**已由 C-46 暫訂**） | week10 |
| C-29 | 實驗記錄檔名改為學期週次，取代 C-18 | week10 |
| C-30 | 分支整併回 `main`；單人專案不再開長期分支 | week10 |
| C-31 | snapshot 的時機改為「setup-motors 完成後、機構組裝與 calibrate 之前」 | week11 |
| C-32 | snapshot 工具重寫，並規定工具寫好當天進版控 | week11 |
| C-33 | 學習筆記與實驗紀錄分開 | week11 |
| C-34 | （空號） | 不可考 |
| C-35 | （空號） | 不可考 |
| **C-36** | 模擬器在扭矩開啟時維持最壞情況（全速衝向 0），V-29 的實測結果不用來修正它 | **孤兒號，見下方** |
| **C-37** | 新增 `docs/architecture.md`：四層分層與移植時各層的命運 | **孤兒號，見下方** |
| C-38 | （空號） | 不可考 |
| C-39 | （空號） | 不可考 |
| C-40 | （空號） | 不可考 |
| C-41 | W13 改為定量對照實驗 | week12 |
| C-42 | C 驅動的硬性規範只約束 `src/`、`sim/`、`tests/` | week12 |
| C-43 | 維持 Windows，但原本的理由已經失效 | week12 |
| C-44 | 防護規則不得依賴記憶，必須能偵測自己的前提失效 | week12 |
| C-45 | W13 新增重試對照組（`--read-retries` 2 vs 0）。**已結案**（week13 §9.1）。⚠ 12/03 記為「每個 run 約一筆」，三階段全掃後實為 16 筆（§9.2） | schedule.md |
| C-46 | 題目範圍暫訂：維持原題，「實作驗證」界定為 PC 端協定驗證 | week13 |
| C-47 | 本人重寫 `src/` 至通過驗收 A/B；測試維持現狀。判準：抄寫可委外，推導不行 | week13 |
| C-48 | 分析門檻一律用絕對值，不用隨資料浮動的倍數 | week13 |
| C-49 | W14 內容更換：測試與強化 → 補完 pyctrl 第 3–5 步；原內容多數已以別的名字完成，缺口移至 W16。其中「沒有第二個硬體時段」已被 C-51 推翻 | week14 |
| C-50 | 迴圈抖動的判準一律排除「有額外 I/O」的週期，比照 `cadence.py` 的 `temp_read` 旗標 | week14 |
| C-51 | 12/10 場次取消；第 5 步與 V-30、V-35、V-37、≥ 30 分鐘連續遙控移到 12/28 meeting 之後的最後一場 | week16 |
| C-52 | 最後一場定在 12/28（一）下午，只做 V-35 與第 5 步（含 V-39）；V-30、V-37、≥ 30 分鐘連續遙控移至下學期 | week16 |
| C-53 | 12/28 meeting 不提待議事項；C-46 的確認、問題 01、15、16 與 F-92 的規格方向留到下學期 | week17 |
| C-54 | 12/28 下午的最後一場取消；V-35、pyctrl 第 5 步與前置校正移到下學期第一次實驗 | week17 |

---

## 孤兒號的處理（2026/12/02）

**F-46、F-47、F-49、F-50、F-51、C-36、C-37 在本表之前沒有任何定義**，只以引用的形式
散在其他文件裡。它們全部配於 11/17 到 W12 之間，也就是 W5、W6、W7、C 驅動四個對話
封存的那段時間。

**不照 F-52 的前例宣告空號**，因為那條前例的成立條件是「內容不可考」，這七個不成立——
它們的內容在引用處都完整保留。上表的敘述即為正式定義，來源如下：

| 號 | 內容還原自 |
|---|---|
| F-46 | `learning/python-02-struct.md` 第 386 行、commit `aea1ee4` |
| F-47 | `learning/python-02-struct.md` 第 385 行 |
| F-49 | `week11.md` 第 259 行、`week12.md` 第 30 行、`week13.md` 第 45 行 |
| F-50 | `conventions.md` §2、§6，`week13.md` §3 |
| F-51 | `week11.md` 第 130 行、`verification-list.md` V-25、`sim/README.md` |
| C-36 | `verification-list.md` V-29 列 |
| C-37 | `architecture.md` 第 3 行的「狀態」欄、`week12.md` 第 220 行 |

**C-34、C-35、C-38、C-39、C-40 五個號零引用，內容不可考，宣告空號**，依 F-52 的前例
不回填、不重用。

**依 C-23，原 lab log 一律不回頭補寫。** 本表是索引，不是補丁。

---

## 為什麼這會發生，以及為什麼之前看不見

規則本身存在：協作規則寫著「配號的同時就要寫進檔案」。它失效了十三次，而**沒有任何
東西會報錯**——又是 C-44。

V 之所以只壞了一個（V-32 漏列在表上），正是因為 V 有一張表，少一列看得出來。F 和 C
沒有，所以少十三個也看不出來。**本表加上 `tools/check_numbering.py` 就是那個結構性
對策**：下次再漏，`check_numbering` 會當場報出來，而不是等三週後有人想起來去數。
