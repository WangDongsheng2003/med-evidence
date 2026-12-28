import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pymupdf

try:
    import httpx
    from fastapi import FastAPI
    from med_evidence import case_archive, casebook, library, mdt
except ImportError:
    mdt = None

SAVE="/assistant/mdt/archive"
RESTORE="/assistant/mdt/restore"


@unittest.skipIf(mdt is None,"requires api extras")
class TestCaseArchive(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.db=self.folder/"records.db"
        self.key=self.folder/"records.db.case-key"
        self.pdf=self.folder/"01_Research_notes.pdf"
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((40,50),"Synthetic reference notes. Study methods.")
            pdf.save(self.pdf)
        library.sync(self.db,self.folder)
        self.body=dict(question="请核对标本号",team=["clinical","pathology","qc"],
                       reference_query="synthetic reference", sources=[
            dict(role="clinical",tool="document",item=1,text="取材日期 2026-01-01。标本号 S01。"),
            dict(role="pathology",tool="note",text="接收日期 2026-01-02。标本号 S02。")])

    def client(self, app=None):
        if app is None:
            app=FastAPI()
            mdt.mount(app,db=self.db)
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://localhost",
                                 headers={"X-Med-Evidence":"local"})

    async def run_case(self,client,body):
        with patch.object(mdt.assistant,"schedule",side_effect=ValueError),patch.object(
                mdt,"runtime",return_value=None),patch.object(
                mdt,"local_choice",side_effect=lambda p,d,c:c[0]):
            result=await client.post("/assistant/mdt",json=body)
        self.assertEqual(result.status_code,200)
        return json.loads(result.text.splitlines()[-1])["result"]

    async def test_scope_persists_across_followup_revision_and_restore(self):
        from contextlib import closing
        import sqlite3
        digest=library.documents(self.db)["files"][0]["sha256"]
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("CREATE TABLE catalog(hash TEXT, metadata TEXT)")
            db.execute("INSERT INTO catalog VALUES (?,?)",(digest,json.dumps(dict(collection="sample"))))
        scope=dict(collection="sample",source=digest)
        async with self.client() as client:
            case=await self.run_case(client,dict(self.body,reference_scope=scope))
            self.assertEqual(case["reference_scope"],scope)
            self.assertEqual(len(case["literature"]["items"]),1)
            record=(await client.post(SAVE,json={"snapshot":case["snapshot"]})).json()
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute("UPDATE catalog SET metadata=?", (json.dumps(dict(collection="other")),))
            other=await self.run_case(client,dict(self.body,revision_of=case["snapshot"]))
            self.assertTrue(other["literature"]["invalid_scope"])
            self.assertEqual(other["literature"]["items"],[])
            restored=(await client.post(RESTORE,json=record)).json()["result"]
            self.assertTrue(restored["literature"]["items"][0]["stale"])
            query=dict(question="请再查一下超声指南",snapshot=restored["snapshot"])
            answer=(await client.post("/assistant/mdt/follow",json=query)).json()
            self.assertIn("范围已失效",str(answer))
            self.assertEqual(answer["papers"],[])
            invalid=await client.post("/assistant/mdt/follow",json=dict(query,reference_scope={}))
            self.assertEqual(invalid.status_code,422)

    async def test_restart_preserves_gate_evidence_and_lineage(self):
        async with self.client() as client:
            first=await self.run_case(client,self.body)
            self.assertTrue(first["blocked"])
            self.assertNotIn("_resume",first)
            self.assertFalse(self.key.exists())
            self.assertEqual(first["literature"]["items"][0]["title"],"Research notes")
            self.assertNotIn("Synthetic reference",first["report"])
            self.assertTrue(all(e["id"].startswith("E") for e in first["evidence"]))
            record=await client.post(SAVE,json={"snapshot":first["snapshot"]})
            self.assertEqual(record.headers["cache-control"],"no-store")
            self.assertEqual(len(self.key.read_bytes()),32)
            record=record.json()
            self.assertNotIn(first["snapshot"],record["payload"])

        self.pdf.unlink()
        library.sync(self.db,self.folder)
        async with self.client() as client:
            expired=await client.post(SAVE,json={"snapshot":first["snapshot"]})
            self.assertEqual(expired.status_code,410)
            response=await client.post(RESTORE,json=record)
            self.assertEqual(response.status_code,200)
            restored=response.json()["result"]
            self.assertTrue(restored["literature"]["items"][0]["stale"])
            self.assertTrue(restored["blocked"])
            self.assertNotEqual(first["snapshot"],restored["snapshot"])
            self.assertEqual(first["case"],restored["case"])
            self.assertEqual(response.json()["inputs"]["sources"][0]["item"],1)
            pdf=await client.post("/assistant/mdt/pdf",json=dict(snapshot=restored["snapshot"],verified=True))
            self.assertEqual(pdf.status_code,409)
            self.body["sources"][1]["text"]="接收日期 2026-01-02。标本号 S01。"
            second=await self.run_case(client,dict(self.body,revision_of=restored["snapshot"]))
            self.assertFalse(second["blocked"])
            self.assertEqual(second["case"]["number"],first["case"]["number"])
            self.assertEqual(second["case"]["parent"],first["room"])
            self.assertEqual(second["case"]["revision"],2)
            self.assertEqual(second["literature"]["items"],[])

    async def test_tampered_records_missing_key_and_local_header(self):
        async with self.client() as client:
            first=await self.run_case(client,self.body)
            param={"snapshot":first["snapshot"]}
            self.assertEqual((await client.post(SAVE,json=dict(param,blocked=False))).status_code,422)
            record=(await client.post(SAVE,json=param)).json()
            modified=dict(record,payload=record["payload"].replace('"blocked":true','"blocked":false'))
            self.assertNotEqual(modified,record)
            self.assertEqual((await client.post(RESTORE,json=modified)).status_code,409)
            self.key.unlink()
            self.assertEqual((await client.post(RESTORE,json=record)).status_code,409)
            self.assertFalse(self.key.exists())
            client.headers.clear()
            self.assertIn((await client.post(SAVE,json=param)).status_code,[403,422])
            self.assertFalse(self.key.exists())

    async def test_strips_images_and_preserves_text_only(self):
        app=FastAPI()
        store=casebook.Snapshots()
        case_archive.mount(app,store,self.db)
        source=dict(tool="vision",role="pathology",figure="f"*64,text="模拟图像观察")
        body=mdt.Consultation(**dict(self.body,sources=[*self.body["sources"],source]))
        data=dict(_resume=case_archive.resume_inputs(body),figures={"E3.1":source["figure"]},
                  readings=[dict(preview="private image",images=["private slide"],text="模拟读数")])
        async with self.client(app) as client:
            record=(await client.post(SAVE,json=dict(snapshot=store.save(data)))).json()
            self.assertNotIn("private",record["payload"])
            self.assertNotIn(source["figure"],record["payload"])
            restored=(await client.post(RESTORE,json=record)).json()
            self.assertTrue(restored["inputs"]["hadImages"])
            self.assertEqual(len(restored["inputs"]["sources"]),2)
            self.assertEqual(restored["result"]["readings"],[dict(text="模拟读数")])
            self.assertIn("preview",data["readings"][0])

    def test_topic_terms_can_retrieve_english_reports_without_crossing_specialties(self):
        for title,body in [("PI-RADS","Prostate MRI. Report template."),
                           ("Lung-RADS","Lung nodule CT screening. Report template.")]:
            with pymupdf.open() as pdf:
                pdf.new_page().insert_text((40,50),body)
                pdf.save(self.folder/(title+".pdf"))
        library.sync(self.db,self.folder)
        for query,title in [("前列腺磁共振报告模板","PI-RADS"),("肺结节筛查","Lung-RADS")]:
            result = case_archive.references(self.db,None,query)
            self.assertEqual(result["query"],query)
            self.assertEqual([r["title"] for r in result["items"]],[title])
        self.assertFalse(case_archive.references(self.db,None,"前列腺超声报告模板")["items"])

    def test_index_failure_does_not_create_evidence(self):
        missing=case_archive.references(self.folder/"missing.db",None,"research notes")
        self.assertTrue(missing["unavailable"])
        self.assertFalse(missing["items"])
        self.assertEqual(case_archive.references(self.db,None,"unrelated")["items"],[])
        from med_evidence import qa
        from med_evidence.index import search_index
        off_topic = case_archive.references(self.db,None,"胸部 CT synthetic reference")
        self.assertFalse(off_topic["items"])
        self.assertIn("检查类型",off_topic["scope_hint"])
        with library._snapshot(self.db) as db:
            self.assertEqual(qa._context(db,"胸部 CT synthetic reference",search_index,3,1200),([],0))
        with self.assertRaises(ValueError):
            mdt.Consultation(**dict(self.body,reference_query="A"*121))
