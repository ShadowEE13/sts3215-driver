# Python 03：固定頻率主迴圈與抽乾佇列

**日期**：2026/12/02（W13）
**對應**：Python 第 3 步（`pyctrl/receiver.py` 的主迴圈改成固定頻率 + 每週期抽乾 socket 佇列）
**環境**：Windows、`lerobot` 環境（`conda activate lerobot` 後用 `python`，不用 `py`）
**規格依據**：`interface-spec.md` §6.1（100 Hz 目標、控制層只取最新一包、可能降為 50 Hz）
**參考實作**：`tools/cadence.py` 的 `run()`（10800 週期實跑過）。讀懂，不抄

> 100 Hz 是暫定值。§6.1 寫明「若六軸 SYNC WRITE 加上回應讀取無法在 10 ms 內完成，降為 50 Hz」，
> 這個判斷要等 12/03 的實測資料。程式裡頻率只出現在一個常數，結構不為 100 Hz 做任何優化。

---

## 一句話總結

<!-- 這一課最核心的一件事。複習時只看這行也要能想起全貌——寫學到什麼，不是做了什麼 -->


---

## 一、為什麼要用絕對喚醒點

### 用法

```python
import time

LOOP_HZ = 100                            # 唯一出現頻率的地方
PERIOD_NS = 1_000_000_000 // LOOP_HZ     # 10_000_000 ns；底線只是分隔，Python 忽略

t0 = time.perf_counter_ns()
next_deadline = t0 + PERIOD_NS
while True:
    # ... 一個週期的工作 ...
    remaining = next_deadline - time.perf_counter_ns()
    if remaining > 0:
        time.sleep(remaining / 1e9)      # sleep 吃秒，奈秒要換算
    next_deadline += PERIOD_NS           # 從上一個 deadline 推，不是從 now 推
```

三種固定週期的寫法：

| 寫法 | 每週期睡多久 | 誤差 |
|---|---|---|
| A：`sleep(PERIOD)` | 固定一個週期 | sleep 多睡的 + 工作時間，**每週期累積** |
| B：`sleep(PERIOD - 工作時間)` | 扣掉工作時間 | 扣不到 sleep 自己多睡的，**仍然累積**，只是比較慢 |
| C：`sleep(next_deadline - now)`，`next_deadline += PERIOD` | 睡到絕對時刻 | 這次多睡，下次自動少睡，**不累積** |

C 的喚醒點是 `t0 + n × PERIOD`，跟「上一次實際醒來是什麼時候」無關。sleep 的不精確只會讓**這一個**週期抖一下，不會拖累後面的週期。

**`next_deadline += PERIOD_NS` 是整個寫法的關鍵。** 寫成 `next_deadline = now + PERIOD_NS` 就退化成 B。

Windows 上 sleep 的實測依據：

| 要求 | 實測 | 出處 |
|---|---|---|
| `sleep(0.01)` | 10.833 ms | F-35 |
| `sleep(0.001)` | 1.4–1.7 ms | 2026/12/02，`sender_demo.now_us()` 驗證時順帶量到 |

多出來的約 0.4–0.8 ms 不隨要求時間等比例縮小，是固定額外開銷。

### 我的理解

  1. A、B、C 三種寫法，跑 1 分鐘（6000 週期）後各會偏掉多少？用 F-35 的 10.833 ms 估算 A。
  A: A 4998ms, B 3700ms, C 0ms
  2. 為什麼 B「扣掉工作時間」還是會累積？它少扣了什麼？
  A: B少扣了多睡的時間。
  3. C 裡面 sleep 一樣不準，為什麼長期平均還是精確的？
  A: 因為下一次的時間是上一次直接加上週期算出來的，睡多久與時間無關。
  4. next_deadline = now + PERIOD_NS 和 next_deadline += PERIOD_NS 差在哪？
  A: 用到now的話，時間一樣會波動。


### 實驗與結果

> 在 Windows / lerobot 環境的 REPL 跑。數字因機器負載而異，重點是三者的相對關係。

**實驗 1：sleep 本身的誤差**

```python
import time
for req_ms in (10, 5, 2, 1):
    t = time.perf_counter_ns()
    for _ in range(100):
        time.sleep(req_ms / 1000)
    avg = (time.perf_counter_ns() - t) / 100 / 1e6
    print(f"要求 {req_ms} ms，平均 {avg:.3f} ms，多 {avg - req_ms:.3f} ms")
```

| 要求 | 預期 | 實際 |
|---:|---|---|
| 10 ms | 約 10.8（F-35） |10.751
| 5 ms | 多出的量與 10 ms 相近 |5.710
| 2 ms | 同上 |2.647
| 1 ms | 約 1.4–1.7 |1.660

觀察：「多出的量」是否大致固定？

是。四次分別多 0.751、0.710、0.647、0.660 ms，落在 0.65–0.75 ms 之間，**不隨要求時間等比例縮小**。這是固定額外開銷：要求 1 ms 時誤差佔 66%，要求 10 ms 時只佔 7.5%。

**實驗 2：A、B、C 跑 500 週期的總時間**

```python
import time
PERIOD_NS = 10_000_000
N = 500

def fake_work():                     # 假裝工作 1 ms（忙等，不用 sleep）
    end = time.perf_counter_ns() + 1_000_000
    while time.perf_counter_ns() < end:
        pass

# A：固定 sleep
t = time.perf_counter_ns()
for _ in range(N):
    fake_work()
    time.sleep(PERIOD_NS / 1e9)

print("A", (time.perf_counter_ns() - t) / 1e9, "s")

# B：扣掉工作時間
t = time.perf_counter_ns()
for _ in range(N):
    w = time.perf_counter_ns()
    fake_work()
    time.sleep((PERIOD_NS - (time.perf_counter_ns() - w)) / 1e9)

print("B", (time.perf_counter_ns() - t) / 1e9, "s")

# C：絕對喚醒點 —— 自己寫，對照 cadence.py 的 run()
t = time.perf_counter_ns()
next_time = t + PERIOD_NS
for _ in range(N):
    fake_work()
    rest_time = next_time - time.perf_counter_ns()
    if rest_time > 0:
        time.sleep(rest_time / 1e9)
    next_time += PERIOD_NS

print("C", (time.perf_counter_ns() - t) / 1e9, "s")

```

| 寫法 | 理想 | 預期 | 實際 |
|---|---:|---|---|
| A | 5.000 s | 約 5.9 s（每週期 1 ms 工作 + 約 10.8 ms sleep） |5.813|
| B | 5.000 s | 約 5.4 s（只剩 sleep 多睡的累積） |5.305|
| C | 5.000 s | 約 5.00 s |5.002|

### 踩過的坑

> 預先列出，實際踩到時補上當時的情境。

| 寫法 | 結果 | 原因 |
|---|---|---|
| `next_deadline = time.perf_counter_ns() + PERIOD_NS` | 頻率慢慢掉，跟 B 一樣 | 從 now 推，sleep 多睡的又被算進去了 |
| `time.sleep(remaining)`，`remaining` 是奈秒 | 一次睡一千萬秒 | `sleep` 吃秒，要 `/ 1e9` |
| `remaining` 是負的還照樣 `sleep` | `ValueError: sleep length must be non-negative` | 工作超時時 remaining < 0，要先判斷 |
| 以「醒來時已晚於喚醒點」判定超時並 resync | **每個週期都 resync**，退化成相對計時，約 92 Hz | Windows 的 sleep 必定晚醒約 0.7 ms（實驗 1、F-35），每次醒來都「遲到」。超時只能在 sleep **之前**以 `remaining <= 0` 判定（F-79） |
| `PERIOD_NS = 1e9 / LOOP_HZ` | 變成 float，喚醒點累加會帶浮點誤差 | 用 `//` 維持整數；60 Hz 時 1e9 除不盡，每週期少 0.67 ns，一分鐘約 2.4 µs，可忽略 |

---

## 二、兩個時鐘，兩種用途

### 用法

| 用途 | 時鐘 | 理由 |
|---|---|---|
| 封包的 `timestamp_us` | ctypes `GetSystemTimePreciseAsFileTime()`（§2.4、F-50） | 要跟 B 的時間相減，兩端必須同一個 epoch |
| 主迴圈的喚醒點、週期間隔 | `time.perf_counter_ns()` | 同一行程內量間隔：單調遞增、高解析度、不受 NTP 對時影響 |

§2.4 禁用 `perf_counter`，指的是**跨行程**相減的時間戳。主迴圈的節拍是**同一個行程內**的間隔，正好是 `perf_counter` 的用途，§2.4 自己也這樣寫。`tools/cadence.py` 同樣是「間隔用 `perf_counter_ns`，牆鐘只取一次當錨點」。

用 `_ns` 版本：回傳整數奈秒，跟協定「一律整數」的原則一致，也不會有 float 的累加誤差。

### 我的理解


  1. 為什麼喚醒點不能用牆鐘（time.time_ns() 或 ctypes 版本）？NTP 對時把牆鐘往回調 50 ms 時，絕對喚醒點的迴圈會發生什麼事？
  A: 喚醒點需要的是單調，時鐘只能往前走。NTP 對時把牆鐘往回調 50 ms，會讓迴圈多睡且跳過好幾個週期沒做事。
  2. §2.4 禁用 perf_counter，這裡卻用它，矛盾嗎？
  A: 不矛盾，因為兩邊做的減法不一樣。


### 實驗與結果

<!-- 可選：perf_counter_ns() 與 now_us() 各連呼叫兩次相減，比較解析度 -->

### 踩過的坑

---

## 三、非阻塞 socket 與抽乾佇列

### 用法

```python
sock.settimeout(0)          # 等同 sock.setblocking(False)

# 佇列空時，recvfrom 立刻拋 BlockingIOError，不會等
```

| 佇列狀態 | `settimeout(1)`（第 2 步） | `settimeout(0)`（第 3 步） |
|---|---|---|
| 有封包 | 立刻回傳 | 立刻回傳 |
| 空的 | 等最多 1 秒，拋 `TimeoutError` | **立刻**拋 `BlockingIOError` |

**例外的階層**：

```
OSError
 ├── TimeoutError        ← 第 2 步的「沒有封包」（設了 settimeout(0) 之後不會再出現）
 ├── BlockingIOError     ← 第 3 步的「沒有封包」（Windows：WinError 10035）
 └── 其他                ← 真正的錯誤，例如 WinError 10040（F-33）
```

`except BlockingIOError` 必須在 `except OSError` 之前，與 F-48 同一個陷阱：寫反的話「佇列空了」會被當成封包錯誤，**每秒印一百行**。

**抽乾**：每個週期用一個內層迴圈一直 `recvfrom`，直到 `BlockingIOError` 為止，只留最新的一包。

依據 §6.1：發送頻率高於控制層處理能力時，控制層只取最新的目標。這是規格承諾的行為，不是優化：B 與控制層的頻率本來就不必相同。

**「只取最新」只適用於運動目標**（`interface-spec.md` v1.6、F-80）。抽出來的每一包都要**依序**處理它的狀態效果：§2.5 的驗證、watchdog 重置、`seq` 基準推進、`ESTOP` / `RESUME` 的切換。只有 `JOINT` 與 `GRIPPER` 的目標值取最後一包，而且**兩者各自取**：共用一格時，同週期的 `[JOINT, GRIPPER]` 會讓 GRIPPER 蓋掉 JOINT，與 F-80 同類。v1.5 以前的字面寫法「只取最新一包」，會讓同一週期抽出的 `[ESTOP, JOINT]` 把 `ESTOP` 當舊包丟掉。被較新目標取代的封包仍回 `OK`（§5）。

**抽乾要有上限**：一個週期最多讀固定包數（例如 64），超過就留到下個週期。否則 B 若出錯狂送，佇列永遠抽不乾，內層迴圈出不來，整個控制迴圈連 watchdog 都跑不到。外面送進來的東西，不能決定迴圈何時結束。

**「最新一包」= 最後一個通過驗證的**：一個週期抽出 `[合法 seq=10, 合法 seq=11, 壞 CRC]`，用的是 seq=11，不是「這週期沒收到」。每包都 `parse`，留最後一個 `ST_OK` 的運動目標，被跳過的與壞掉的都計數。第 4 步加上 §2.5 第 5 項後，「最新」改為「seq 最大且五項全過」。

**Ctrl+C**：`time.sleep` 在 Windows 上可被 Ctrl+C 中斷，每週期都會 sleep，所以最多一個週期就會反應，比第 2 步的 `settimeout(1)` 更快。

### 我的理解


  1. 為什麼 settimeout(1) 和抽乾佇列衝突？佇列空的那一刻會發生什麼事？
  A: 抽乾的結束條件是「佇列空了」，而 settimeout(1) 讓「確認佇列空了」這件事要等上 1 秒。
  2. 為什麼「抽乾只留最新」是規格承諾的行為，而不是效能優化？（提示：§6.1、§1「控制資料會過期」）
  A: 優化改變的是快慢，這條規則改變的是對錯：沒有它，手臂會跟著越來越舊的指令走，而 §6.1「B 不需配合」的承諾也跟著失效。
  3. 抽乾的內層迴圈為什麼要有上限？誰能讓它永遠不結束？
  A: 外部輸入不能決定控制迴圈什麼時候結束。 每個週期做的工作都要有上界。
  4. 為什麼「最新一包」要選最後一個合法的，而不是最後收到的？
  A: 能取代目標的只有另一個有效目標；壞封包沒有可信的內容，不能蓋掉好封包。
  5. BlockingIOError 寫在 OSError 後面，程式會當掉嗎？會發生什麼事？
  A: 不會當掉，但抽乾的出口會被 OSError 搶走：輕則每秒印一百行，重則抽乾變成無窮迴圈。


### 實驗與結果

**實驗 3：空佇列的非阻塞 recvfrom**

```python
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.bind(("127.0.0.1", 0))
s.settimeout(0)
s.gettimeout(), s.getblocking()
s.recvfrom(512)
issubclass(BlockingIOError, OSError)
BlockingIOError.__mro__
```

| 輸入 | 預期 | 實際 |
|---|---|---|
| `s.gettimeout(), s.getblocking()` | `(0.0, False)` | `(0.0, False)` |
| `s.recvfrom(512)` | 立刻拋 `BlockingIOError: [WinError 10035] ...`（Linux 為 `[Errno 11] Resource temporarily unavailable`） | `BlockingIOError: [WinError 10035] 無法立即完成通訊端操作，而且無法停止。` |
| `issubclass(BlockingIOError, OSError)` | `True` | `True` |
| `BlockingIOError.__mro__` | `(BlockingIOError, OSError, Exception, BaseException, object)` | `(<class 'BlockingIOError'>, <class 'OSError'>, <class 'Exception'>, <class 'BaseException'>, <class 'object'>)`|

**實驗 4：佇列排隊與抽乾**

```python
import socket
a = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); a.bind(("127.0.0.1", 0)); a.settimeout(0)
b = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
for i in range(5):
    b.sendto(bytes([i]), a.getsockname())

# 現在 a 的佇列裡有 5 包。寫一個內層迴圈把它抽乾，只留最後一包，並數總共抽了幾包。
latest = None
count = 0
MAX_DRAIN = 64

while count < MAX_DRAIN:
    count += 1
    try:
        data, addr = a.recvfrom(512)
    except BlockingIOError:
        break
    except OSError:
        continue
    latest = data

print(latest, count)
```

| 預期 | 實際 |
|---|---|
| 抽出 5 包，留下 `b'\x04'`，第 6 次 `recvfrom` 拋 `BlockingIOError` | |

上面的實作把 `count += 1` 放在迴圈最上面：**只要嘗試了就算一次**，`BlockingIOError` 那一次也算進去（緊接著就 `break`，不影響）。`count` 因此是**嘗試次數**，拿來管上限；壞包也吃額度，否則一直送大封包的對端會讓上限失效。`receiver.py` 裡另外分出「收到」與「錯誤」兩個計數給每秒摘要。

**延伸**

| # | 操作 | 預期 | 實際 |
|---|---|---|---|
| 4-1 | 不送任何東西，直接跑 | `latest = None`：這就是「無新包週期」 | |
| 4-2 | 送 3 包、1 包 600 bytes、1 包 `bytes([9])` | 600 bytes 拋 `OSError`（10040）、`continue` 繼續抽，`latest = b'\x09'` | |
| 4-3 | 送 100 包好的 | 這次讀 64 次，再跑一次得到剩下的 | |
| 4-4 | 送 100 包 600 bytes | 嘗試 64 次就停，**不卡住** | |

### 踩過的坑

> 預先列出，實際踩到時補上當時的情境。

| 寫法 | 結果 | 原因 |
|---|---|---|
| `except OSError` 寫在 `except BlockingIOError` 前面 | 每個週期都印「封包錯誤」，每秒一百行 | `BlockingIOError` 是 `OSError` 的子類別（F-48 同類） |
| 保留 `settimeout(1)` 去抽乾 | 佇列空的那一刻卡 1 秒，整個週期作廢 | 阻塞模式下 recvfrom 會等 |
| 抽乾迴圈沒有上限 | 對端狂送時控制迴圈卡死 | 迴圈結束條件由外部決定 |
| 抽乾時遇到 WinError 10040 就 `break` | 那個週期後面的封包都沒讀 | 10040 只代表這一包太大，應該丟掉這包、繼續抽 |
| 抽乾對**全部**封包只留最新 | 同週期的 `[ESTOP, JOINT]` 丟掉 `ESTOP`，手臂照動 | 狀態效果要逐包處理，只有運動目標取最新（v1.6、F-80） |
| JOINT 與 GRIPPER 共用一個「最新目標」 | 同週期 `[JOINT, GRIPPER]` 時 JOINT 被蓋掉 | 兩種目標各自取最新（12/25 實作時發現） |

**12/10 實驗 4 實際踩到的**

| 寫法 | 結果 | 原因 |
|---|---|---|
| `count++` | `SyntaxError` | Python 沒有 `++`。更危險的是 `++count`：不報錯，被讀成「正正 count」，值不變 |
| `latest = -1` 當「沒收到」 | 能跑，但型別混用（`bytes` 與 `int`），之後 `-1` 可能是合法值 | C 的哨兵值習慣；Python 用 `None`，判斷寫 `is None` |
| `while count <= 64` | 讀 65 包 | 差一：要 64 包是 `< 64` |
| 10040 分支直接 `continue`、不計數 | 一直送大封包時上限失效，抽乾變無窮迴圈 | 上限要數**嘗試次數**，壞包也消耗工作量 |

**12/25 第 3 步實際踩到的**

| 寫法 | 結果 | 原因 |
|---|---|---|
| 用了 `SUMMARY_NS` 卻沒定義 | 啟動即 `NameError` | Python 執行到那一行才檢查名稱 |

---

## 四、工作超時：追趕還是重新對齊

### 用法

某個週期被 OS 搶走 50 ms，`next_deadline` 已經落後 5 個週期。

| 策略 | 寫法要點 | 之後幾個週期 | 長期平均頻率 |
|---|---|---|---|
| 追趕（catch-up） | 照樣 `next_deadline += PERIOD_NS` | `remaining` 連續 5 次為負，**背靠背不睡**跑 5 個週期 | 精確 |
| 重新對齊（resync） | 在 sleep **之前**發現 `remaining <= 0` 時，`next_deadline` 改從現在重新起算（F-79：不能用「醒來晚了」判定） | 錯過的週期直接放棄，下一個 10 ms 後開始 | 略低 |

`tools/cadence.py` 用追趕：它要量的是每個週期的耗時，衝一下沒關係，資料上也看得出來。

控制迴圈的取捨：錯過的週期就算補跑，佇列裡也沒有新資料，補跑只是重複送同一個目標（§1：控制資料會過期）。

**本專題的選擇**：選 resync。 錯過的週期補跑也沒有新資料（控制資料會過期，§1），追趕只會在過載結束後用連續衝刺還債。resync 犧牲一點長期平均頻率，換來節拍穩定、過載時優雅降級。這也符合 §6.1 可能降為 50 Hz 的情境。超時次數計入每秒摘要。

不論選哪個，都數超時發生幾次，那是週期抖動的一部分。

### 我的理解

<!--
  1. 追趕和重新對齊，各自在什麼情況下是對的？
  2. 為什麼 cadence.py 選追趕？它的目的和 receiver.py 有什麼不同？
  3. 你選的策略，被搶走 50 ms 之後手臂會看到什麼？
-->

### 實驗與結果

**實驗 5：故意超時一次**（在 receiver 主迴圈某個週期插入 `time.sleep(0.05)`，驗完拿掉）

| 策略 | 預期 | 實際 |
|---|---|---|
| 追趕 | 該秒的摘要：週期數仍約 100、超時約 5 次、最長間隔約 50 ms，之後幾個間隔接近 0 | |
| 重新對齊 | 該秒的摘要：週期數約 95、超時 1 次、最長間隔約 50 ms | |

### 踩過的坑

---

## 五、每秒摘要：量測不干擾

### 用法

第 3 步迴圈固定 100 Hz，**不能每個週期 print**：print 的耗時會算進工作時間，量到的抖動有一部分會是 print 造成的。與 `cadence.py`「迴圈中不寫檔」同一個道理。

改成**每秒印一行摘要**，只用幾個計數器與「目前最大值」，不存每個週期：

| 欄位 | 意義 |
|---|---|
| 週期數 | 這一秒跑了幾個週期，應接近 `LOOP_HZ` |
| 最長間隔 | 相鄰兩個週期開始時間的最大差，抖動的上界 |
| 超時次數 | `remaining <= 0` 的次數 |
| 收到 | 這一秒 `recvfrom` 成功的包數 |
| 採用 | 成為該週期最新目標的次數；JOINT 與 GRIPPER 分開數，所以 ≤ 2 × 週期數 |
| 跳過 | 抽乾時被較新的包取代的 |
| 壞包 | `parse` 不是 `ST_OK` 的 |
| 無新包週期 | 抽乾時佇列是空的週期 |
| 最新 seq | 目前採用的 seq |

`pyctrl/` 不用 numpy（conventions §6），計數器與最大值不需要配置記憶體，也就不需要它。

**每秒那一行 print 也會汙染量測**（F-81）。殘差 = 相鄰 `t_start` 的差 − work − sleep（定義見 `week13.md`）。print 若不在 work 的範圍內就整筆算進殘差；100 Hz 下每 100 週期一次 = 1%，正好落在 p99 上，及格線會因為一行 print 而不過。

**C-50：有額外 I/O 的週期加旗標，統計時排除**，比照 `cadence.py` 讀溫度那一欄 `temp_read`。`receiver.py` 用第四個緩衝 `buf_summary` 記錄這個週期有沒有印摘要，算殘差時跳過，並印出排除了幾筆。

**要跟 12/03 的及格線比 p99，只存最大值不夠**，必須有每個週期的 `t_start`、`work`、`sleep`。conventions §6 禁的是 numpy，不是儲存：迴圈前預配置 `[0] * N`（四個 list 寫四行，不要 `[[0] * N] * 4`，那會是同一個 list 的四個別名），迴圈中只寫入不 append，跑完再排序取百分位。

12/03 的底噪（同一台機器、`cadence.py` fake、60 Hz、119,354 週期）：

| 指標 | 及格線 |
|---|---|
| 殘差 p50 | 0.065 ms |
| 殘差 p99 | ≤ 0.195 ms |
| 殘差 max | 0.91 ms |
| 排程型漏拍（殘差 > 20 ms） | 0 次 |

### 我的理解

<!--
  1. 為什麼每週期 print 會污染抖動的量測？
  2. 為什麼不存每個週期的間隔，只存最大值與計數？那失去了什麼？（對照 cadence.py 的逐週期 CSV）
  3. 無新包週期約 8% 是正常的，為什麼？（提示：sender_demo 實際約 92 Hz，F-35）
-->

### 實驗與結果

見第六節。

### 踩過的坑

---

## 六、第 3 步驗證

| # | 操作 | 預期 | 實際 |
|---|---|---|---|
| 1 | 只開 receiver，不送 | 每秒約 100 個週期、無新包週期 = 週期數；Ctrl+C 在一個週期內停下 | 12/25：週期 100、超時 0、收到 0、無新包週期 100 |
| 2 | sender_demo 照常送（約 92 Hz） | 每秒收約 92 包；約 8% 的週期無新包；跳過 ≈ 0 | |
| 3 | sender 加速到約 1000 Hz（`sleep(0.01)` 暫改 `sleep(0.001)`，實際約 600–700 Hz） | 每週期抽出數包，只採用最後一個；最新 seq 每秒跳數百；跳過 ≫ 0 | 12/25：週期 100、超時 0；收到 596–607、採用 100、跳過 496–507；最長間隔 10.47–11.89 ms |
| 4 | 主迴圈插入一次 `sleep(0.05)`（實驗 5） | 依所選策略 | |
| 5 | sender 送 600 bytes（F-33） | 壞包或錯誤計數 +1，迴圈不中斷，同週期後面的包照抽 | |
| 6 | 長跑 1 分鐘 | 每秒週期數穩定在 100 附近，沒有逐秒下滑（喚醒點不累積誤差） | |
| 7 | 淹沒：發送端完全不 sleep | 每秒週期數仍約 100；收到 ≈ 64 × 100，上限有效，不卡住 | 12/25：週期 100、超時 0；收到 **6400**、採用 100、跳過 6300；停送後下一秒恢復（收到 0）。該輪殘差 807 筆（排除 8）p50 0.003／p99 0.020／max 0.127 ms、漏拍 0 |
| 8 | sender_demo 正常送，receiver 跑滿 60 秒後算殘差 | p50 ≈ 0.065、p99 ≤ 0.195、max ≲ 0.91 ms、排程型漏拍 0（第五節及格線） | 12/25：5939 筆（排除 60）、p50 **0.011**、p99 **0.027**、max **0.501** ms、漏拍 **0**。全部低於及格線 |

第 8 項比 12/03 的底噪還低，不代表這支迴圈「比 Windows 還穩」：兩者的殘差裡都是「寫入量測緩衝 + 迴圈本身」的時間，`cadence.py` 每週期寫一列 8 欄的 numpy 陣列，這裡只寫 4 個 list 元素，本來就比較輕。及格線是上限，低於它就是通過。

第 3 項證明「抽乾」真的在運作：沒有它，無法區分「抽乾寫對了」與「剛好每週期只有一包」。

同週期 `[ESTOP, JOINT]`（F-80）屬於第 4 步，由 `tools/inject.py` 的情境 7 驗證。

### 踩過的坑

---

## Python ↔ C 對照

| Python | C | 說明 |
|---|---|---|
| `time.perf_counter_ns()` | `QueryPerformanceCounter()` | 單調高解析度計時器；只能量同一行程內的間隔 |
| `time.sleep(s)` | `Sleep(ms)` / `nanosleep()` | 都只保證「至少」睡這麼久 |
| `sock.settimeout(0)` | `ioctlsocket(s, FIONBIO, &one)` / `fcntl(fd, F_SETFL, O_NONBLOCK)` | 非阻塞模式 |
| `BlockingIOError` | `WSAEWOULDBLOCK`（10035）/ `EAGAIN` | 「現在沒有資料」，不是錯誤 |
| `next_deadline += PERIOD_NS` | RTOS 的 `vTaskDelayUntil()` | 絕對喚醒點；相對版本是 `vTaskDelay()` |
| `1_000_000_000` | `1000000000ULL` | Python 的底線只是分隔 |

其中 `vTaskDelayUntil` 值得記：下學期 STM32（C-08）上的 FreeRTOS 用的是同一個觀念，名字就叫「delay **until**」。

---

## 錯誤速查表

| 錯誤訊息 | 原因 | 怎麼修 |
|---|---|---|
| `BlockingIOError: [WinError 10035] ...` | 非阻塞 socket 的佇列空了 | 這是正常的，當作「抽乾了」，寫在 `except OSError` 前面 |
| `ValueError: sleep length must be non-negative` | 超時時 `remaining` 為負還照樣 sleep | 先判斷 `remaining > 0` |
| 每秒印一百行「封包錯誤」（不報錯） | `except OSError` 寫在 `except BlockingIOError` 之前 | 順序對調 |
| 每秒週期數逐漸下滑（不報錯） | `next_deadline` 從 now 推 | `next_deadline += PERIOD_NS` |
| 每秒週期數穩定在約 92（不報錯） | 每次醒來都被判成超時而 resync（F-79） | 超時只在 sleep 前以 `remaining <= 0` 判定 |
| `NameError: name '...' is not defined` | 常數用了沒定義（例：`SUMMARY_NS`） | 補在常數區 |
| `SyntaxError`（`count++`） | Python 沒有 `++` | `count += 1` |

---

## 對應到專題的設計決策

- 因為 Windows 的 sleep 有固定額外開銷（F-35；`sleep(0.001)` 實測 1.4–1.7 ms），所以用絕對喚醒點，`next_deadline += PERIOD_NS`
- 因為主迴圈的間隔是同一行程內的量測，所以用 `perf_counter_ns()`；封包時間戳仍走 ctypes 牆鐘（§2.4、F-50）
- 因為 §6.1 規定控制層只取最新的目標，所以每週期抽乾佇列，JOINT 與 GRIPPER 各自採用最後一個通過驗證的；狀態效果逐包依序處理（v1.6、F-80）
- 因為 `settimeout(1)` 會在佇列空時卡住，所以改 `settimeout(0)`，Ctrl+C 交給 sleep
- 因為 `BlockingIOError` 是 `OSError` 的子類別，所以 `except BlockingIOError` 在前（F-48 同類）
- 因為對端可能狂送，所以抽乾每週期有上限，而且上限數的是嘗試次數（壞包也算）
- 因為 Windows 的 sleep 必定晚醒，所以超時只在 sleep 前判定，採 resync（F-79）
- 因為 100 Hz 是暫定值（§6.1），所以頻率只出現在 `LOOP_HZ` 一個常數
- 因為每週期 print 會污染量到的抖動，所以改成每秒一行摘要，而且印摘要的週期加旗標、從殘差統計排除（F-81、C-50）

---

## 自我檢查

**1. 每個週期都 `sleep(0.01)`，100 Hz 的迴圈實際會跑幾 Hz？用絕對喚醒點之後呢？**
<details><summary>答案</summary>

依 F-35 約 10.833 ms + 工作時間，低於 92 Hz，而且是持續偏低。絕對喚醒點之後長期平均為 100 Hz，每週期的抖動約等於 sleep 的額外開銷（不到 1 ms），但不累積。
</details>

**2. 佇列裡有 `[seq=10 合法, seq=11 合法, seq=12 壞 CRC]`，這個週期採用哪一包？**
<details><summary>答案</summary>

seq=11。壞包不算「最新的有效指令」；它計入壞包數，不重置 watchdog（§2.5）。若這週期還抽出一包 `ESTOP`，它不會被 seq=11 取代，照樣生效（v1.6、F-80）。
</details>

**3. sender 以 92 Hz 送、receiver 以 100 Hz 跑，有沒有問題？反過來 receiver 降到 50 Hz 呢？**
<details><summary>答案</summary>

都沒問題。§6.1 明定兩邊頻率不必相同、控制層只取最新的目標。前者約 8% 的週期無新包，沿用上一個目標；後者每週期約抽出兩包，只用較新的那一包。這也是 §6.1「降為 50 Hz 時 B 不需配合」的根據。
</details>

**4. （自己出一題）**
<details><summary>答案</summary>

</details>
