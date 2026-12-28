import base64
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
import unittest
from unittest.mock import patch

try:
    from med_evidence import assistant, histology, mdt
except ImportError:
    mdt = None


@unittest.skipIf(mdt is None,"requires api extras")
class FieldTests(unittest.TestCase):
    def setUp(self):
        def tile(i):
            return base64.b64encode(bytes([20+i,70,110,170,220,210])*(224*112)).decode()
        self.payload = dict(width=672,height=224,anchor=1,confirmed_he=True,tiles=[tile(i) for i in range(3)])
        self.plan = histology.Plan(**self.payload)

    def test_consent_grid_and_role_boundary(self):
        for extra in [dict(width=223),dict(height=449),dict(confirmed_he=False),dict(anchor=3),
                      dict(anchor=True),dict(tiles=["x"]),dict(model="anything")]:
            with self.assertRaises(ValueError):
                histology.Plan(**{**self.payload,**extra})
        with self.assertRaises(ValueError):
            mdt.Consultation(question="核对",team=["clinical","qc"],sources=[],histology=self.plan)
        with self.assertRaises(ValueError):
            mdt.Consultation(question="核对",team=["pathology","qc"],sources=[
                dict(role="pathology",tool="histology",text="伪造模型结果")])
        with self.assertRaises(ValueError):
            assistant.Decision(question="检索",kind="image",approved=["histology"])

    def test_distinct_blocks_keep_independent_coordinate_systems(self):
        args={**self.payload,"width":400,"height":400,"separate_blocks":True}
        plan=histology.Plan(**args)
        self.assertEqual(plan.positions(),[(88,88)]*3)
        for change in (dict(origins=[[1,1],[2,2],[3,3]]),dict(tiles=args["tiles"][:1]*3),
                       dict(confirmed_he=False),dict(height=2049)):
            with self.assertRaises(ValueError):
                histology.Plan(**{**args,**change})
        with patch.object(histology,"status",return_value=""),patch.object(
                histology,"invoke",return_value=[0.6,1.0,0.8]):
            result=histology.consult(plan,Event(),lambda _:None)
        self.assertEqual(result["numbers"],[2,3,1])
        self.assertIn("图块 2 内左上角 (88, 88)",result["items"][0])
        self.assertIn("未遍历整块",result["text"])

    def test_missing_or_wrong_checkpoint_fails_before_inference(self):
        with TemporaryDirectory() as folder, patch.object(histology,"invoke") as invoke:
            file = Path(folder)/"model.safetensors"
            with patch.object(histology,"CHECKPOINT",file),patch.object(histology.routing,"PYTHON",Path(__file__)):
                self.assertIn("放入",histology.status())
                file.write_bytes(b"wrong")
                self.assertIn("校验",histology.status())
                with self.assertRaises(histology.Problem):
                    histology.consult(self.plan,Event(),lambda _:None)
                invoke.assert_not_called()

    def test_filtered_tile_coordinates_and_cosine_order(self):
        raw = self.payload["tiles"]
        white = base64.b64encode(b"\xff"*(224*224*3)).decode()
        plan = histology.Plan(**{**self.payload,"width":896,"tiles":[white,*raw]})
        with patch.object(histology,"status",return_value=""),patch.object(
                histology,"invoke",return_value=[1,-.3,.8]) as call:
            record = histology.consult(plan,Event(),lambda _:None)
        self.assertEqual(call.call_args.args[1],0)
        self.assertEqual(record["items"],["参考 · 左上角 (224, 0)","相似度 0.8000 · 左上角 (672, 0)",
                                          "相似度 -0.3000 · 左上角 (448, 0)"])
        self.assertEqual(len(record["images"]),3)
        self.assertEqual(record["numbers"],[2,4,3])
        self.assertIn("视野 2 · 参考",record["text"])
        self.assertIn("排除 1 个纯色",record["text"])

    def test_no_substitution_for_invalid_scores_and_cancellation(self):
        with patch.object(histology,"status",return_value=""):
            for scores in [[1],[.5,.3,.7],[1,1,float('nan')],[1,1,True],[1,1,1.1]]:
                with patch.object(histology,"invoke",return_value=scores),self.assertRaises(histology.Problem):
                    histology.consult(self.plan,Event(),lambda _:None)
            stop=Event()
            stop.set()
            with self.assertRaises(InterruptedError):
                histology.consult(self.plan,stop,lambda _:None)

    def test_heavy_workers_share_one_inference_slot(self):
        image=dict(width=64,height=64,rgb=base64.b64encode(bytes(64*64*3)).decode())
        body=mdt.Consultation(question="核对",team=list(mdt.DEPARTMENTS),automatic=True,sources=[],
            imaging=dict(mode="cxr",confirmed=True,image=image),histology=self.plan)
        running=Lock()
        entered=Event()
        calls=[]
        def task(key):
            self.assertTrue(running.acquire(blocking=False),"concurrent heavy inference")
            try:
                calls.append(key)
                entered.wait(.05)
                entered.set()
                return dict(tool=key,text="模拟读数")
            finally:
                running.release()
        with patch.object(mdt,"local_choice",side_effect=lambda p,d,c:c[0]),patch.object(
                histology,"consult",side_effect=lambda *a:task("histology")),patch.object(
                mdt.radiology,"consult",side_effect=lambda *a,**kw:[task("cxr")]):
            result=mdt.conference(body,lambda _:None,Event(),None)
        self.assertCountEqual(calls,["cxr","histology"])
        self.assertEqual([r["tool"] for r in result["readings"]],["cxr","histology"])
        self.assertEqual([r["role"] for r in result["roles"]],["radiology","pathology","qc"])

    def test_interleaved_specialties_share_text_and_distinct_ids(self):
        image=dict(width=64,height=64,rgb=base64.b64encode(bytes(64*64*3)).decode())
        body=mdt.Consultation(question="核对视野",team=list(mdt.DEPARTMENTS),sources=[],
            imaging=dict(mode="cxr",confirmed=True,image=image),histology=self.plan)
        def choose(prompt,data,choices):
            self.assertNotIn(self.payload["tiles"][0][:100],str(data))
            self.assertNotIn("private-preview",str(data))
            return "fields" if "fields" in choices else choices[0]
        with patch.object(mdt,"local_choice",side_effect=choose),patch.object(
                histology,"consult",return_value=dict(tool="histology",text="视野记录",images=["private-preview"])) as search,patch.object(
                mdt.radiology,"consult",return_value=[dict(tool="cxr",text="胸片记录")]):
            result=mdt.conference(body,lambda _:None,Event(),None)
        search.assert_called_once()
        self.assertEqual(result["plan"]["order"][0],"pathology")
        self.assertEqual({x["id"]:x["tool"] for x in result["evidence"]},{"E1.1":"cxr","E2.1":"histology"})
        self.assertNotIn("private-preview",result["report"])
        self.assertNotIn("private-preview",str(result["roles"]))
        self.assertIn("视野记录",result["report"])

    def test_plan_priorities_and_scoped_feedback(self):
        sources=[dict(role="clinical",tool="document",text="其他信息。"*70+"标本号 X02。"),
                 dict(role="pathology",tool="note",text="标本号 X01。"),
                 dict(role="radiology",tool="note",text="模拟影像。")]
        data=mdt.Consultation(question="核对标本号",team=list(mdt.DEPARTMENTS),sources=sources)
        def choose(prompt,context,options):
            if "可选任务" in context:
                self.assertNotIn("X02",str(context))
                return "specimen"
            return options[0]
        with patch.object(mdt,"local_choice",side_effect=choose):
            result=mdt.conference(data,lambda _:None,Event(),None)
        self.assertTrue(result["blocked"])
        self.assertEqual(result["plan"]["order"][:2],["clinical","pathology"])
        self.assertEqual(result["roles"][1]["refs"],["E1.71"])
        self.assertEqual({u["role"]:u["refs"] for u in result["plan"]["updates"]},
                         {"clinical":["E1.71"],"pathology":["E2.1"]})
        with patch.object(mdt,"local_choice",return_value="invalid"):
            fallback=mdt.conference(data,lambda _:None,Event(),None)
        self.assertIn("回退",fallback["plan"]["via"])
        self.assertTrue(fallback["blocked"])

    def test_optional_live_weights(self):
        if not histology.CHECKPOINT.is_file():
            self.skipTest("requires user-provided pathology weights")
        tile=self.payload["tiles"][1]
        plan=histology.Plan(**{**self.payload,"tiles":[tile,tile,self.payload["tiles"][2]]})
        row=histology.consult(plan,Event(),lambda _:None)
        self.assertIn("1.0000",row["items"][1])
        self.assertIn("与参考像素相同",row["items"][1])
        self.assertEqual(row["numbers"][:2],[2,1])
