"""Use Ollama's local /api/chat API. Standard-library only."""
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class LLMConnectionError(RuntimeError):
    """Ollama did not respond or returned an HTTP error."""


class LLMResponseError(RuntimeError):
    """Ollama returned unusable data."""


SYSTEM_PROMPT = """你是大學校園規章文件問答助手。你只能根據使用者提供的【文件證據】回答，不使用外部常識推測校規。
請仔細區分「字詞相關」和「有足夠證據」。如果證據不足、或需要行政單位裁量才有答案，回答不可確認。
對日期、期限、條件、例外與資格等資訊，不得擴大解釋；保留原文限制條件。
文件可能有不同版本；不要自行將舊版本條號當成新版條號，也不要聲稱文件一定是現行有效版本。
只回傳一個 JSON 物件，不要 Markdown、不附帶其他文字：
{"supported": true或false, "answer": "繁體中文簡要回答；證據不足時說明無法從目前文件確認", "evidence_ids": ["E1"]}
若 supported 為 true，evidence_ids 至少一個，且只能使用提供的證據編號。若為 false，evidence_ids 必須是空陣列。
"""


# 強化模式區分完整證據、部分證據及無證據。
ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "coverage": {"type": "string", "enum": ["complete", "partial", "none"]},
        "answer": {"type": "string"},
        "evidence_ids": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["coverage", "answer", "evidence_ids"],
    "additionalProperties": False,
}

ENHANCED_PROMPT = """你是校園規章問答助手，只能根據提供的文件證據回答原始問題。
先辨識使用者真正詢問的事項及其條件，再檢查文件是否直接支持完整答案。字詞相關不等於有答案。
coverage 判定：
- complete：證據足以回答問題的核心事項，包含必要的資格、限制及例外。若條文本身明確規定依不同條件有不同結果，可完整列出條件式答案。
- partial：證據只說明相關背景，缺少使用者要求的關鍵資訊，或僅支持問題的一部分。不得猜測其餘資訊。
- none：沒有相關依據、意圖未確認且無法作答、或需要未提供的行政裁量。
如果只能說文件未提及、未明確規定或無法確認問題的核心事項，絕對不是 complete。條文沒有提到某事不代表禁止或允許該事。
例如文件規定申請期限，但問題詢問某網站是否有上傳功能，應判為 partial 或 none；若條文完整列出不同情況的期限，可判 complete 並列出各條件。
完整回答不得擴大解釋，保留日期、資格、例外及版本限制。不可聲稱文件必定現行有效。
complete 時 answer 為繁體中文回答，evidence_ids 至少一個，僅使用提供的證據編號。
partial 或 none 時 answer 簡述缺少的資訊，evidence_ids 必須為空陣列。
只回傳符合指定 JSON Schema 的物件。"""


def request_json(system_prompt: str, user_content: str, *, base_url: str | None = None,
                 model: str | None = None, timeout: float = 90.0,
                 schema: dict | None = None) -> dict:
    """呼叫本地 Ollama 並解析 JSON。"""
    base_url = (base_url or os.getenv("OLLAMA_URL", "http://localhost:11434")).rstrip("/")
    model = model or os.getenv("OLLAMA_MODEL", "qwen3:4b")

    body = {
        "model": model,
        "stream": False,
        "think": False,
        "format": schema if schema is not None else "json",
        "options": {"temperature": 0},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
    }
    req = Request(base_url + "/api/chat", data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                  headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise LLMConnectionError(f"Ollama HTTP {exc.code}: {detail}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise LLMConnectionError(f"無法連線 Ollama（{base_url}）：{exc}") from exc
    try:
        data = json.loads(raw)
        text = data["message"]["content"]
        parsed = json.loads(text)
        if not isinstance(parsed, dict):
            raise ValueError("回傳內容必須為 JSON 物件")
        return parsed
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise LLMResponseError(f"Ollama 回傳內容無法解析：{exc}") from exc


def chat_with_ollama(question: str, evidence: list[dict], *, base_url: str | None = None,
                     model: str | None = None, timeout: float = 90.0, enhanced: bool = False) -> dict:
    """根據候選條文生成回答。"""
    lines = [f"使用者問題：{question}", "\n【文件證據】"]
    for i, item in enumerate(evidence, start=1):
        lines.append(f"E{i} | {item['document']} | {item['article']} | 頁 {item['page']} | 版本：{item['version']}\n{item['content']}")
    prompt = ENHANCED_PROMPT if enhanced else SYSTEM_PROMPT
    parsed = request_json(prompt, "\n\n".join(lines), base_url=base_url, model=model, timeout=timeout,
                          schema=ANSWER_SCHEMA if enhanced else None)
    try:
        if enhanced:
            coverage = parsed.get("coverage")
            if coverage not in ("complete", "partial", "none"):
                raise ValueError("coverage 無效")
            # 證據不完整時不輸出肯定答案及引用。
            parsed = {**parsed, "supported": coverage == "complete",
                      "evidence_ids": parsed.get("evidence_ids") if coverage == "complete" else []}
        if not isinstance(parsed, dict) or type(parsed.get("supported")) is not bool:
            raise ValueError("supported 必須是布林值")
        if not isinstance(parsed.get("answer"), str) or not parsed["answer"].strip():
            raise ValueError("answer 缺少非空字串")
        if not isinstance(parsed.get("evidence_ids"), list) or not all(
            isinstance(x, str) for x in parsed["evidence_ids"]
        ):
            raise ValueError("evidence_ids 必須是字串陣列")
        return parsed
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise LLMResponseError(f"Ollama 回傳內容無法解析：{exc}") from exc
