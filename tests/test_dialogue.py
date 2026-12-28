import unittest
from unittest.mock import patch

try:
    import httpx
    from fastapi import FastAPI
    from med_evidence import dialogue, credentials
except ImportError:
    httpx = None


@unittest.skipIf(httpx is None, "requires api extras")
class DialogueTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        app = FastAPI()
        dialogue.mount(app)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost",
            headers={"X-Med-Evidence": "local"}))
        self.body = dict(question="你好", provider="deepseek", history=[])
        self.key = "z" * 24
        self.enterContext(patch.object(credentials, "load", return_value=self.key))

    async def test_saved_secret_is_not_returned_and_chat_requires_exact_consent(self):
        sent = []

        async def fake(key, data, *, messages):
            self.assertEqual(key, self.key)
            sent.append(messages[-1]["content"])
            yield "你好！"

        with patch.object(dialogue.deepseek, "stream", fake):
            preview = await self.client.post("/assistant/chat/preview", json=self.body)
            self.assertTrue(preview.json()["configured"])
            self.assertNotIn(self.key, preview.text)
            body = dict(self.body, confirmation=preview.json()["confirmation"])
            for change in [dict(question="早上好"), dict(confirmation=""),
                           dict(history=[dict(question="人呢", answer="在")])]:
                response = await self.client.post("/assistant/chat", json={**body, **change})
                self.assertEqual(response.status_code, 409)
            self.assertFalse(sent)
            result = await self.client.post("/assistant/chat", json=body)
            self.assertEqual(result.json(), {"message": "你好！"})
            self.assertEqual(sent, ["你好"])

    async def test_no_saved_secret_for_other_origins_or_hosts(self):
        for headers in [{"Origin": "http://other.invalid"}, {"Host": "other.invalid"}]:
            r = await self.client.post("/assistant/chat/preview", json=self.body, headers=headers)
            self.assertFalse(r.json()["configured"])

    async def test_no_medical_chat_or_key_in_history(self):
        for q in ["甲状腺结节怎么判断", "sk-" + self.key]:
            r = await self.client.post("/assistant/chat/preview", json={**self.body, "question": q})
            self.assertEqual(r.status_code, 422)

    async def test_bounded_model_route(self):
        with patch.object(dialogue, "local", return_value="chat"):
            for q, intent in [("甲状腺超声", "answer"), ("谢谢", "chat")]:
                r = await self.client.post("/assistant/intent", json=dict(question=q, kind="none"))
                self.assertEqual(r.json()["intent"], intent)
        with patch.object(dialogue.vision, "_exchange", return_value={
                "choices": [{"finish_reason": "stop", "message": {"content": '{"choice":"measure"}'}}]}):
            r = await self.client.post("/assistant/intent", json=dict(question="帮帮我", kind="image"))
            self.assertEqual(r.status_code, 503)

