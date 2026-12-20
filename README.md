# 小車碰撞偵測與多裝置警報 × DormBot

NYCU 物聯網課程（IoTtalk v1）期末專題，第 1 組和第 7 組合併。

TurtleBot3 小車撞到東西，IoTtalk 算出警報等級，現場的紅燈亮，宿舍的 LINE Bot 傳通知。
人在現場按大按鈕，或在 LINE 回「我來處理」，燈就熄。電費餘額太低時，同一盞燈會慢閃。

![接線圖](接線圖/IoTtalk接線圖_兩組合併後.png)

黑色是小車這邊，藍色是 DormBot，紅色是合併新增的三條線。

**第 7 組請看 [給第7組/說明_怎麼接.md](給第7組/說明_怎麼接.md)**，只需要 `dormlink.py` 和 `iot_device.py` 兩個檔案。

## 現在的狀態（2026-12-20）

- 小車、控制台、警報站：已經用真車在 class.iottalk.tw 上跑通。
- 和 DormBot 的三條線：`CarEvent`、`CarReply` 用模擬小車和 Bot 替身在 class.iottalk.tw 測過；`PowerLow` 只在電腦上模擬過。**都還沒接上真的 Bot**。
- `python test_all.py` 15 項通過。

## 在電腦上試（不需要車，不會傳 LINE）

```
pip install requests pillow
python test_all.py
```

Windows 可以直接雙擊 `啟動_電腦測試.cmd`。或開五個終端機：

```
python mock_iottalk.py                 # 假 IoTtalk，狀態頁 http://127.0.0.1:9999/tree
python control_desk.py --no-line       # 控制台，儀表板 http://127.0.0.1:8000/
python alarm_station.py --mock         # 警報站，燈亮了按 Enter = 按按鈕
python dormlink.py --fake-meter        # DormBot 替身，打「我來處理」或「餘額 80」
python sim_car.py --script demo        # 模擬小車，約 25 秒
```

接正式的 IoTtalk：每個程式加 `--server https://class.iottalk.tw`。

## 檔案

| 檔案 | 跑在哪 | 做什麼 |
|---|---|---|
| `wiring.py` | — | 所有裝置、連線、要貼到 IoTtalk GUI 的函式 |
| `burger_bridge.py`、`evidence.py` | 小車的樹莓派 | 讀 LiDAR、IMU、輪速、碰撞開關，送出感測結果；撞到時自己停車、拍照 |
| `control_desk.py`、`web/` | 筆電 | 收警報等級、開警報、儀表板 |
| `alarm_station.py` | 第二台樹莓派 | 紅燈和大按鈕 |
| `dormlink.py` | DormBot 那台 | 小車警報和 LINE Bot 之間的裝置 |
| `iot_device.py` | — | IoTtalk 裝置的小包裝，一個程式可以開多個裝置 |
| `sim_car.py`、`mock_iottalk.py`、`test_all.py` | 筆電 | 模擬小車、假 IoTtalk、自動測試 |
| `接線圖/` | — | IoTtalk 接線圖、樹莓派接腳圖 |
| `實車測試/` | 筆電 → 小車 | 錄影當天用的啟動檔和工具 |

`實車測試/` 裡的 `CAR_IP`、`STATION_IP`、`DESK_IP`、`STATION_USER`、`LAB_SUBNET` 是代號，要換成自己的位址和帳號才能跑。

## 警報等級

| 等級 | 意思 | 判斷 |
|---|---|---|
| 0 | 正常 | |
| 1 | 快撞了 | 正在前進，前方有東西太近 |
| 2 | 被擋住 | 叫它走、車沒有前進 |
| 3 | 疑似碰撞 | 車身突然震動 |
| 4 | 確定碰撞 | 車頭的開關被壓下 |

2 級以上才開警報。

## 在 IoTtalk GUI 上拉線

| 線 | 函式 |
|---|---|
| `Burger.Evidence-I` → `ControlDesk.Verdict-O` | IDF 函式 disabled；y1 = x1、y2 = x2、y3 = `GUI_ODF_LEVEL`、y4 = `GUI_ODF_FLAGS` |
| `ControlDesk.Alarm-I` → `AlarmStation.Light-O` | 不用 |
| `AlarmStation.Button-I` → `ControlDesk.Ack-O` | 不用 |
| `ControlDesk.CarEvent-I` → `DormLink.CarEvent-O` | 不用，四格照順序 x1–x4 |
| `DormLink.CarReply-I` → `ControlDesk.CarReply-O` | 不用，兩格照順序 x1–x2 |
| `DormMeter.Balance-I` → `AlarmStation.PowerLow-O` | `GUI_JOIN_POWER_LOW` |
| `LineBot.Msg-I` → `DormMeter.Query-O` | DormBot 原本的 |
| `DormMeter.Balance-I` → `LineBot.Msg-O` | DormBot 原本的 |

函式的內容都在 `wiring.py`。在課程伺服器上試出來的幾件事：

- GUI 的函式不能 `import`，而且一出錯，整個 Project 的資料都會停。
- IDF 那一欄的函式，回傳值只算一個值。要輸出四個數字，就在 ODF 的每一格各放一個函式。
- 程式結束時不要向伺服器取消註冊，不然 GUI 裡的裝置會被解除綁定。
- 每個裝置的身分存在 `.mac_*` 檔，刪掉就要在 GUI 重新綁定。
- 資料不通時先看 GUI 的裝置名稱：前面有四碼字首才是綁好的。沒有的話，程式開著時點一下名稱，左右兩邊都要點。

## 已知限制

- 控制台重開會忘記進行中的警報。
- 車速慢的時候，IMU 分不出撞擊和一般行駛，所以 3 級在實車上幾乎不會出現。
- 撞到有踢腳板的牆，開關可能壓不到，這時會是 2 級。
- 本機停車是蓋掉遙控指令，不是安全機制。

## 舊的專題

這個 repo 原本是「三校區逃脫」，完整內容在 [`escape-room` 分支](../../tree/escape-room)。
