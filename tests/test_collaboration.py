from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

try:
    import httpx
    from fastapi import FastAPI
    from med_evidence import collaboration, library
except ImportError:
    httpx = None


@unittest.skipIf(httpx is None, "requires api extras")
class CollaborationTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        app = FastAPI()
        db = Path(self.enterContext(tempfile.TemporaryDirectory())) / "example.db"
        library.sync(db, Path("examples"))
        collaboration.mount(app, db)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost",
            headers={"X-Med-Evidence": "local"}))
        with library._snapshot(db) as conn:
            ref, page, snippet = conn.execute("select ref,page,text from chunks limit 1").fetchone()
        self.body = dict(kind="document", question="核对面积", findings=[
            dict(tool="passages", text="独立观察记录")], references=[
                dict(evidence_id=ref, page=page, snippet=snippet[:160])])

    async def post(self):
        return await self.client.post("/assistant/review", json=self.body)

    async def test_first_pass_isolation_and_reciprocal_check(self):
        with patch.object(collaboration.dialogue, "local",
                          side_effect=["0", "0", "related", "weak"]) as choose:
            reply = (await self.post()).json()
        self.assertEqual(reply["relevance"], "weak")
        prompts = [call.args[0][1]["content"] for call in choose.call_args_list]
        self.assertNotIn("候选原文", prompts[0])
        self.assertNotIn("独立观察记录", prompts[1])
        self.assertEqual(prompts[2], prompts[3])
        self.assertIn("独立观察记录", prompts[2])
        self.assertIn("背景原文", prompts[2])
        self.assertNotIn("related", prompts[3])

    async def test_box_reading_review_is_image_only(self):
        self.body.update(kind="image", findings=[dict(tool="box_measure", text="面积 100 px²")])
        with patch.object(collaboration.dialogue, "local", side_effect=["0", "0", "related", "relevant"]):
            self.assertEqual((await self.post()).json()["state"], "reviewed")
        self.body["kind"] = "document"
        self.assertEqual((await self.post()).status_code, 422)

    async def test_stale_references_and_disallowed_tool(self):
        with patch.object(collaboration.dialogue, "local") as choose:
            self.body["references"][0]["page"] += 1
            self.assertEqual((await self.post()).json(), {"state": "stale"})
            self.body["findings"][0]["tool"] = "measure"
            self.assertEqual((await self.post()).status_code, 422)
            choose.assert_not_called()

    async def test_out_of_scope_choice_and_early_stop(self):
        with patch.object(collaboration.dialogue, "local", return_value="77"):
            self.assertEqual((await self.post()).status_code, 503)
        with patch.object(collaboration.dialogue, "local", side_effect=["0", "none"]) as choose:
            self.assertEqual((await self.post()).json()["state"], "unrelated")
            self.assertEqual(choose.call_count, 2)

