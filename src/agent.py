"""Single-Agent, Tool Use + State-based Decision workflow.

Search relevance and answer sufficiency are separate stages.
"""
from llm_client import chat_with_ollama, LLMConnectionError, LLMResponseError
from search_tool import search_documents
from query_understanding import analyze_query, validate_analysis
from final_retrieval import raw_search, scope_block, can_skip_analysis, sanitize_expansion, fuse
from llm_client import validate_final_evidence


def run_agent(question: str, *, search_fn=search_documents, llm_fn=None, mode="baseline", query_fn=analyze_query) -> dict:
    trace = [{"step": "User Input", "detail": question}]
    if not isinstance(question, str) or not question.strip():
        trace.append({"step": "Agent Decision", "detail": "empty_query：拒絕空白輸入"})
        return {"status": "invalid_input", "answer": "請輸入有效的校園規章問題。", "sources": [], "trace": trace}

    if mode not in ("baseline", "enhanced", "final"):
        raise ValueError("unknown agent mode")
    if llm_fn is None:
        llm_fn = (lambda q, e: chat_with_ollama(q, e, enhanced=True, final=True)) if mode == "final" else (lambda q, e: chat_with_ollama(q, e, enhanced=(mode == "enhanced")))
    raw = None
    fast = False
    if mode == "final":
        if scope_block(question):
            trace.append({"step":"Scope Guard","detail":"平台操作不屬收錄規章範圍"})
            return {"status":"no_result","answer":"目前文件未涵蓋平台操作資訊，請查閱校方官方說明。","sources":[],"trace":trace}
        trace.append({"step":"Tool Call","tool":"raw_search","input":{"query":question,"top_k":3,"threshold":0.5}})
        raw = raw_search(question, search_fn=search_fn)
        trace.append({"step":"Original Retrieval","status":raw.get("status"),"query_keywords":raw.get("query_keywords",[]),"results":[{"document":x["document"],"article":x["article"],"score":x["score"]} for x in raw.get("results",[])]})
        if raw.get("status") == "error":
            return {"status":"tool_error","answer":"文件搜尋工具發生錯誤，無法完成查詢。","detail":raw.get("reason"),"sources":[],"trace":trace}
        fast = can_skip_analysis(question, raw)
        trace.append({"step":"Routing","detail":"direct" if fast else "query_understanding"})
    if mode == "enhanced" or (mode == "final" and not fast):
        trace.append({"step": "Agent Decision", "detail": "呼叫 Ollama 分析查詢意圖"})
        try:
            analysis = validate_analysis(query_fn(question))
        except (LLMConnectionError, LLMResponseError) as exc:
            status = "llm_connection_error" if isinstance(exc, LLMConnectionError) else "llm_response_error"
            trace.append({"step": "Query Understanding Error", "detail": str(exc)})
            return {"status": status, "answer": "查詢理解失敗，無法安全完成查詢。",
                    "detail": str(exc), "sources": [], "trace": trace}
        trace.append({"step": "Query Understanding", **analysis})
        if analysis["action"] == "clarify":
            return {"status": "clarification_needed", "answer": analysis["clarification"],
                    "sources": [], "trace": trace}
        if analysis["action"] == "refuse":
            return {"status": "no_result", "answer": "此問題超出目前收錄的規章範圍，無法確認答案。",
                    "sources": [], "trace": trace}
        search_input = {"query": analysis["rewritten_query"], "top_k": 3, "threshold": 0.5,
                        "keywords": analysis["keywords"]}
        if mode == "final":
            search_input["keywords"] = sanitize_expansion(raw, search_input["keywords"])
    else:
        search_input = {"query": question, "top_k": 3, "threshold": 0.5}
    if mode == "final" and fast:
        trace.append({"step":"Agent Decision","detail":"沿用原始檢索，不再呼叫查詢理解或第二次搜尋"})
    else:
        trace.append({"step":"Agent Decision","detail":"呼叫 Document Search Tool"})
        trace.append({"step":"Tool Call","tool":"search_documents","input":search_input})
    if mode == "final":
        if fast:
            search = fuse(raw, {})
        else:
            expansion = search_fn(**search_input) if search_input["keywords"] else {"status":"no_result","results":[]}
            if expansion.get("status") == "error":
                search = expansion
            else:
                search = fuse(raw, expansion)
    else:
        search = search_fn(**search_input)
    trace.append({"step": "Observation", "status": search.get("status"),
                  "query_keywords": search.get("query_keywords", []),
                  "results": [
                      {"id": f"E{i}", "document": item["document"], "article": item["article"], "score": item["score"], **({"branch":item["retrieval_branch"]} if "retrieval_branch" in item else {})}
                      for i, item in enumerate(search.get("results", []), start=1)
                  ]})

    if search.get("status") == "error":
        trace.append({"step": "Agent Decision", "detail": "Tool 失敗，停止執行並回報錯誤"})
        return {"status": "tool_error", "answer": "文件搜尋工具發生錯誤，無法完成查詢。",
                "detail": search.get("reason"), "sources": [], "trace": trace}
    if search.get("status") != "success" or not search.get("results"):
        trace.append({"step": "Agent Decision", "detail": "無符合門檻的候選段落，不呼叫 LLM" if mode == "baseline" else "無符合門檻的候選段落，不呼叫回答模型"})
        return {"status": "no_result", "answer": "目前收錄的文件找不到足夠相關的段落，無法確認答案。",
                "sources": [], "trace": trace}

    evidence = search["results"]
    trace.append({"step": "Agent Decision", "detail": f"取得 {len(evidence)} 筆候選段落，呼叫 Ollama 判定證據是否足夠"})
    try:
        result = llm_fn(question, evidence)
    except LLMConnectionError as exc:
        trace.append({"step": "Observation", "detail": "LLM 連線失敗"})
        return {"status": "llm_connection_error", "answer": "目前無法連線至 Ollama，請確認服務已啟動。",
                "detail": str(exc), "sources": [], "trace": trace}
    except LLMResponseError as exc:
        trace.append({"step": "Observation", "detail": "LLM 回覆格式無法解析"})
        return {"status": "llm_response_error", "answer": "LLM 回傳格式異常，無法產生可信的回答。",
                "detail": str(exc), "sources": [], "trace": trace}

    if mode in ("enhanced","final") and "coverage" in result:
        trace.append({"step": "Evidence Sufficiency", "coverage": result["coverage"]})
    valid_ids = {f"E{i}": item for i, item in enumerate(evidence, start=1)}
    selected = list(dict.fromkeys(result.get("evidence_ids", [])))
    # This check validates evidence IDs/format, not the semantic truth of the LLM's answer.
    if result.get("supported") is not True:
        trace.append({"step": "Agent Decision", "detail": "LLM 判定證據不足，拒答"})
        return {"status": "insufficient_evidence", "answer": "目前檢索到的段落不足以確認答案。",
                "sources": [], "trace": trace}
    if not selected or any(identifier not in valid_ids for identifier in selected):
        trace.append({"step": "Agent Decision", "detail": "LLM 引用的證據編號無效，拒絕輸出"})
        return {"status": "invalid_evidence_ids", "answer": "回答未能對應有效來源，無法確認答案。",
                "sources": [], "trace": trace}

    if mode == "final":
        reason = validate_final_evidence(result, valid_ids)
        if reason:
            trace.append({"step":"Evidence Guard","detail":reason})
            return {"status":"insufficient_evidence","answer":"目前無法驗證回答與原文證據的對應，請核對原始規章。","sources":[],"trace":trace}
    sources = [{"id": identifier, **{k: valid_ids[identifier][k] for k in
        ("document", "article", "page", "version", "source_pdf", "score")}} for identifier in selected]
    trace.append({"step": "Final Decision", "detail": "已取得回答與有效的證據編號；來源已附上（尚未驗證語意正確性）"})
    return {"status": "answered", "answer": result["answer"], "sources": sources,
            **({"evidence_quotes":result["evidence_quotes"]} if mode=="final" else {}),
            "trace": trace, "disclaimer": "本回答僅依收錄文件，非校方正式解釋；各文件現行效力尚未確認。"}
