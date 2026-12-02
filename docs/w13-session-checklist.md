# W13 實驗室場次操作清單 — 2026/12/03（四）

**目標**：取得教授指定的定量對照資料（C-41、C-45），並順帶結清幾條 V。
**原則**：**風險最高的步驟排最前面，教授要的資料排第二，其餘可砍。**

`cadence.py` 從未對真機跑過。先跑滿 12 分鐘才發現欄位寫錯，這堂課就沒了——
所以階段 2 的十秒試跑不可跳過。

---

## 進場前必須已經成立

- [ ] `tools/cadence.py` 是 1.1 版（修過 LeRobot 0.6.2 的 import 路徑）
- [ ] 在家跑過 `python tools/probe_lerobot.py`，七項全過
- [ ] 在家跑過 fake 乾跑，`cadence_plot.py` 吃得下 CSV
- [ ] 筆電電源帶了，`conda activate lerobot` 能用
- [ ] 手機能拍照（異常畫面、接線、馬達標籤）

---

## 階段 1　開機與連線（約 15 分）

**1. 接電前核對電源標籤**
- [ ] leader ← **5 V** 變壓器（馬達額定 7.4 V，但實際用 5 V）
- [ ] follower ← **12 V** 變壓器

> 接反會燒馬達，**不可逆**。這是全場唯一一個做錯就結束的步驟，所以排第一。

**2. 接 USB，用官方工具分辨哪個 port 是哪支**

```
lerobot-find-port
```

依提示拔掉其中一條再插回，它會告訴你那條是哪個 port。**兩支各跑一次。**

> 不要用「看裝置管理員」——兩片都是 WCH CH343P，描述完全一樣，分不出來。

- [ ] follower = `COM____`
- [ ] leader = `COM____`

**3. 原生 teleoperate 跑 30 秒確認鏈路 —— 手扶著 follower，電源開關放手邊**

```
lerobot-teleoperate ^
  --robot.type=so101_follower --robot.port=COM? --robot.id=my_follower ^
  --teleop.type=so101_leader  --teleop.port=COM? --teleop.id=my_leader
```

> **為什麼要扶著**：F-67。`connect()` 走完時 follower 的扭矩是**開的**，而整條路徑
> 從未寫過 `Goal_Position`；依 F-49 剛上電 `0x2A` 讀到 0。若韌體不自動同步，六軸會
> 同時衝向位置 0，而且依 F-17 出廠 Phase 速度 0 等於全速。
>
> 11/24 沒發生，所以韌體**很可能**會同步——但那是推論，不是量測。
> **這是今天第一個會觸發 connect 的動作，扶著。**

- [ ] 能動、沒有異常警告 → 繼續
- [ ] 有警告 → **拍照**，記下文字，再繼續

---

## 階段 2　cadence.py 首次真機（約 10 分）← 風險最高

**4. 十秒試跑，不讀溫度。輸出丟到暫存資料夾**

```
python tools\cadence.py --port COM_follower --leader-port COM_leader ^
  --condition A --label smoke --hz 60 --seconds 10 --temp-every 0 ^
  --out %TEMP%\w13smoke
```

> `--out` 指到 `%TEMP%` 是刻意的。試跑若寫進 `snapshots/cadence/`，
> `cadence_verdict.py` 會把它當成正式 run 一起統計。

**5. 看 `cadence.py` 自己印的摘要就好，不必開 CSV**

它跑完會印週期數、實際頻率、三段的 p50 / p99 / max。要對的是：

- [ ] 約 **600** 個週期
- [ ] 三段都不是 0，量級與 11/24 相近（observe ≈ 1.2、teleop ≈ 1.1、send ≈ 0.2 ms）

**6. 再跑十秒，這次開溫度**（唯一沒驗過的東西）

```
python tools\cadence.py --port COM_follower --leader-port COM_leader ^
  --condition A --label smoke-temp --hz 60 --seconds 10 --temp-every 5 ^
  --out %TEMP%\w13smoke
```

- [ ] 沒有 `[warn] 讀不到溫度` → 正式量測用 `--temp-every 10`
- [ ] 有警告 → **正式量測一律 `--temp-every 0`**，不要在現場除錯

> 溫度只是加分項，包在 `try` 裡不會中斷實驗。為它卡住主線是本末倒置。

---

## 階段 3　正式量測（約 40 分）← 教授要的東西，優先保護

每次 180 秒。**條件只是標籤，程式碼完全相同**——唯一的變數是你的手在做什麼。

共同前綴（每一次都一樣，只有後面三個參數換）：

```
python tools\cadence.py --port COM_follower --leader-port COM_leader ^
  --hz 60 --seconds 180 --temp-every 10 ^
```

| 接在後面的參數 | 你要做的動作 |
|---|---|
| `--condition A --label idle` | **手不要碰 leader。** 迴圈照跑，匯流排流量與六軸遙控完全相同 |
| `--condition B --label single` | 只緩慢移動**一個**關節（建議 shoulder_pan），其餘不動 |
| `--condition C --label full` | 正常六軸遙控，連續自然動作 |
| `--condition D --label load --note "夾持 ___ g、姿勢 ___"` | 夾持物體或手臂伸直 |
| `--condition C --label noretry --read-retries 0` | 跟 `full` **做一樣的動作** |
| `--port fake --condition C --label baseline`（不接 `--leader-port`） | 不碰硬體，坐著等 3 分鐘 |

### 跑的順序（重要，不要照表由上而下跑）

```
7  fake-baseline-1      ← 開場基準
8  A idle-1
9  C full-1             ← 跑完立刻看印出來的 max，見下方「適應性判斷」
10 B single
11 A idle-2
12 C full-2
13 D load
14 A idle-3
15 C full-3
16 C noretry-1  (--read-retries 0)
17 C noretry-2  (--read-retries 0)
18 fake-baseline-2      ← 收場基準
```

**為什麼要交錯，不要 A 跑三次再 C 跑三次。** 如果 A 全在前面、C 全在後面，而筆電在
這 40 分鐘裡發熱、背景程式變化，**就分不出「條件造成的差異」與「時間造成的差異」**，
整個對照的意義就沒了。交錯之後時間效應平均分攤到每個條件上。

**A 與 C 各跑三次，B 與 D 各一次。** 每次 180 秒 = 10,800 個樣本，對 p50／p90／p99
早就飽和了，重複買到的不是更準的百分位，而是**run 之間的變異**——而那正是「條件間
的差異是真的」這個主張需要的東西，單一 run 的樣本數再多也量不到。B 與 D 是輔助條件，
不必重複。

**`fake` 放頭尾是刻意的。** 它夾住整場，偵測機器狀態在這段時間裡有沒有漂移。
若開場與收場的 fake 分布明顯不同，所有跨條件的比較都要打折——**而這件事只有這樣排
才知道**。11/30 的乾跑基準：`work` p50 2.619 ms、p99.9 2.841 ms、max 3.023 ms（F-69）。

純跑動時間約 33 分鐘。時間不夠時依最後一節的順序砍。

### 適應性判斷：第 9 步跑完立刻看 max

長尾很可能抓不到。11/24 是 **40,797 個週期裡只有 1 筆**，換算下來：

| 總週期 | 至少抓到一筆的機率 |
|---|---:|
| 180 秒（10,800） | **23%** |
| 3 × 180 秒（32,400） | **55%** |
| 要到 90% | 約 **26 分鐘**的條件 C |

**單跑一次有 77% 的機率一筆都抓不到**，那樣 Q1／Q2／Q3 全部無解，C-45 判不出來。

所以第 9 步（`full-1`）跑完**立刻看 `cadence.py` 印的 `teleop_ns ... max`**：

- [ ] max 數十 ms → 長尾抓得到，照上面的順序走
- [ ] max 只有 2 ms 上下 → 當天長尾率低。**把後續的 C 改成 `--seconds 600`**，
      並且動作加劇（多軸同時快速移動）。寧可砍掉 B 和 D 也要讓 C 跑夠久

（前提是長尾率與 11/24 相同。若它跟手的動作劇烈程度相關，用力動可能高得多——
這也是為什麼要現場看第一次的結果再決定。）

**#11 預期會提早中斷**（`ConnectionError`）。那不是失敗，是訊號。

> **資料不會因此遺失**——`cadence.py` 1.2 版起會接住迴圈裡的任何例外，照常寫檔，
> 並把例外全文記進 JSON 的 `aborted` 欄位。1.1 版不會，那個版本會在這裡把整份資料
> 弄丟（12/02 清單演練時發現）。
>
> 螢幕上的例外訊息還是要**拍照**：V-33 要看它提到幾顆馬達。

> 若 #11 跑完 180 秒沒中斷，代表當天沒有壞封包，長尾可能也不會出現。
> 此時把 #9 和 #11 **各再跑一次**，動作更劇烈（多軸同時快速移動）。

**#12 是第五組對照**，回答「這台電腦今天有多少抖動」。**必須當天跑**——對照組要與
實驗組同一個機器狀態。排最後是因為它不需要手臂。11/30 的乾跑基準：`work` p50
2.619 ms、p99.9 2.841 ms、max 3.023 ms（F-69）。

每跑完一次：
- [ ] 確認 CSV + JSON 都寫出來了
- [ ] `--note` 填了當下的實際情況

---

## 階段 4　待驗證項目（剩多少時間做多少）

### 先講工具：`snapshot.py` 寫不了暫存器

它是硬性唯讀（`ALLOWED_INSTRUCTIONS = {PING, READ}`，兩道防線），本階段要寫入的步驟
它一概做不到。用 LeRobot 的 bus，在 **Miniforge Prompt** 開一個 Python：

```python
from lerobot.teleoperators.so_leader import SO101Leader, SO101LeaderConfig
L = SO101Leader(SO101LeaderConfig(port="COM?", id="my_leader"))
L.bus.connect()          # ← 只開埠。絕對不要用 L.connect()
```

> **`L.bus.connect()` 和 `L.connect()` 差一個字，差別很大。** 後者會跑 `configure()`，
> 寫 PID、`Return_Delay_Time`、operating mode——**對 follower 還會把扭矩打開**（F-67）。
> V-29 的前提正是「扭矩關閉、`0x2A` = 0」，跑了 `connect()` 初始條件就沒了，
> **而且不會有任何錯誤訊息**。

讀寫都用暫存器名稱，不用位址：

```python
L.bus.read("Present_Position", "gripper")    # 0x38
L.bus.read("Goal_Position", "gripper")       # 0x2A
L.bus.write("Torque_Enable", "gripper", 1)   # 0x28
L.bus.write("Return_Delay_Time", "gripper", 250)   # 0x07
```

follower 換成 `from lerobot.robots.so_follower import SO101Follower, SO101FollowerConfig`。

---

**13. V-29 第二階段（約 2 分，已降為確認）**

在 **leader 的夾爪**上做，不要在 follower 上。

- [ ] `L.bus.connect()`（**不是** `L.connect()`）
- [ ] `L.bus.disable_torque()`，用手把夾爪轉到遠離 0 的位置
- [ ] `L.bus.read("Present_Position", "gripper")` ＝ ________
- [ ] `L.bus.read("Goal_Position", "gripper")` 確認為 0
- [ ] `L.bus.write("Torque_Enable", "gripper", 1)` → **立刻**重讀上面兩個
- [ ] `Goal_Position` 變成當前位置 → 韌體會同步（符合推論）
- [ ] `Goal_Position` 仍為 0 且夾爪開始移動 → 韌體不同步，**立刻關電源**

> 選 leader 夾爪的四個理由：5 V 供電扭矩低、已 calibrate 有韌體限位、
> 夾爪行程最短慣量最小、leader 本來就設計成可被手帶動。

**14. V-01　`0x07` 可逆實驗**

- [ ] 量基準 RTT：`python tools\snapshot.py --port COM? --label v01-before --ids 1 --rtt 100 --out %TEMP%\w13v01`
- [ ] `bus.write("Return_Delay_Time", "shoulder_pan", 250)`
- [ ] 重量 RTT（同上，`--label v01-after`）→ 是否增加約 0.5 ms
- [ ] **寫回 0**：`bus.write("Return_Delay_Time", "shoulder_pan", 0)`
- [ ] 再量一次確認回到基準（`--label v01-restored`）

> `snapshot.py` 的 `--rtt` 本來就是量往返時間用的，這裡不需要新工具。
> 寫回 0 之後一定要再量一次——「以為寫回去了」和「真的寫回去了」是兩回事。

**15. V-32　兩端夾爪跨距差 25%（約 1 分鐘）**

- [ ] follower 夾爪全開，`read("Present_Position", "gripper")` ＝ ________（校正檔 max 3530）
- [ ] leader 夾爪全開，同上 ＝ ________（校正檔 max 3224）
- [ ] 兩者與校正檔相符 → 是機構差異，V-32 結案
- [ ] 某一端讀到明顯更大的值 → 該端 calibrate 時沒掃到底，要重做

**16. V-30　`0x43–0x44` 扭矩開啟後重讀**

- [ ] 扭矩關閉時讀一次（F-60 說此時是位置的複本）
- [ ] `write("Torque_Enable", ..., 1)` 後重讀，看是否變成內部目標值

**17. 選做**：V-15 可寫性、V-20、V-31、V-10

---

## 階段 5　離場前

- [ ] 全部 CSV + JSON 複製到 `snapshots/cadence/`
- [ ] 異常畫面都拍了照
- [ ] 把當天的意外寫進手機備忘錄（回家才寫會忘細節）
- [ ] **關扭矩再斷電**

---

## 時間不夠時的砍除順序

由先砍到最後才砍：

1. 階段 4 的選做項目
2. `idle-3` 與 `full-3`（第三次重複）
3. V-30
4. `D load`
5. V-01（可惜，但它支撐的 F-36 敘事已經靠出廠快照成立）
6. `B single`
7. `idle-2` 與 `full-2`（第二次重複）

**絕對不能砍**：階段 1、階段 2、`idle-1`、`full-1`、至少一次 `noretry`、
以及頭尾兩次 `fake`。

理由：教授要的是**對照實驗**。只有一個條件的資料不構成對照；A 與 C 是最小可用的一組
（不動 vs 動），#12 是唯一能判定長尾成因的設計。其餘都是加分。

---

## 回家之後

- V-33（STS3215 是真 SYNC READ 還是逐顆讀）**從資料反推**，不必在現場做：
  若 `teleop_ns` 的分布呈現六個離散階梯，就是逐顆讀
- 四張圖：`python tools/cadence_plot.py snapshots/cadence/ --out docs/diagrams/w13`
- 判讀寫進 `docs/lab-log/week13.md`
