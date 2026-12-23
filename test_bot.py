"""以假的 Telegram 連線跑完整流程：python -m unittest"""
import json
import unittest

from telegram import Update
from telegram.ext import Application
from telegram.request import BaseRequest

import bot
from guideline import FIELD_GUIDE
from tickets import FIELDS, Store, code_in, parse

USER = {"id": 7, "is_bot": False, "first_name": "Amy"}
ME = {"id": 1, "is_bot": True, "first_name": "Oncall", "username": "oncall_bot"}


class FakeTelegram(BaseRequest):
    read_timeout = 1

    def __init__(self):
        self.calls = []

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    async def do_request(self, url, method, request_data=None, **kwargs):
        name = url.rsplit("/", 1)[1]
        params = request_data.parameters if request_data else {}
        if name == "getMe":
            result = ME
        else:
            self.calls.append((name, params))
            result = True
            if name in ("sendMessage", "editMessageText"):
                result = {"message_id": 99, "date": 0, "text": "x",
                          "chat": {"id": params["chat_id"], "type": "group"}}
        return 200, json.dumps({"ok": True, "result": result}).encode()


class FlowTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tg = FakeTelegram()
        self.app = Application.builder().token("1:x").request(self.tg).build()
        self.store = Store(":memory:")
        bot.register(self.app, self.store)
        await self.app.initialize()
        self.addAsyncCleanup(self.app.shutdown)

    async def feed(self, **body):
        self.tg.calls.clear()
        update = Update.de_json({"update_id": 1, **body}, self.app.bot)
        await self.app.process_update(update)
        return list(self.tg.calls)

    def message(self, text=None, chat=-5, **extra):
        body = {"message_id": 2, "date": 0, "from": USER,
                "chat": {"id": chat, "type": "group", "title": "g"}, **extra}
        if text is not None:
            body["text"] = text
            if text.startswith("/"):
                body["entities"] = [{"type": "bot_command", "offset": 0,
                                     "length": len(text.split()[0])}]
        return body

    async def say(self, text, **extra):
        return await self.feed(message=self.message(text, **extra))

    async def press(self, data, chat=-5):
        return await self.feed(callback_query={
            "id": "1", "from": USER, "chat_instance": "1", "data": data,
            "message": self.message("x", chat)})

    async def open(self):
        calls = await self.say("我要開單")
        self.assertEqual(len(calls), 1)
        return code_in(calls[0][1]["text"]), calls[0][1]

    async def test_full_flow(self):
        code, sent = await self.open()
        self.assertIn("目前狀態：🔴 Pending", sent["text"])
        self.assertIn(f"Processing:{code}", str(sent["reply_markup"]))
        self.assertIn("primary", str(sent["reply_markup"]))

        # 原樣送回狀態列時不應出現狀態提醒
        calls = await self.say(f"單號：{code}\n發生時間：10:00\n目前狀態：🔴 Pending")
        self.assertNotIn("狀態不會隨表單變更", calls[0][1]["text"])

        calls = await self.say(
            f"【On-call Incident Report】\n單號：{code}\n發生時間：10:01\n"
            "問題描述：DB <掛了>\n第二行\n支援人員：\n目前狀態：Closed")
        self.assertIn("DB &lt;掛了&gt;\n第二行", calls[0][1]["text"])
        self.assertIn("狀態不會隨表單變更", calls[0][1]["text"])
        self.assertEqual(self.store.get(-5, code)["status"], "Pending")

        calls = await self.press(f"Processing:{code}")
        self.assertEqual([c[0] for c in calls],
                         ["answerCallbackQuery", "editMessageText", "sendMessage"])
        self.assertIn(f"Closed:{code}", str(calls[1][1]["reply_markup"]))
        self.assertIn("Amy", calls[2][1]["text"])

        # 重複按舊按鈕不會倒退或重複通知
        calls = await self.press(f"Processing:{code}")
        self.assertNotIn("sendMessage", [c[0] for c in calls])

        calls = await self.press(f"Closed:{code}")
        self.assertIn("目前狀態：🟢 Closed", calls[1][1]["text"])
        self.assertNotIn("reply_markup", calls[1][1])

    async def test_cannot_skip_processing(self):
        code, _ = await self.open()
        await self.press(f"Closed:{code}")
        self.assertEqual(self.store.get(-5, code)["status"], "Pending")

    async def test_partial_reply_keeps_other_fields(self):
        code, sent = await self.open()
        original = self.message(f"單號：{code}")
        await self.say("發生時間: 10:02", reply_to_message=original)
        await self.say("處理方式：重啟，同 INC-20200101-AAAA", reply_to_message=original)
        fields = self.store.get(-5, code)["fields"]
        self.assertEqual(fields["發生時間"], "10:02")
        self.assertIn("重啟", fields["處理方式"])

    async def test_edited_form_updates_but_edited_trigger_does_not_open(self):
        code, _ = await self.open()
        await self.feed(edited_message=self.message(f"單號：{code}\n發生時間：10:03"))
        self.assertEqual(self.store.get(-5, code)["fields"]["發生時間"], "10:03")
        self.assertEqual(await self.feed(edited_message=self.message("我要開單")), [])

    async def test_other_chat_has_no_access(self):
        code, _ = await self.open()
        calls = await self.say(f"/show {code}", chat=-6)
        self.assertIn("找不到", calls[0][1]["text"])
        await self.press(f"Processing:{code}", chat=-6)
        self.assertEqual(self.store.get(-5, code)["status"], "Pending")

    async def test_show_ignores_case(self):
        code, _ = await self.open()
        calls = await self.say(f"/show {code.lower()}")
        self.assertIn(f"單號：{code}", calls[0][1]["text"])

    async def test_too_long_is_rejected(self):
        code, _ = await self.open()
        calls = await self.say(f"單號：{code}\n問題描述：" + "字" * 3900)
        self.assertIn("過長", calls[0][1]["text"])
        self.assertEqual(self.store.get(-5, code)["fields"]["問題描述"], "")

    async def test_ordinary_chat_is_ignored(self):
        self.assertEqual(await self.say("午餐吃什麼"), [])

    async def test_guideline(self):
        calls = await self.say("/guideline")
        self.assertIn("群組用途", calls[0][1]["text"])
        self.assertLess(len(calls[0][1]["text"]), 4096)
        self.assertEqual([row[0] for row in FIELD_GUIDE], FIELDS)

    async def test_group_migration(self):
        code, _ = await self.open()
        await self.feed(message=self.message(migrate_to_chat_id=-100))
        self.assertIsNotNone(self.store.get(-100, code))

    def test_parse_blank(self):
        self.assertEqual(parse("回應時間：\n發生時間：10:30"),
                         {"回應時間": "", "發生時間": "10:30"})


if __name__ == "__main__":
    unittest.main()
