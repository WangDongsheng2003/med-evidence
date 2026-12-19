import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pymupdf

from med_evidence import library
from med_evidence.hybrid import HybridSearch
from med_evidence.vectors import VectorSearch

try:
    import httpx
    from med_evidence.api import create_app
    from med_evidence.catalog import Catalog
except ImportError:
    httpx = None


def pdf(text):
    with pymupdf.open() as doc:
        page = doc.new_page()
        if text:
            page.insert_text((45, 40), text)
        return doc.tobytes()


class Encoder:
    key = "test"

    def encode(self, text):
        return [1, 1 if "alpha" in text else 0]


@unittest.skipIf(httpx is None, "requires api and test extras")
class CatalogTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.folder = root / "input"
        self.folder.mkdir()
        self.db = root / "test.db"
        library.sync(self.db, self.folder, reading_order="native")
        self.encoder = Encoder()
        self.catalog = Catalog(self.db, self.folder, encoder=self.encoder)
        self.app = create_app(self.db, root / "missing", catalog=self.catalog)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://localhost",
            headers={"X-Med-Evidence": "local"}))

    async def upload(self, name, data, group="A"):
        meta = json.dumps(dict(title=name, collection=group))
        return await self.client.post("/documents", files={"file": (name, data)}, data={"metadata": meta})

    async def test_upload_metadata_duplicate_and_pages(self):
        data = pdf("alpha one")
        response = await self.upload("test.pdf", data)
        self.assertEqual(response.status_code, 201, response.text)
        key = response.json()["id"]
        self.assertEqual(response.json()["encoded"], 1)
        self.assertEqual((await self.upload("copy.pdf", data)).status_code, 409)
        self.assertEqual((await self.upload("test.pdf", pdf("beta"))).status_code, 409)
        route = "/documents/" + key
        result = (await self.client.get(route + "/chunks?page=1")).json()
        self.assertIn("alpha", result["chunks"][0]["text"])
        self.assertEqual((await self.client.get(route + "/chunks?page=2")).json()["total"], 0)
        self.assertEqual((await self.client.patch(route, json={"title": "changed", "year": 2023})).status_code, 200)
        doc, = Catalog(self.db, self.folder).listing()["documents"]
        self.assertEqual((doc["title"], doc["year"], doc["vectors"]), ("changed", 2023, 1))

    async def test_replacement_and_archive(self):
        first = pdf("alpha")
        key = (await self.upload("one.pdf", first)).json()["id"]
        result = await self.client.put("/documents/" + key, files={"file": ("two.pdf", pdf("beta"))})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(library.query(self.db, "alpha")["hits"], [])
        self.assertEqual(library.query(self.db, "beta")["hits"][0]["sources"], ["one.pdf"])
        self.assertEqual((await self.client.delete("/documents/" + key)).status_code, 404)
        new = result.json()["id"]
        self.assertEqual((await self.client.delete("/documents/" + new)).status_code, 200)
        self.assertIn(first, [p.read_bytes() for p in (self.folder / ".versions").glob("*/one.pdf")])
        self.assertEqual(library.sync(self.db, self.folder)["files"], 0)
        with library._snapshot(self.db) as db:
            for table in ["catalog", "embeddings", "chunks", "passages"]:
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

    async def test_failed_updates_preserve_original(self):
        old = pdf("alpha")
        key = (await self.upload("one.pdf", old)).json()["id"]
        route = "/documents/" + key
        for target, error in (("med_evidence.catalog.embed_snapshot", ValueError()),
                              ("med_evidence.catalog.os.link", OSError())):
            with patch(target, side_effect=error):
                r = await self.client.put(route, files={"file": ("replacement.pdf", pdf("beta"))})
                self.assertEqual(r.status_code, 503)
            self.assertEqual((self.folder / "one.pdf").read_bytes(), old)
            self.assertEqual(self.catalog.listing()["documents"][0]["id"], key)
            self.assertEqual(library.query(self.db, "beta")["hits"], [])
        (self.folder / "one.pdf").write_bytes(pdf("external"))
        self.assertEqual((await self.client.delete(route)).status_code, 409)

    async def test_reject_bad_inputs_and_foreign_origin(self):
        for name, raw in [("bad.pdf", b"no"), ("empty.pdf", pdf("")), ("bad.txt", pdf("a")),
                          ("../escape.pdf", pdf("alpha")), ("CON.pdf", pdf("beta"))]:
            with self.subTest(name=name):
                self.assertEqual((await self.upload(name, raw)).status_code, 422)
        self.assertEqual(self.catalog.listing()["documents"], [])
        for headers in [{"Origin": "https://invalid.example"}, {"X-Med-Evidence": ""}]:
            self.assertEqual((await self.client.delete("/documents/unknown", headers=headers)).status_code, 403)
        with self.assertRaises(ValueError):
            Catalog(self.db, self.folder.parent)

    async def test_scope_before_top_k_for_all_retrievers(self):
        await self.upload("best.pdf", pdf("alpha alpha alpha"))
        other = (await self.upload("other.pdf", pdf("alpha more less common words"), "B")).json()["id"]
        vector = VectorSearch(self.encoder)
        for search in [None, vector, HybridSearch(vector, 1)]:
            if search:
                self.app = create_app(self.db, Path("unused"), search=search, catalog=self.catalog)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://localhost") as c:
                for scope in [dict(source=other), dict(collection="B")]:
                    result = await c.post("/search", json=dict(question="alpha", k=1, **scope))
                    self.assertEqual(result.json()["hits"][0]["sources"], ["other.pdf"])
                result = await c.post("/search", json=dict(question="alpha", source=other, collection="A"))
                self.assertEqual(result.json()["hits"], [])
