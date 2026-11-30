# 實驗記錄 — 學期第 13 週

**學期週次**：W13（11/30–12/06），依 `schedule.md` 總表編號
**本篇期間**：2026/11/30（一）–
**主題**：定量對照實驗（C-41、C-45）。實驗室場次排在 **12/03（四）**
**撰寫**：2026/11/30

> 本週尚未結束。

---

## 1. 進場前先在桌上消掉真機未知數（11/30）

`cadence.py` 從來沒對真機跑過。11/28 的 `probe_lerobot.py` 驗的是 API 長相，當時列出
三個「只能在真機上發現」的未知數：**COM port 名稱、兩端馬達 key 是否一致、溫度暫存器
讀不讀得到**。

其中兩個不必等真機——讀 LeRobot 原始碼就能定案。實驗室時間稀缺，能在桌上消掉的風險
不該帶進場。

### F-67　LeRobot 的連線路徑不寫 `Goal_Position`，而且結束時扭矩是開的

`Goal_Position` 在整個 LeRobot 裡只有兩處寫入：`so_follower.py` 的 `send_action()`
與 `so_leader.py` 的 `send_feedback()`。**`connect()` 路徑上一次都沒有。**

```
follower.connect()
  bus.connect() →（未校正時）calibrate() → cameras → configure()
                                                       └ with bus.torque_disabled():
                                                            configure_motors()、PID、夾爪保護
                                                         ← 離開時 enable_torque()
```

三個細節，每一個單獨看都不起眼，疊起來才是風險：

**一、`torque_disabled()` 不是「還原」，是「強制開啟」。** 本體是
`disable_torque() → yield → finally: enable_torque()`，**沒有記錄進入前的狀態**。
剛上電時扭矩本來就是關的，走完這段會變成開的。它的 docstring 寫
「The torque is enabled **again** on exit」，「again」在這個情境下是誤導——那不是恢復，
是狀態改變。只讀函式名稱、docstring 或呼叫端，三個地方都會讓人以為是「暫時關掉再恢復」。

**二、呼叫端看不出來。** `with self.bus.torque_disabled():` 這行讀起來是「這段區間扭矩
是關的」，眼睛就往下走了。真正會咬人的事發生在離開時，而那在呼叫端完全不可見。

**三、疊上 F-49 與 F-17 才看得出嚴重性。** `0x2A` 在 RAM，斷電即失；剛上電讀到 0
（F-49）。位置模式下只要扭矩是開的，韌體就會持續驅動 `0x38` 往 `0x2A` 靠。而出廠
Phase 的 BIT3 = 1，代表 `Goal_Velocity` = 0 **等於全速**（F-17），`configure_motors()`
又把 `Acceleration` 與 `Maximum_Acceleration` 都寫成 254。

所以若韌體不介入，`connect()` 一台剛上電的手臂 = 六軸同時全速衝向位置 0。
11/24 沒發生。推論與其缺口見 `verification-list.md` 的 V-29。

**leader 刻意不一樣**：`leader.configure()` 用的是單純的 `disable_torque()`，不是
context manager，收尾時扭矩是**關的**——它要能用手移動。同一個 bus 類別、兩種收尾，
不對稱是設計不是 bug。讀到不一致時第一反應通常是「有一邊寫錯了」，這裡不是。

### F-68　兩端馬達 key 完全一致，`.pos` 後綴是刻意的

`shoulder_pan`、`shoulder_lift`、`elbow_flex`、`wrist_flex`、`wrist_roll`、`gripper`
——leader 與 follower 相同。`get_action()` 回傳 `{motor}.pos` 形式的 key，
`send_action()` 用 `key.removesuffix(".pos")` 剝掉。

**「兩端 key 對不上會靜默錯位或 KeyError」這個風險不存在。** 後綴的用意是讓同一個
action 字典能混入其他語意的欄位（速度、力矩、夾爪開合度）；六軸純位置控制下加了又剝掉
看似多餘，但那是擴充性的代價。

### 剩下的未知數

**COM port 名稱**——插上去就知道，不是風險。

**溫度讀取**——暫存器名稱由 rustypot 定義，`lerobot` 這層沒有硬編，桌上查不到。
但 `cadence.py` 的 `temps()` 包在 `try` 裡且只警告一次，失敗不會中斷實驗。

---

## 2. 本週計畫

| 日 | 做什麼 |
|---|---|
| 11/30（一） | 本篇、`LeRobot-notes.md` 版本標記與兩處更正、V-29 第一階段結案 |
| 12/01（二） | **12/03 的進場操作順序清單**；`verify.py` 本機實跑 |
| 12/02（三） | 預留。清單寫完通常會冒出「這個要先確認」 |
| **12/03（四）** | **實驗室場次**：四個物理條件 × 180 秒、重試對照（C-45）、`0x07` 可逆實驗（V-01）、V-33、V-29 第二階段 |
| 12/04–06 | 畫圖、判讀、寫進本篇 |

進場清單的第一條原則：**先用條件 A 跑 10 秒確認整條鏈通，再開始 180 秒的正式量測。**
先跑滿 12 分鐘才發現欄位寫錯，那堂課就沒了。

---

## 附：本週編號

**F-67**　LeRobot 連線路徑不寫 `Goal_Position`，`configure()` 收尾時強制開扭矩（§1）
**F-68**　兩端馬達 key 一致，`.pos` 後綴為擴充性保留（§1）

V-29 狀態更新為 ◐（第 1 階段完成），見 `verification-list.md`。
