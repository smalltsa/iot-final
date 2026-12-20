# AGENTS.md — 給 AI agent 和組員的交接

先讀 `README.md`（專題在做什麼、怎麼跑、GUI 怎麼拉線），再讀 `wiring.py`（所有裝置、資料格式、函式）。

## 規則

1. 這個 repo 是公開的。不要放密碼、LINE / ngrok token、`config.json`、`.mac_*`、學號、組員個資、內部 IP、車拍的照片。
2. 改程式之後跑 `python test_all.py`，全部通過才 push。
3. 要貼進 IoTtalk GUI 的函式寫成 `def run(*args)`，不 `import`、不存狀態、資料不對時不要出錯。
4. 資料格式改了，`wiring.py` 最上面的說明、`接線圖/make_iottalk.py`、`給第7組/說明_怎麼接.md` 要一起改。
5. 模擬小車（`sim_car.py`）和真車用同一個 IoTtalk 身分，不要同時開。

## 設計

- 小車只送感測結果（五個 0/1），等級由 IoTtalk 上的函式算，警報狀態只存在控制台。
- 停車在車上自己做，不等網路。
- 每筆警報有一個事件編號。LINE 認領要帶對編號才算，舊訊息關不掉新的警報。
- 照片直接從小車傳到控制台，不經過 IoTtalk。LINE token 和使用者 ID 只留在 DormBot。

## 還沒做

- `DormLink` 接上第 7 組真的 Bot，在 class.iottalk.tw 上一起測三條新的線。
- LINE 顯示撞車照片（需要公開的 https 圖片網址）。
