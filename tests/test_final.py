import sys
from pathlib import Path
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agent import run_agent
from final_retrieval import raw_search, sanitize_expansion, fuse, can_skip_analysis, scope_block
from llm_client import chat_with_ollama, FINAL_SCHEMA, validate_final_evidence

def unexpected(*a, **k):
    raise AssertionError("Unexpected model call")

def analysis(q, keys):
    return {"action":"search","rewritten_query":q,"keywords":keys,"clarification":""}

def grounded(q, ev):
    return {"coverage":"complete","supported":True,"answer":"依條文辦理。","evidence_ids":["E1"],"evidence_quotes":[{"id":"E1","quote":ev[0]["content"][:24]}]}

class FinalTests(unittest.TestCase):
    def test_raw_sick_leave(self):
        raw=raw_search("病假應於何時提出申請？")
        self.assertEqual(raw["results"][0]["article"],"第四條")
        self.assertTrue(can_skip_analysis("病假應於何時提出申請？",raw))

    def test_fast_route_calls_answer_only(self):
        out=run_agent("病假應於何時提出申請？",mode="final",query_fn=unexpected,llm_fn=grounded)
        self.assertEqual(out["status"],"answered")
        self.assertIn({"step":"Routing","detail":"direct"},out["trace"])

    def test_fast_path_not_for_ambiguous_exam(self):
        q="病假期間期末考缺考如何辦理？"
        self.assertFalse(can_skip_analysis(q,raw_search(q)))

    def test_scope_guard(self):
        q="可用手機 App 申請病假嗎？"
        self.assertTrue(scope_block(q))
        self.assertEqual(run_agent(q,mode="final",query_fn=unexpected,llm_fn=unexpected)["status"],"no_result")

    def test_narrow_expansion(self):
        original=raw_search("病假應於何時提出申請？")
        self.assertEqual(sanitize_expansion(original,["病假","分娩假","期限"]),["病假","期限"])

    def test_fuse_deduplicates_and_preserves_literal(self):
        raw=raw_search("病假應於何時提出申請？")
        other=raw_search("生理假每月幾天？")
        merged=fuse(raw,other)
        self.assertEqual(merged["results"][0]["article"],raw["results"][0]["article"])
        self.assertEqual(len({(x["document"],x["article"]) for x in merged["results"]}),len(merged["results"]))
        self.assertLessEqual(len(merged["results"]),3)

    def test_fusion_preserves_original_question(self):
        q="被記過後可以消除紀錄嗎？"
        def answer(question,ev):
            self.assertEqual(question,q)
            self.assertTrue(any(x["article"]=="第十七條" for x in ev))
            return grounded(question,ev)
        out=run_agent(q,mode="final",query_fn=lambda _:analysis("銷過資格",["銷過資格"]),llm_fn=answer)
        self.assertEqual(out["status"],"answered")

    def test_clarification(self):
        out=run_agent("這樣可以嗎？",mode="final",query_fn=lambda q:{"action":"clarify","rewritten_query":"","keywords":[],"clarification":"請補充想查的事項。"},llm_fn=unexpected)
        self.assertEqual(out["status"],"clarification_needed")

    def test_quote_not_in_source(self):
        def wrong(q,ev):
            return {**grounded(q,ev),"evidence_quotes":[{"id":"E1","quote":"杜撰原文內容一二三四五六"}]}
        out=run_agent("病假應於何時提出申請？",mode="final",query_fn=unexpected,llm_fn=wrong)
        self.assertEqual(out["status"],"insufficient_evidence")

    def test_missing_quote(self):
        out=run_agent("病假應於何時提出申請？",mode="final",query_fn=unexpected,llm_fn=lambda q,e:{**grounded(q,e),"evidence_quotes":[]})
        self.assertEqual(out["status"],"insufficient_evidence")

    def test_self_contradiction(self):
        out=run_agent("病假應於何時提出申請？",mode="final",query_fn=unexpected,llm_fn=lambda q,e:{**grounded(q,e),"answer":"文件未提及申請期限。"})
        self.assertEqual(out["status"],"insufficient_evidence")

    def test_partial_refuses(self):
        out=run_agent("病假應於何時提出申請？",mode="final",query_fn=unexpected,llm_fn=lambda q,e:{"coverage":"partial","supported":False,"answer":"依據不足","evidence_ids":[],"evidence_quotes":[]})
        self.assertEqual(out["status"],"insufficient_evidence")

    def test_final_schema(self):
        ev=raw_search("病假幾天內申請？")["results"]
        with patch("llm_client.request_json",return_value=grounded("",ev)) as mock:
            chat_with_ollama("病假幾天內申請？",ev,enhanced=True,final=True)
            self.assertEqual(mock.call_args.kwargs["schema"],FINAL_SCHEMA)

    def test_quote_for_each_id(self):
        valid={"E1":{"content":"測試條文完整內容"},"E2":{"content":"另一段完整條文"}}
        result={"coverage":"complete","answer":"測試","evidence_ids":["E1","E2"],"evidence_quotes":[{"id":"E1","quote":"測試條文完整內容"}]}
        self.assertEqual(validate_final_evidence(result,valid),"missing_quote_for_citation")

    def test_raw_error_stops_llm(self):
        out=run_agent("病假？",mode="final",search_fn=lambda **kw:{"status":"error","reason":"index_unavailable","results":[]},query_fn=unexpected,llm_fn=unexpected)
        self.assertEqual(out["status"],"tool_error")
