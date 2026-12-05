import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agent import run_agent
from llm_client import LLMConnectionError, LLMResponseError, request_json, chat_with_ollama, ANSWER_SCHEMA, SYSTEM_PROMPT
from query_understanding import analyze_query, validate_analysis, QUERY_SCHEMA
from search_tool import search_documents


def analysis(action="search", keywords=None, rewritten="學生記過後能否申請銷過？", clarification=""):
    return {"action": action, "keywords": ["銷過資格"] if keywords is None else keywords,
            "rewritten_query": rewritten, "clarification": clarification}


def unexpected(*args, **kwargs):
    raise AssertionError("不應呼叫此元件")


class QueryUnderstandingTests(unittest.TestCase):
    def test_valid_analysis(self):
        with patch("query_understanding.request_json", return_value=analysis(keywords=["銷過資格", "銷過資格"])):
            self.assertEqual(analyze_query("學生被記過後能申請嗎？")["keywords"], ["銷過資格"])

    def test_query_schema_passed_to_ollama(self):
        with patch("query_understanding.request_json", return_value=analysis()) as mock:
            analyze_query("銷過資格？")
        self.assertEqual(mock.call_args.kwargs["schema"], QUERY_SCHEMA)
        self.assertEqual(QUERY_SCHEMA["properties"]["action"]["enum"], ["search", "clarify", "refuse"])

    def test_request_format_schema_and_baseline(self):
        with patch("llm_client.urlopen") as mock:
            mock.return_value.__enter__.return_value.read.return_value = json.dumps(
                {"message": {"content": json.dumps(analysis())}}).encode()
            request_json("system", "question", schema=QUERY_SCHEMA)
            self.assertEqual(json.loads(mock.call_args.args[0].data)["format"], QUERY_SCHEMA)
            request_json("system", "question")
            self.assertEqual(json.loads(mock.call_args.args[0].data)["format"], "json")

    def test_invalid_action_diagnostic(self):
        with self.assertRaisesRegex(LLMResponseError, "answer"):
            validate_analysis(analysis(action="answer"))

    def test_invalid_keyword(self):
        with self.assertRaises(LLMResponseError):
            validate_analysis(analysis(keywords=["不存在的詞"]))

    def test_missing_keywords(self):
        with self.assertRaises(LLMResponseError):
            validate_analysis(analysis(keywords=[]))

    def test_missing_clarification(self):
        with self.assertRaises(LLMResponseError):
            validate_analysis(analysis("clarify", [], "", ""))

    def test_enhanced_retrieves_and_preserves_original(self):
        original = "被記過後可以消除紀錄嗎？"
        def fake_answer(question, evidence):
            self.assertEqual(question, original)
            self.assertEqual({x["article"] for x in evidence}, {"第二條", "第十七條"})
            return {"supported": True, "answer": "符合資格才能申請。", "evidence_ids": ["E1", "E2"]}
        out = run_agent(original, mode="enhanced", query_fn=lambda q: analysis(), llm_fn=fake_answer)
        self.assertEqual(out["status"], "answered")
        self.assertEqual(len(out["sources"]), 2)
        self.assertTrue(any(s["step"] == "Query Understanding" for s in out["trace"]))

    def test_clarification_skips_search_and_answer(self):
        out = run_agent("成績可以恢復嗎？", mode="enhanced", search_fn=unexpected, llm_fn=unexpected,
                        query_fn=lambda q: analysis("clarify", [], "", "請問是哪一種成績？"))
        self.assertEqual(out["status"], "clarification_needed")
        self.assertEqual(out["sources"], [])

    def test_refusal_skips_search_and_answer(self):
        out = run_agent("學餐價格？", mode="enhanced", search_fn=unexpected, llm_fn=unexpected,
                        query_fn=lambda q: analysis("refuse", [], "", ""))
        self.assertEqual(out["status"], "no_result")

    def test_baseline_skips_analysis(self):
        out = run_agent("被記過後可以消除紀錄嗎？", mode="baseline", query_fn=unexpected, llm_fn=unexpected)
        self.assertEqual(out["status"], "no_result")

    def test_empty_skips_analysis(self):
        self.assertEqual(run_agent(" ", mode="enhanced", query_fn=unexpected)["status"], "invalid_input")

    def test_analysis_connection_error(self):
        def fail(q):
            raise LLMConnectionError("timeout")
        out = run_agent("請假", mode="enhanced", query_fn=fail, search_fn=unexpected, llm_fn=unexpected)
        self.assertEqual(out["status"], "llm_connection_error")

    def test_analysis_format_error(self):
        out = run_agent("請假", mode="enhanced", query_fn=lambda q: {}, search_fn=unexpected, llm_fn=unexpected)
        self.assertEqual(out["status"], "llm_response_error")

    def test_enhanced_invalid_citation_still_blocked(self):
        out = run_agent("銷過資格？", mode="enhanced", query_fn=lambda q: analysis(),
                        llm_fn=lambda q, e: {"supported": True, "answer": "錯誤", "evidence_ids": ["E99"]})
        self.assertEqual(out["status"], "invalid_evidence_ids")

    def test_unknown_search_keyword(self):
        self.assertEqual(search_documents("請假", keywords=["未知"])["status"], "error")


class EvidenceCoverageTests(unittest.TestCase):
    def setUp(self):
        self.question = "病假應於何時申請？"
        self.evidence = search_documents(self.question)["results"]

    def test_partial_evidence_refuses(self):
        with patch("llm_client.request_json", return_value={
            "coverage": "partial", "answer": "文件沒有說明申請方式。", "evidence_ids": ["E1"]
        }) as mock:
            result = chat_with_ollama(self.question, self.evidence, enhanced=True)
        self.assertFalse(result["supported"])
        self.assertEqual(result["evidence_ids"], [])
        self.assertEqual(mock.call_args.kwargs["schema"], ANSWER_SCHEMA)

    def test_complete_evidence_supports(self):
        with patch("llm_client.request_json", return_value={
            "coverage": "complete", "answer": "依條文申請。", "evidence_ids": ["E1"]
        }):
            result = chat_with_ollama(self.question, self.evidence, enhanced=True)
        self.assertTrue(result["supported"])
        self.assertEqual(result["evidence_ids"], ["E1"])

    def test_invalid_coverage(self):
        with patch("llm_client.request_json", return_value={
            "coverage": "unknown", "answer": "無法確認", "evidence_ids": []
        }):
            with self.assertRaises(LLMResponseError):
                chat_with_ollama(self.question, self.evidence, enhanced=True)

    def test_baseline_prompt_unchanged(self):
        with patch("llm_client.request_json", return_value={
            "supported": True, "answer": "依條文申請。", "evidence_ids": ["E1"]
        }) as mock:
            chat_with_ollama(self.question, self.evidence)
        self.assertEqual(mock.call_args.args[0], SYSTEM_PROMPT)
        self.assertIsNone(mock.call_args.kwargs["schema"])

    def test_enhanced_agent_routes_to_coverage(self):
        with patch("llm_client.request_json", return_value={
            "coverage": "none", "answer": "無法確認", "evidence_ids": []
        }):
            out = run_agent(self.question, mode="enhanced",
                            query_fn=lambda q: analysis(keywords=["病假"], rewritten=q))
        self.assertEqual(out["status"], "insufficient_evidence")
        self.assertIn({"step": "Evidence Sufficiency", "coverage": "none"}, out["trace"])


if __name__ == "__main__":
    unittest.main()
