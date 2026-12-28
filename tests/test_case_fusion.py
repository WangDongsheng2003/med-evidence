from threading import Event
import unittest
from unittest.mock import patch

try:
    from med_evidence import case_agent, mdt
except ImportError:
    mdt = None


@unittest.skipIf(mdt is None,"requires api extras")
class FusionTests(unittest.TestCase):
    def run_case(self,*items,previous=None,pending=False):
        body = mdt.Consultation(question="跨科核对资料",team=list(mdt.DEPARTMENTS),automatic=True,
            sources=[dict(role=k,tool=t,text=s) for k,t,s in items])
        def choose(prompt,data,choices):
            return "none" if pending and "本科资料" in data else choices[0]
        with patch.object(mdt,"local_choice",side_effect=choose):
            result = mdt.conference(body,lambda _:None,Event(),None,previous=previous)
        for pair in result["assessment"]["fusion"]:
            self.assertTrue(set(pair["refs"])<={r["id"] for r in result["evidence"]})
            self.assertIn(pair["text"],result["report"])
        return result

    def pair(self,case):
        return next(p for p in case["assessment"]["fusion"] if p["roles"]==["ultrasound","pathology"])

    us = ("ultrasound","document","目标号 T5，目标器官：甲状腺，左侧。")
    path = ("pathology","note","标本号 S6，左侧。")

    def test_images_need_originals_and_generate_two_receipts(self):
        result = self.run_case(("ultrasound","measure","中心长短径 30 × 20 px，目标号 T1"),
            ("pathology","slide","局部图块"),("pathology","vision","目标号 T1，左侧。"))
        pair = self.pair(result)
        self.assertEqual(pair["status"],"unlinked")
        self.assertIn("30 × 20 px",pair["text"])
        self.assertIn("毫米",pair["text"])
        self.assertEqual({job["target"] for job in result["plan"]["handoffs"] if job["reason"]=="link"},
                         {"ultrasound","pathology"})
        self.assertFalse(result["blocked"])
        self.assertNotIn("未识别到明确冲突",result["report"])

    def test_independent_ids_require_explicit_bridge(self):
        for source in ("送检目标号 T5。标本号 S6。","目标号 T5，未送检标本号 S6。","目标号 T5，标本号 S6。"):
            result = self.run_case(self.us,self.path,("clinical","note",source))
            self.assertEqual(self.pair(result)["status"],"unlinked")
        case = self.run_case(self.us,self.path,("clinical","note","目标号 T5，取材送检标本号 S6。"))
        self.assertEqual(self.pair(case)["status"],"bridge")
        self.assertEqual(set(self.pair(case)["refs"]),{"E1.1","E2.1","E3.1"})
        answer = case_agent.follow(case,case_agent.Follow(snapshot="a"*48,question="超声与病理能相互印证吗？"),
                                   {k:v[0] for k,v in mdt.DEPARTMENTS.items()},None)
        self.assertEqual(answer["focus"],"fusion")
        self.assertEqual(len(answer["lines"]),1)
        self.assertEqual(set(answer["refs"]),set(self.pair(case)["refs"]))

    def test_shared_number_cannot_override_organ_conflict(self):
        case = self.run_case(self.us,("pathology","note","目标号 T5，目标器官：乳腺。"))
        self.assertTrue(case["blocked"])
        self.assertEqual(self.pair(case)["status"],"conflict")
        self.assertIn("目标器官待核对",case["summary"])
        self.assertTrue(all(h["reason"]=="conflict" for h in case["plan"]["handoffs"]))
        removed = self.run_case(self.us,self.path,previous=case)
        self.assertTrue(removed["blocked"])
        fixed = self.run_case(self.us,("pathology","note","目标号 T5，目标器官：甲状腺。"),previous=case)
        self.assertFalse(fixed["blocked"])
        self.assertEqual(self.pair(fixed)["status"],"direct")

    def test_uncertain_sampling_cannot_link_either_end(self):
        for term in ("拟送检", "计划穿刺", "已取消取材", "尚未取材", "未行穿刺", "送检单作废"):
            with self.subTest(term=term):
                case = self.run_case(self.us,self.path,("clinical","note",f"目标号 T5，{term}标本号 S6。"))
                self.assertTrue(all(p["status"]=="unlinked" for p in case["assessment"]["fusion"]))

    def test_side_only_and_missing_data_are_not_agreement(self):
        self.assertIn("仅侧别相同",self.pair(self.run_case(self.us,self.path))["text"])
        self.assertEqual(self.run_case(self.us)["assessment"]["fusion"],[])
        case = self.run_case(self.us,("pathology","document","目标号 T5。"),pending=True)
        self.assertEqual(self.pair(case)["status"],"review")

    def test_full_team_has_six_pairs_and_no_qc_as_source(self):
        result = self.run_case(self.us,self.path,("clinical","note","主诉示例"),
                               ("radiology","note","目标号 T5。"))
        pairs = result["assessment"]["fusion"]
        self.assertEqual(len(pairs),6)
        self.assertTrue(all("qc" not in p["roles"] for p in pairs))

    def test_negated_or_tentative_numbers_are_not_links(self):
        for value in ("并非目标号 T5","目标号 T5？","目标编号 T5 待核对","目标号 unknown"):
            case = self.run_case(self.us,("pathology","note",value))
            self.assertEqual(self.pair(case)["status"],"unlinked")
