from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from med_evidence import agent, library, planning, qa
from med_evidence.__main__ import main
from med_evidence.index import search_index

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
PARAPHRASE = "蒙版与原片长宽不符该怎么办"
FIRST = "像素间距缺失时保留什么"
SECOND = "掩膜尺寸不一致怎么办"
BOTH = FIRST + "？" + SECOND + "？"


def select(*ids):
    return Mock(side_effect=[json.dumps(dict(tool=tool, sources=ids)) for tool in ("read", "answer")])


class PlannerTests(unittest.TestCase):
    def test_only_replace_known_terms(self):
        text = "MASK 与原片宽高不符，0.5 mm² 不输出，mask_id unmask"
        self.assertEqual(planning.rewrite(text),
                         "掩膜 与图像尺寸不符，0.5 mm² 不输出，mask_id unmask")
        self.assertEqual(planning.rewrite("无效间距 32 x 32"), "无效间距 32 x 32")

    def test_two_clauses_only(self):
        self.assertEqual(planning.split(BOTH), [FIRST, SECOND])
        self.assertEqual(planning.split("面积如何计算，何时停止换算"),
                         ["面积如何计算", "何时停止换算"])
        self.assertEqual(planning.split("图像尺寸不一致或像素间距缺失时分别怎么办"),
                         ["图像尺寸不一致怎么办", "像素间距缺失怎么办"])
        for text in ("像素间距缺失时，如何处理？", "行间距和列间距", "掩膜？蒙版？",
                     "第一问？第二问？第三问？", "宽度或高度或间距分别怎么办", "a？", "甲？乙？"):
            self.assertEqual(planning.split(text), [])

    def test_common_match_does_not_cover_both_questions(self):
        missing = planning.missing_parts(["如何读取间距", "如何编辑间距"],
                                         [{"text": "读取间距"}], "strict")
        self.assertEqual(missing, [2])

    def test_interleaving_deduplicates_by_evidence_and_respects_page_limit(self):
        def hit(key, page, name="a.pdf"):
            return dict(evidence_id=key, page=page, sources=[name])

        a, b, c, d = hit("a", 1), hit("b", 1), hit("c", 2), hit("d", 1, "b.pdf")
        groups = [[a, c], [b, a], [a, d]]
        self.assertEqual(planning._merge(groups, 2, False), [a, b])
        self.assertEqual(planning._merge(groups, 4, True), [a, c, d])


class PlannedAgentTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "index.sqlite3"
        library.sync(self.db, EXAMPLES, chunk_size=60, overlap=10)

    def test_zero_hit_rewrite_keeps_original_question_and_policy(self):
        self.assertEqual(agent.run(self.db, PARAPHRASE, Mock())["reason"], "no_hits")
        model = select(1, 2, 3)
        result = agent.run(self.db, PARAPHRASE, model, plan=True, policy="aliases")
        self.assertEqual(result["status"], "answered")
        self.assertEqual([e["tool"] for e in result["trace"]], ["search", "search", "read", "answer"])
        self.assertEqual(result["trace"][1]["query"], "掩膜与图像尺寸不符该怎么办")
        self.assertEqual(result["trace"][1]["candidates"][0]["via"], [2])
        for request in model.call_args_list:
            self.assertEqual(json.loads(request.args[0][1]["content"])["question"], PARAPHRASE)
        self.assertTrue(all(c["page"] == 3 for c in result["citations"]))
        strict = agent.run(self.db, PARAPHRASE, select(1), plan=True)
        self.assertEqual(strict["reason"], "weak_overlap")

    def test_adequate_initial_matches_and_unknown_words_cost_one_search(self):
        for q in ("图像尺寸与蒙版", "费用报销流程"):
            search = Mock(wraps=search_index)
            agent.run(self.db, q, select(1), search=search, plan=True)
            search.assert_called_once()

    def test_weak_nonempty_results_are_retried_once(self):
        search = Mock(wraps=search_index)
        result = agent.run(self.db, "蒙版 宽度", select(1), search=search, plan=True, policy="aliases")
        self.assertGreater(result["trace"][0]["found"], 0)
        self.assertEqual([c.args[1] for c in search.call_args_list], ["蒙版 宽度", "掩膜 宽度"])

    def test_subqueries_share_snapshot_preserve_k_and_track_provenance(self):
        search = Mock(wraps=search_index)
        result = agent.run(self.db, BOTH, select(1, 2), k=2, search=search, plan=True)
        calls = search.call_args_list
        self.assertEqual([c.args[1] for c in calls], [BOTH, FIRST, SECOND])
        self.assertTrue(all(c.args[0] is calls[0].args[0] for c in calls))
        self.assertEqual(result["steps"], 5)
        candidates = result["trace"][2]["candidates"]
        self.assertEqual(len(candidates), 2)
        self.assertEqual([h["page"] for h in candidates], [2, 3])
        self.assertIn(2, candidates[0]["via"])
        self.assertIn(3, candidates[1]["via"])
        self.assertEqual({c["page"] for c in result["citations"]}, {2, 3})
        for c in result["citations"]:
            self.assertEqual(c, dict(id=c["id"], **library.show(self.db, c["evidence_id"])))

    def test_unanswered_second_question_and_unread_ids_fail_closed(self):
        result = agent.run(self.db, FIRST + "？如何重置登录密码？", select(1), plan=True)
        self.assertEqual(result["reason"], "partial_evidence")
        self.assertEqual(result["citations"], [])
        self.assertEqual(result["trace"][-1]["missing_parts"], [2])
        fake = Mock(side_effect=['{"tool":"read","sources":[1]}', '{"tool":"answer","sources":[2]}'])
        self.assertEqual(agent.run(self.db, BOTH, fake, plan=True)["reason"], "invalid_citation")

    def test_budget_does_not_schedule_half_a_split(self):
        search = Mock(wraps=search_index)
        result = agent.run(self.db, BOTH, select(1, 2), k=2, search=search, max_steps=4, plan=True)
        search.assert_called_once()
        self.assertEqual(result["trace"][0]["skipped"], "step_budget")
        self.assertLessEqual(result["steps"], 4)
        result = agent.run(self.db, PARAPHRASE, Mock(side_effect=AssertionError),
                           plan=True, max_steps=1)
        self.assertEqual(result["steps"], 1)
        self.assertEqual(result["reason"], "step_limit")

    def test_cli_opt_in(self):
        argv = ["med_evidence", "agent", PARAPHRASE, "--db", str(self.db), "--policy", "aliases"]
        for flags, status in (([], "abstained"), (["--plan"], "answered")):
            with patch("sys.argv", argv + flags), patch.object(qa, "LocalChat") as chat:
                chat.return_value.complete = select(1)
                with redirect_stdout(StringIO()) as out:
                    main()
                self.assertEqual(json.loads(out.getvalue())["status"], status)
