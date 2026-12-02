# 暫存器快照

真機的唯讀記錄。**取得的時機決定了一份快照能跟哪一份比對**，這是本檔存在的主要理由。

擷取工具：`tools/snapshot.py`（唯讀，兩道防線：組包只允許 `0x01`/`0x02`，送出前再檢查）。

---

## 檔案

| 檔案 | 取於 | 電源狀態 |
|---|---|---|
| `20261119_193036_leader-preassembly.json` | setup-motors 之後、機構組裝與 calibrate **之前** | 出廠值 |
| `20261119_193607_follower-preassembly.json` | 同上 | 出廠值 |
| `20261124_164904_follower-postcal.json` | calibrate 之後 | **斷電重開過** |
| `20261124_164939_follower-gripper-closed.json` | 夾爪閉合 | 同上 |
| `20261124_165049_follower-gripper-open.json` | 夾爪全開 | 同上 |
| `20261124_171021_leader-postcal.json` | calibrate 之後 | **未斷電** |
| `20261124_173224_follower-postteleop.json` | 688 秒 teleoperate 之後 | 未斷電 |

`calibration/` 是 LeRobot 寫出的校正檔（`range_min` / `range_max` / `homing_offset`），
不是暫存器快照。`fd/` 是飛特官方除錯軟體的截圖，`screens/` 是終端機截圖。

---

## ⚠ 兩份 11/24 的 post-cal 快照不能直接對比（F-55）

`leader-postcal` 取於 **calibrate 之後、尚未斷電之前**（Lock = 0、`0x29` = 254），
`follower-postcal` 則是**斷電重開後**取的。

所以兩者的差異**可能來自型號，也可能只是來自「有沒有斷電過」**，分不出來。
要比對型號差異，必須在相同的電源狀態下重取。

把這兩份並排看就會得出錯的結論，而且不會有任何徵兆——這就是為什麼它寫在資料旁邊，
不只寫在 lab log 裡。

---

## 組裝前快照只有一次機會（C-31）

時機是 **`setup-motors` 完成後、機構組裝與 calibrate 之前**。

`setup-motors` 只寫 ID（`0x05`）與鮑率（`0x06`），兩者出廠值已知。真正改寫其他暫存器
的是 calibrate（寫 homing offset 與角度限制），而之後每次 `connect()` 都會執行
`configure()`，寫入 Operating_Mode、PID，並把 `0x07` 改為 0、清掉 Phase 的 BIT4。

**過了這一步，出廠值就再也讀不到。** 12 顆全數取得於 11/19，並經 F-42 驗證等同出廠狀態。

---

## 從這批資料得到的發現

| | |
|---|---|
| F-36 | `0x07` 出廠即為 0，不是規格書的 250 |
| F-38 | Phase（`0x12`）依減速比不同；型號碼無法區分減速比 |
| F-40 | follower 出廠 homing offset 為 85，leader 為 0 |
| F-43 | 上電時 Lock（`0x37`）為 1，與原廠表不符 |
| F-44 | 出廠暫存器依型號分兩大族 |
| F-51 | C001 可由 Phase=12、`0x0E`=80、`0x18`=16 辨識；分不出的是 C044 與 C046 |
| F-53 | calibrate 把 Phase 從 92 改成 76（BIT4 被清掉） |
| F-54 | leader 的 gripper 被設成扭矩 500，是刻意的力回饋 |
| F-55 | 見上方 |
| F-56 | calibrate 之後 `Goal_Position` 仍為 0 |
| F-60 | `0x43–0x44` 在扭矩關閉時是位置的複本 |
| F-62 | LeRobot 斷線後 Lock 留在 0，直到下次斷電 |
| F-63 | 熱沒有問題 |
| F-72 | 夾爪 `range_min` = 2047 是校正程序的必然結果（見 `calibration/`） |

完整定義見 `docs/findings.md`。
