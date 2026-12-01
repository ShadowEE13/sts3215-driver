# Python 02：struct 與封包解析

**日期**：2026/11/23（W12）
**對應**：Python 第 2 步（`pyctrl/receiver.py` 加上解析）
**環境**：Windows、Miniforge。本步驟不需要 `lerobot`。
**規格版本**：`interface-spec.md` **v1.5**（驗證順序見 §2.5，該節於 v1.4、v1.5 連改兩次）

> 第 5 步會在 `lerobot` 環境執行，那裡是 **Python 3.12.16**（F-50），時間戳必須走 `interface-spec.md` §2.4 的 ctypes 版本，不能用 `time.time_ns()`。

---

## 一句話總結

這部份把收到的封包按照通訊協議拆開來，檢驗有無符合規定。


---

## 一、struct.unpack 與格式字串

### 用法

```python
import struct

struct.unpack("<HB", raw)               # 剛好 calcsize 長度 → tuple
struct.unpack_from("<H", data, 20)      # 從位移 20 讀，data 只要「至少」夠長
struct.calcsize("<HBBIQB3s")            # 20，格式字串描述的位元組數
struct.pack("<i", -45000)               # 反方向：數字 → bytes
a, b = struct.unpack("<HB", raw)        # 直接拆進變數，個數要對上
```

**格式字串** = 位元組序前綴 + 欄位字元。

| 前綴 | 位元組序 | 對齊 |
|---|---|---|
| `<` | little-endian | 不補空隙 |
| `>` | big-endian | 不補空隙 |
| 省略（等同 `@`） | 本機 | 照本機 C 編譯器的規則補空隙 |

| 字元 | C 型別 | 大小 | 有號 |
|---|---|---:|---|
| `B` | `uint8_t` | 1 | 否 |
| `H` | `uint16_t` | 2 | 否 |
| `I` | `uint32_t` | 4 | 否 |
| `i` | `int32_t` | 4 | **是** |
| `Q` | `uint64_t` | 8 | 否 |
| `3s` | `uint8_t[3]`，讀出為 `bytes` | 3 | — |
| `3x` | 跳過 3 bytes，不產生值 | 3 | — |
| `6i` | 6 個 `int32_t`（等同 `iiiiii`） | 24 | 是 |

大寫無號、小寫有號。回傳值一律是 tuple，只有一個欄位也是：`(4660,)`。

| 函式 | 長度要求 | 適合 |
|---|---|---|
| `unpack(fmt, data)` | **剛好**等於 `calcsize(fmt)` | 先切好片再讀 |
| `unpack_from(fmt, data, offset)` | 從 `offset` 起**至少**夠長 | 在整包裡指定位移讀一段 |

兩者資料不夠長都拋 `struct.error`。

### 我的理解

少了<的話會變成用本機內建的方式，回傳值一律是tuple，所以最少也是 Ex:(1234,)

### 實驗與結果

> 環境：Python 3.13（Linux）。`struct` 的行為與平台無關，Windows 3.12 上應相同；自己重跑一次確認，有出入就改這裡。

**實驗 1：基本拆解**

```python
>>> raw = bytes([0x34, 0x12, 0xFF])
>>> struct.unpack("<HB", raw)
(4660, 255)                       # 0x1234、0xFF：low byte 在前
>>> struct.unpack("<H", b"\x34\x12")
(4660,)                           # 單一欄位也是 tuple
>>> a, = struct.unpack("<HB", raw)
ValueError: too many values to unpack (expected 1)
```

**實驗 2：`<` 與對齊**

```python
>>> struct.calcsize("BI")
8                                 # 本機模式在 B 後面補 3 bytes 讓 I 對齊
>>> struct.calcsize("<BI")
5
>>> struct.calcsize("HBBIQB3s")
20                                # 省略 < 也是 20
>>> struct.calcsize("<HBBIQB3s")
20
>>> struct.calcsize("<6i")
24
```

標頭省略 `<` 一樣是 20：規格把標頭排成自然對齊（§2.1「payload 起點 4-byte 對齊」），加上 x86 本來就是 little-endian，所以在本機測不出錯。

**實驗 3：拆 §2.3 的 NOP 範例標頭**

```python
>>> nop = bytes.fromhex("43 53 01 00 01 00 00 00 00 20 76 03 6D 25 06 00 00 00 00 00 50 A4")
>>> struct.unpack("<HBBIQB3s", nop[:20])
(21315, 1, 0, 1, 1730000000000000, 0, b'\x00\x00\x00')
>>> struct.unpack("<HBBIQB3x", nop[:20])
(21315, 1, 0, 1, 1730000000000000, 0)        # 3x 不產生值，少一個欄位
>>> hex(21315)
'0x5343'                                      # magic
>>> struct.unpack_from("<H", nop, 20)
(42064,)                                      # = 0xA450，§2.3 的 CRC
```

**實驗 4：長度要求**

```python
>>> struct.unpack("<HBBIQB3s", nop)          # 22 bytes 餵 20 bytes 的格式
struct.error: unpack requires a buffer of 20 bytes
>>> struct.unpack("<H", b"\x01\x02\x03")
struct.error: unpack requires a buffer of 2 bytes
>>> struct.unpack_from("<H", b"\x01\x02\x03")
(513,)
>>> struct.unpack_from("<B", b"\x01\x02\x03", 2)
(3,)
>>> struct.unpack_from("<H", b"\x01")
struct.error: unpack_from requires a buffer of at least 2 bytes for unpacking 2 bytes at offset 0 (actual buffer size is 1)
```

**實驗 5：有號與無號**

```python
>>> r = struct.pack("<i", -45000)
>>> r.hex(" ")
'38 50 ff ff'
>>> struct.unpack("<i", r)
(-45000,)
>>> struct.unpack("<I", r)
(4294922296,)                     # 同樣 4 bytes，型別由格式字串決定
>>> struct.unpack("<i", bytes(4)), struct.unpack("<I", bytes(4))
((0,), (0,))                      # 0 分不出有號無號 → 測試資料不能全是 0
```

### 踩過的坑

> 預先列出，實際踩到時補上當時的情境。

| 寫法 | 結果 | 原因 |
|---|---|---|
| 格式字串省略 `<` | 在本機**不報錯**，換格式或換平台才出事 | 本機模式；標頭剛好自然對齊、x86 剛好 little-endian（實驗 2） |
| 整包 46 bytes 直接 `unpack` 標頭格式 | `struct.error` | `unpack` 要求長度剛好相等（實驗 4） |
| 關節角度用 `I` | -45.000 度變成 4294922296 | 有號要用小寫 `i`（實驗 5） |
| `x = struct.unpack("<H", ...)` 後拿 `x` 去比較 | `(42064,) == 42064` 為 `False` | 回傳是 tuple，要 `x, = ...` 或 `[0]` |

---

## 二、切片與長度

### 用法

```python
d[i]          # 單一 byte → int；超出範圍拋 IndexError
d[a:b]        # 一段 → bytes；超出範圍不報錯，只是變短
d[-2:]        # 最後 2 bytes
d[:-2]        # 除了最後 2 bytes 以外
len(d)

bytes.fromhex("43 53 01")    # hex 字串 → bytes，空格忽略
bytearray(d)                 # 可變的副本，可以 b[0] = 0xFF
bytes(b)                     # 改完轉回 bytes
```

| 型別 | 可變 | C 對照 |
|---|---|---|
| `bytes` | 否 | `const uint8_t[]` |
| `bytearray` | 是 | `uint8_t[]` |

### 我的理解

對 22 bytes 的 data 取 data[275:277] 會少給，C 的 buf[275] 會直接讀到別人的記憶體。

### 實驗與結果

> 環境同第一節。

**實驗 6：切片與索引超出範圍**

```python
>>> d = bytes(22)
>>> d[275:277]
b''                               # 切片超出範圍：不報錯，給空的
>>> d[20:30]
b'\x00\x00'
>>> len(d[20:30])
2                                 # 要 10 個只給 2 個，不報錯
>>> d[275]
IndexError: index out of range    # 索引超出範圍才報錯
```

| | Python | C |
|---|---|---|
| `buf[275]`（索引） | `IndexError` | 安靜地讀到別人的記憶體 |
| `buf[275:277]`（範圍） | 安靜地少給 | 無對應語法；`memcpy` 一樣會越界 |

所以相信造假的 `payload_len` 去切 CRC，Python 不會越界，而是拿到長度不對的 bytes，接著 `unpack` 拋錯或 CRC 算錯範圍。這是 §2.5 第 1 項要排在 CRC 之前，在 Python 裡實際的壞法。

**實驗 7：取 CRC 的兩種切法**

```python
>>> nop[-2:]
b'P\xa4'                          # 0x50 是 ASCII 'P'，repr 會印成字元
>>> nop[-2:].hex(" ")
'50 a4'
>>> nop[:-2] == nop[:20]
True                              # payload_len = 0 時兩者是同一段
```

第 1 項確認 `len(d) == 20 + payload_len + 2` 之後，「CRC 前面的全部」與「最後 2 bytes 以外的全部」必然是同一段。

**實驗 8：bytes 不可改，bytearray 可以**

```python
>>> x = bytes.fromhex("01 02 03")
>>> x[0] = 0xFF
TypeError: 'bytes' object does not support item assignment
>>> b = bytearray(x)
>>> b[0] = 0xFF
>>> bytes(b).hex(" ")
'ff 02 03'
>>> nop[:21].hex(" ")             # 截短：少了最後一個 CRC byte
'43 53 01 00 01 00 00 00 00 20 76 03 6d 25 06 00 00 00 00 00 50'
```

**實驗 9：bytes 與 int 不能直接比**

```python
>>> b"\x50\xa4" == 0xA450
False                             # 不報錯，永遠 False
```

### 踩過的坑

> 預先列出，實際踩到時補上當時的情境。

| 寫法 | 結果 | 原因 |
|---|---|---|
| 用造假的 `payload_len` 切 CRC 位置 | 不報錯，拿到短的 bytes，下一步才爆或算錯 | 切片超出範圍不報錯（實驗 6） |
| 收到的 CRC 拿 bytes 去跟算出的 int 比 | 永遠 `False`，CRC 永遠「不符」 | 型別不同不會自動轉換（實驗 9） |
| 印 bytes 看到 `b'P\xa4'` 以為資料錯 | 資料其實是 `50 a4` | `repr` 把可印的 ASCII 印成字元；要看 hex 用 `.hex(" ")`（實驗 7） |
| 想改 NOP 範例的一個 byte | `TypeError` | `bytes` 不可變，先轉 `bytearray`（實驗 8） |

---

## 三、驗證順序（interface-spec §2.5）

### 我的理解


  1. 為什麼長度檢查要排在 CRC 之前？ 
  A:因為錯誤的長度會拿到一段長度不對的 bytes，到unpack那邊會出錯。
  2. 為什麼 payload_len 與 cmd_type 的比對只能排在 CRC 之後？CRC 為什麼擋不住？ 
  A: 因為CRC只能確保中間傳輸的過程沒有出錯，不保證一開始的內容沒有錯誤。
  3. 規則是「五項全過才重置 watchdog 並推進 seq 基準」。v1.4 曾放寬成「通過前三項就重置」，為什麼那樣會讓 §6.2 的死鎖從第 4 項回來？  
  A:因為當B的系統重啟，會讓seq從1開始跑，要一段時間才追得上原本的seq，v1.4 讓「通過前三項」就能重置 watchdog，所以 watchdog 永遠不逾時、基準永遠不清除。
  4. POSE 和急停期間的 JOINT 為什麼算「通過驗證」？它們被拒絕了，為什麼還重置 watchdog？
  A: 因為封包本身沒有問題，拒絕執行是在控制層拒絕。如果不重置watchdog，會讓系統以為B那邊斷線了。
  5. STALE 為什麼不重置 watchdog？拿掉這個例外會發生什麼事？
  A: STALE是死鎖時會收到的封包，需要靠它來讓watchdog逾時。拿掉的話，B 重啟後要等 seq 追上舊值才恢復，而且這段時間 log 裡沒有任何斷線紀錄。
  6. UNKNOWN_CMD 和 NOT_IMPLEMENTED 差在哪？為什麼不共用一個碼？
  A: 一邊是版本對不上，一邊是認得但是還沒有實作。

### 實驗與結果

> 環境：Windows、`lerobot` 環境（`conda activate lerobot` 後用 `python`，不用 `py`）。
> 準備：`from receiver import *`、`from sender_demo import build, joint_payload`、
> `nop = bytes.fromhex("43 53 01 00 01 00 00 00 00 20 76 03 6D 25 06 00 00 00 00 00 50 A4")`，
> `flip(i, v)` 把 `nop` 第 `i` 個 byte 改成 `v`（不給 `v` 則翻最低位元）。

**A. 單元驗證（直接餵 `parse`）**

| # | 送入的封包 | 預期 | 實際 |
|---|---|---|---|
| 1 | `crc16_ccitt(b"123456789")` | `0x29B1` | 符合 |
| 2 | §2.3 NOP 範例（22 bytes） | `ST_OK`，seq = 1，timestamp = 1730000000000000 | 符合 |
| 3 | NOP 翻 timestamp 的 1 bit（`flip(10)`） | `BAD_CRC`（4） | 符合 |
| 3b | NOP 翻 CRC 本身（`flip(-1)`） | `BAD_CRC`（4） | 符合 |
| 4a | NOP 只取前 21 bytes | `BAD_LENGTH`（7） | 符合 |
| 4b | NOP 只取前 10 bytes | `BAD_LENGTH`（7），不拋例外 | 符合 |
| 5 | NOP 的 `payload_len` 改成 `0xFF` | `BAD_LENGTH`（7，第 1 項），不拋例外 | 符合 |
| 6 | magic 寫成 `b"SC"` | `BAD_VERSION`（5），**不是 4**：第 2 項排在 CRC 前 | 符合 |
| 7 | `version = 0x02` | `BAD_VERSION`（5） | 符合 |
| 8 | `build(CMD_JOINT, 1, bytes(4))` | `BAD_LENGTH`（7，第 4 項）；CRC 正確，第 1–3 項都過 | 符合 |
| 9 | `build(0x42, 1)` | `UNKNOWN_CMD`（8） | 符合 |
| 10 | `build(CMD_POSE, 1, bytes(24))` | `ST_OK`：`NOT_IMPLEMENTED` 屬執行階段 | 符合 |
| 10b | JOINT，角度 `[1.5, -2.25, 3, -45, 5.001, -0.006]` | `joints = (1500, -2250, 3000, -45000, 5001, -6)` | 符合 |

**B. 端對端**

| # | 操作 | 預期 | 實際 |
|---|---|---|---|
| 11 | 終端機 1 `python receiver.py`、終端機 2 `python sender_demo.py` | 每行 `OK, cmd_type=JOINT`，seq 遞增，J5 = `5.001°`、J6 = `-0.006°` | 符合 |

**C. 失效行為（第 1 步依據的回歸測試）**

| # | 操作 | 預期 | 實際 |
|---|---|---|---|
| C1 | receiver 執行中，送 600 bytes | 印出 `recvfrom() OSError: [WinError 10040] ...`，不當掉（F-33） | 符合 |
| C2 | 緊接著送 5 bytes | 印出 `BAD_LENGTH`，證明 receiver 還活著 | 符合 |
| C3 | 無封包時按 Ctrl+C | 1 秒內印出「已停止」（F-34） | 符合 |

### 踩過的坑

---

## 四、例外的比對順序（F-48）

### 規則

**`except TimeoutError` 必須寫在 `except OSError` 之前。**

`TimeoutError` 是 `OSError` 的子類別。Python 由上往下比對 `except`，第一個符合的就執行、後面的不再比對。所以 `except OSError` 若寫在前面，逾時也會被它接走，`except TimeoutError` 永遠不會被執行。

```python
# 錯：逾時被當成封包錯誤處理
try:
    data, addr = sock.recvfrom(512)
except OSError:
    ...
except TimeoutError:    # 永遠到不了這裡
    continue

# 對：特定的在前，一般的在後
try:
    data, addr = sock.recvfrom(512)
except TimeoutError:
    continue
except OSError:
    ...
```

### 為什麼現在會碰到

第 1 步只接 `TimeoutError`。照 F-33，安全層要接住 `OSError`（`WinError 10040`，封包大於 bufsize），兩個 `except` 一出現在同一個 `try` 後面，順序就有意義了。

寫錯的後果不會報錯：每秒一次的逾時被當成「收到壞封包」處理，記錄與計數會灌水，而且程式看起來照常運作。

### 實驗與結果

> 環境：Python 3.13（Linux）。例外的類別階層與平台無關，Windows 3.12 上相同。

```python
>>> issubclass(TimeoutError, OSError)
True
>>> TimeoutError.__mro__
(<class 'TimeoutError'>, <class 'OSError'>, <class 'Exception'>, <class 'BaseException'>, <class 'object'>)
```

`__mro__` 是 Python 找方法與比對 `except` 時往上走的順序：`TimeoutError` 往上一層就是 `OSError`，所以 `except OSError` 會接住它。

### 我的理解

特定的在前才不會被後面的搶先觸發。

---

## Python ↔ C 對照

| Python | C | 說明 |
|---|---|---|
| `struct.unpack("<H", data[0:2])` | | |
| `data[275:277]`（超出範圍） | `buf[275]` | |
| `except` 由上往下比對，特定的在前 | `if / else if` 由上往下，範圍小的條件在前 | 先符合者勝 |

---

## 錯誤速查表

| 錯誤訊息 | 原因 | 怎麼修 |
|---|---|---|
| `struct.error: unpack requires a buffer of 20 bytes` | `unpack` 的輸入長度與格式不完全相等（太長也會錯） | 先切片，或改用 `unpack_from` |
| 逾時被當成錯誤處理（不報錯） | `except OSError` 寫在 `except TimeoutError` 之前（F-48） | `TimeoutError` 放前面 |

---

## 對應到專題的設計決策

- 因為 `TimeoutError` 是 `OSError` 的子類別，所以接收迴圈的 `except TimeoutError` 必須在 `except OSError` 之前（F-48）
- 因為 CRC 的涵蓋範圍由 `payload_len` 決定，所以長度檢查排在 CRC 之前（§2.5、F-47）
- 因為 `int()` 向零截斷，所以測試用的發送端換算角度用 `round()`（§7、F-46）

---

## 自我檢查

**1. 不加 `<` 的格式字串，在你的電腦上為什麼測不出錯？**
<details><summary>答案</summary>

</details>

**2. `JOINT` 封包帶 `payload_len = 4`、CRC 正確，會在 §2.5 第幾項被擋？為什麼 CRC 擋不住？**
<details><summary>答案</summary>

</details>

**3. 接收迴圈把 `except OSError` 寫在 `except TimeoutError` 前面，程式會當掉嗎？會發生什麼事？**
<details><summary>答案</summary>

</details>

**4. （自己出一題）**
<details><summary>答案</summary>

</details>
