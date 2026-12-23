"""單據的格式、解析與儲存（不依賴 Telegram）。"""
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

TITLE = "【On-call Incident Report】"
CODE_LABEL = "單號"
STATUS_LABEL = "目前狀態"
FIELDS = [
    "發生時間",
    "回應時間",
    "問題描述",
    "支援人員",
    "問題原因",
    "處理方式",
    "恢復時間",
    "後續改善事項",
    "後續負責人",
]

PENDING, PROCESSING, CLOSED = "Pending", "Processing", "Closed"
STATUS_ICON = {PENDING: "🔴", PROCESSING: "🔵", CLOSED: "🟢"}
NEXT_STATUS = {PENDING: PROCESSING, PROCESSING: CLOSED}

TZ = timezone(timedelta(hours=8))
# 去掉容易看錯的 0/O、1/I/L
CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODE_RE = re.compile(r"INC-\d{8}-[A-Z0-9]{4}", re.IGNORECASE)
LINE_RE = re.compile(
    r"^\s*(%s)\s*[：:]\s*(.*)$" % "|".join([CODE_LABEL, *FIELDS, STATUS_LABEL])
)


def new_code():
    suffix = "".join(secrets.choice(CODE_ALPHABET) for _ in range(4))
    return f"INC-{datetime.now(TZ):%Y%m%d}-{suffix}"


def render(ticket):
    lines = [TITLE, f"{CODE_LABEL}：{ticket['code']}"]
    lines += [f"{name}：{ticket['fields'].get(name, '')}" for name in FIELDS]
    lines.append(f"{STATUS_LABEL}：{STATUS_ICON[ticket['status']]} {ticket['status']}")
    return "\n".join(lines)


def parse(text):
    """把表單文字轉成 {欄位: 內容}。沒有標籤的行視為上一個欄位的延續。"""
    values, current = {}, None
    for line in text.splitlines():
        match = LINE_RE.match(line)
        if match:
            current = match.group(1)
            values[current] = match.group(2)
        elif current:
            values[current] += "\n" + line
    return {name: value.strip() for name, value in values.items()}


def code_in(text):
    """只認「單號：」那一行，避免誤抓內文提到的其他單號。"""
    match = CODE_RE.search(parse(text or "").get(CODE_LABEL, ""))
    return match.group(0).upper() if match else None


class Store:
    """所有查詢都限定 chat_id，其他聊天室即使知道單號也無法存取。"""

    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        columns = ", ".join(f'"{name}" TEXT NOT NULL DEFAULT \'\'' for name in FIELDS)
        with self.db:
            self.db.execute(
                f"""CREATE TABLE IF NOT EXISTS tickets (
                    code TEXT PRIMARY KEY,
                    chat_id INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    {columns})"""
            )

    def create(self, chat_id, created_by):
        while True:
            code = new_code()
            try:
                with self.db:
                    self.db.execute(
                        "INSERT INTO tickets (code, chat_id, status, created_by, created_at)"
                        " VALUES (?, ?, ?, ?, ?)",
                        (code, chat_id, PENDING, created_by,
                         datetime.now(TZ).isoformat(timespec="seconds")),
                    )
            except sqlite3.IntegrityError:
                continue  # 單號重複，重新產生
            return self.get(chat_id, code)

    def get(self, chat_id, code):
        row = self.db.execute(
            "SELECT * FROM tickets WHERE code = ? AND chat_id = ?", (code, chat_id)
        ).fetchone()
        if row is None:
            return None
        return {
            "code": row["code"],
            "status": row["status"],
            "fields": {name: row[name] for name in FIELDS},
        }

    def update_fields(self, chat_id, code, fields):
        names = [name for name in FIELDS if name in fields]
        assignments = ", ".join(f'"{name}" = ?' for name in names)
        with self.db:
            self.db.execute(
                f"UPDATE tickets SET {assignments} WHERE code = ? AND chat_id = ?",
                [*(fields[name] for name in names), code, chat_id],
            )

    def advance(self, chat_id, code, target):
        """依 Pending → Processing → Closed 前進一步；不符合順序時回傳 False。"""
        source = next((s for s, t in NEXT_STATUS.items() if t == target), None)
        with self.db:
            cursor = self.db.execute(
                "UPDATE tickets SET status = ? WHERE code = ? AND chat_id = ? AND status = ?",
                (target, code, chat_id, source),
            )
        return cursor.rowcount == 1

    def move_chat(self, old_id, new_id):
        with self.db:
            self.db.execute(
                "UPDATE tickets SET chat_id = ? WHERE chat_id = ?", (new_id, old_id)
            )
