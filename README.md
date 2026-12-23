# Oncall

Telegram On-call 開單機器人。

## 使用流程

1. 輸入「我要開單」（或 `/new`），機器人回傳表單與唯一單號（如 `INC-20260101-AB23`），狀態為 `Pending`。
2. 複製表單填寫，**回覆**機器人的訊息送出。可分多次填寫，空白欄位不會覆蓋已填內容。
3. 按「改為 Processing」開始處理。
4. 處理完畢按「改為 Closed」結案。

`/show 單號` 可隨時查詢單據並變更狀態。單據只能在開單的聊天室內查看與操作，該聊天室的成員都可以操作。

`/guideline` 顯示群組用途與欄位說明，內容在 `guideline.py`。

## 安裝

1. 在 Telegram 找 [@BotFather](https://t.me/BotFather)，用 `/newbot` 建立機器人並取得 token。
2. 要在群組使用時，先對 BotFather 下 `/setprivacy` 並選 **Disable**，再把機器人加入群組（已在群組內則需移除後重新加入）。否則機器人收不到「我要開單」這類一般訊息，只能用 `/new`。
3. 啟動：

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env   # 填入 token
set -a; source .env; set +a
.venv/bin/python bot.py
```

程式需持續執行才會回應，同一個 token 只能同時跑一份。資料存在 `oncall.db`，請自行備份。

## 測試

```sh
.venv/bin/python -m unittest
```
