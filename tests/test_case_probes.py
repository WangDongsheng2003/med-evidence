"""Follow-up choices are grounded in this case and never grant a new image operation."""
from threading import Event
from unittest import TestCase, skipIf
from unittest.mock import patch

try:
    from med_evidence import case_agent, case_audit, case_probes, mdt
except ImportError:
    mdt = None


def record(role, text, tool="document"):
    return dict(role=role,text=text,tool=tool)


def documents():
    return [
        record("radiology","模拟放射科记录。CT 检查右叶所见 21 × 13 mm。"),
        record("clinical","临床记录。未做穿刺，手术取材。"),
        record("ultrasound","超声记录。甲状腺右叶结节 16 × 12 mm。"),
        record("pathology","病理报告。右叶切除标本待核实。")]


TASK = "请分别核对尺寸、取材与目标归属。"


@skipIf(mdt is None, "requires API dependencies")
class ResultDrivenChecks(TestCase):
    def consult(self,question=TASK,materials=None,picker=None,automatic=True):
        body=mdt.Consultation(team=list(mdt.DEPARTMENTS),question=question,automatic=automatic,
                              sources=materials or documents())
        self.progress=[]
        with patch.object(mdt,"local_choice",side_effect=lambda p,d,c:c[0]):
            self.data=mdt.conference(body,self.progress.append,Event(),None,parallel=True,dispatcher=picker)
        self.plan=self.data["plan"]
        self.steps={s["key"]:s for s in self.plan["actions"]}
        self.assertEqual(len(self.steps),len(self.plan["actions"]))
        self.assertTrue(all(set(s.get("refs",[]))<={r["id"] for r in self.data["evidence"]}
                            for s in self.steps.values()))
        self.assertFalse(self.data["assessment"]["audit"]["failures"])

    def test_five_roles_add_reads_in_sequence_without_inventing_a_link(self):
        for priority in ("measurements","linkage"):
            def choose(q,pool,opts,observations):
                self.assertNotIn("16 ×",str(pool["signals"]))
                if observations and "site_trace" in opts:
                    return "site_trace","本机模型"
                return (priority if priority in opts else opts[0]),"本机模型"
            self.consult(picker=choose)
            self.assertEqual(len(self.data["roles"]),5)
            self.assertEqual(len(self.data["assessment"]["fusion"]),6)
            self.assertTrue(all(pair["status"] in {"review","unlinked"} for pair in self.data["assessment"]["fusion"]))
            self.assertNotIn("site_trace",self.plan["initial"])
            self.assertEqual(self.steps["sample_trace"]["refs"],["E2.1","E4.1"])
            self.assertEqual(self.steps["site_trace"]["after"],self.steps["linkage"]["label"])
            self.assertEqual(self.steps["raw_sizes"]["refs"],["E1.1"])
            self.assertIn("未做穿刺",self.data["report"])
            self.assertTrue(any(s.get("replan") for s in self.progress))
            body=case_agent.Follow(snapshot="a"*48,question="自动追加了哪些工具？")
            reply=case_agent.follow(self.data,body,{},None)
            self.assertEqual(reply["focus"],"strategy")
            self.assertIn("E1.1",reply["refs"])

    def test_model_can_stop_optional_search_only_after_required_checks(self):
        def stop(q,p,candidates,observations):
            if "finish" in candidates:
                self.assertTrue(observations)
                return "finish","本机模型"
            return candidates[0],"本机模型"
        self.consult("核对各科资料及目标归属",picker=stop)
        self.assertIn("linkage",self.steps)
        self.assertIn("finish",self.steps)
        self.assertTrue(self.steps["finish"]["skipped"])
        self.assertFalse(set(self.steps).intersection(case_probes.LABELS))
        self.consult(picker=stop)
        self.assertIn("sample_trace",self.steps)
        self.assertIn("site_trace",self.steps)

    def test_no_extra_scans_if_disabled_or_conflict(self):
        for q in ("只核对尺寸","综合核对，不要自动补查","核对尺寸，不要核对目标号"):
            self.consult(q)
            self.assertFalse(set(self.steps).intersection(case_probes.LABELS))
        self.consult("别核对影像尺寸，核查取材与目标归属")
        self.assertFalse(set(self.steps).intersection({"measurements","raw_sizes","site_trace"}))
        self.consult(automatic=False)
        self.assertFalse(set(self.steps).intersection(case_probes.LABELS))
        rows=documents()
        rows[0]["text"]+="病例号 R23。"
        rows[2]["text"]+="病例号 R24。"
        self.consult(materials=rows)
        self.assertTrue(self.data["blocked"])
        self.assertFalse(set(self.steps).intersection(case_probes.LABELS))

    def test_only_existing_quality_and_measurement_are_used(self):
        sources=[
            record("ultrasound","区域 1 · 长径 123 px。","measure"),
            record("pathology","染色未确认，仅检查图块显示范围，未运行 H&E 相似视野检索。\n3 个独立图块，每块 400 × 400 px。","slide")]
        self.consult("核对超声测量与病理图块",sources)
        self.assertEqual(set(self.steps),{"measurements","units","slide_trace"})
        self.assertEqual(self.steps["slide_trace"]["refs"],["E2.1"])
        self.assertFalse(self.data["readings"])
        self.assertNotIn("123 mm",self.data["report"])
        self.consult("核对测量，不要分析病理，不用换算",sources)
        self.assertEqual(set(self.steps),{"measurements"})

    def test_late_original_recovered_with_negation_and_strict_source_check(self):
        rows=documents()
        rows[1]["text"]="主诉待补。"*48+"未做穿刺，手术取材。"
        self.consult(materials=rows)
        extra=next(r for r in self.data["assessment"]["lines"] if r["text"].startswith("临床科补查原句"))
        self.assertNotEqual(extra["refs"],["E2.1"])
        proof=[r for r in self.data["evidence"] if r["id"] in extra["refs"]]
        self.assertTrue(case_audit.supported(extra["text"],proof))
        self.assertFalse(case_audit.supported(extra["text"].replace("未做","已做"),proof))
        self.assertFalse(case_audit.supported(extra["text"],[dict(proof[0],tool="vision")]))

    def test_no_hit_or_error_keeps_gap_and_never_retries_in_a_loop(self):
        for side_effect in (lambda *args:[],ValueError("sensitive message")):
            with patch.object(case_probes,"quotes",side_effect=side_effect):
                self.consult()
            self.assertIn(self.steps["sample_trace"]["state"],("没有命中","失败"))
            self.assertFalse(self.steps["sample_trace"]["refs"])
            self.assertTrue(self.data["assessment"]["questions"])
            self.assertNotIn("sensitive message",self.data["report"])
            if self.steps["sample_trace"]["state"]=="失败":
                self.assertTrue(self.data["blocked"])

    def test_department_replies_are_scoped_and_return_only_local_evidence(self):
        worker=case_probes.quotes
        reads=[]
        def restricted(key,evidence,owners,names):
            self.assertEqual(len(names),1)
            self.assertEqual(set(owners.values()),set(names))
            self.assertEqual(set(owners),{r["id"] for r in evidence})
            reads.append((key,next(iter(names))))
            return worker(key,evidence,owners,names)
        with patch.object(case_probes,"quotes",side_effect=restricted):
            self.consult()
        self.assertIn(("size_context","radiology"),reads)
        self.assertIn(("size_context","ultrasound"),reads)
        self.assertIn(("sample_trace","clinical"),reads)
        receipts=self.plan["receipts"]
        self.assertEqual(len(receipts),len(reads))
        self.assertEqual(len(receipts),6)
        self.assertTrue(all(r["sender"]=="qc" and r["status"]=="returned" for r in receipts))
        roles={item["id"]:item["role"] for item in self.data["case"]["manifest"]}
        for reply in receipts:
            self.assertTrue(all(roles[ref.split(".")[0]]==reply["target"] for ref in reply["refs"]))
        q=case_agent.Follow(snapshot="b"*48,question="核对科室回执")
        answer=case_agent.follow(self.data,q,{k:v[0] for k,v in mdt.DEPARTMENTS.items()},None)
        self.assertEqual(answer["focus"],"actions")
        self.assertEqual(set(answer["refs"]),{"E1.1","E2.1","E3.1","E4.1"})

    def test_owner_mismatch_discarded_even_with_existing_reference(self):
        with patch.object(case_probes,"quotes",return_value=[dict(text="病理科补查原句　错误",refs=["E1.1"])]):
            self.consult()
        self.assertEqual(self.steps["sample_trace"]["state"],"失败")
        self.assertTrue(self.data["blocked"])
        self.assertNotIn("错误",self.data["report"])
        self.assertEqual(self.data["assessment"]["next_step"]["kind"],"revise")

    def test_partial_reply_and_missing_report_dimensions_drive_replanning(self):
        docs=documents()
        docs[0]["text"]="放射记录。CT 所见约 18 × 8 mm。"
        self.consult(materials=docs)
        self.assertTrue(any(r["target"]=="radiology" and r["tool"]=="site_trace"
                            and r["status"]=="missing" and not r["refs"] for r in self.plan["receipts"]))
        self.assertIn("18 × 8 mm",self.data["report"])
        self.assertIn("raw_sizes",self.steps)
        self.assertIn("size_context",self.steps)
        self.assertEqual(self.data["assessment"]["next_step"]["role"],"radiology")
        self.assertNotIn("差值 +",self.data["report"])

    def test_missing_sites_do_not_hide_readings_or_authorize_a_match(self):
        docs=[record("radiology","CT 所见约 18 × 8 mm。"),record("ultrasound","超声所见约 20 × 8 mm。")]
        self.consult("核对尺寸和目标归属",materials=docs)
        self.assertEqual(self.steps["site_trace"]["state"],"没有命中")
        self.assertEqual(set(self.steps["size_context"]["refs"]),{"E1.1","E2.1"})
        self.assertEqual({(r["tool"],r["target"],r["status"]) for r in self.plan["receipts"]},
                         {(tool,role,state) for role in ("radiology","ultrasound")
                          for tool,state in (("site_trace","missing"),("size_context","returned"))})
        self.assertEqual(self.data["assessment"]["fusion"][0]["status"],"unlinked")
        self.assertNotIn("差值 +",self.data["report"])

    def test_multiple_sizes_per_passage_never_imply_a_lesion_count(self):
        source=[dict(id="E2.1",tool="document",text="左叶 1.2 × 0.9 cm。右叶 7 × 5 mm。")]
        item=case_probes.size_note("超声科",source)[0]
        self.assertIn("2 组尺寸记录",item["text"])
        self.assertTrue(case_audit.supported(item["text"],source))
        self.assertFalse(case_audit.supported(item["text"].replace("2 组","1 组"),source))
        self.assertFalse(case_probes.size_note("超声科",[dict(source[0],tool="vision")]))

    def test_evidence_resolves_after_link_is_supplied(self):
        docs=[record("ultrasound","超声记录。左侧目标号 T7。"),record("pathology","病理记录。标本号 P2。")]
        self.consult(materials=docs)
        suggestion=self.data["assessment"]["next_step"]
        self.assertEqual((suggestion["role"],suggestion["kind"]),("clinical","append"))
        self.consult(materials=docs+[record("clinical","取材登记，目标号 T7，送检标本号 P2。")])
        self.assertEqual(self.data["assessment"]["next_step"]["kind"],"verify")
        self.assertFalse(self.plan["receipts"])
        self.assertEqual(self.data["assessment"]["fusion"][-1]["status"],"bridge")
