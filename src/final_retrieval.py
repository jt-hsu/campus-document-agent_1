"""HW4: preserve literal search signals, then supplement with query understanding."""
import re
from search_tool import ALIASES, EXTRA_ALIASES, extract_query_terms, search_documents

VOCAB = {**ALIASES, **EXTRA_ALIASES}
# Distinct topics are useful anchors; generic verbs and administrative nouns are not.
LEAVE = {"病假","心理假","生理假","公假","事假","喪假","安胎假","產前假","分娩假","流產假","陪產假","歲時祭儀假"}
PRIMARY = LEAVE | {"考試舞弊","考試缺考","考試期間","小過","大過","申誡","退學","開除","銷過","抵銷","銷過資格","定期察看","休學","復學","申訴","獎懲紀錄","假別"}
GENERIC = {"請假","申請程序","期限","學期","證明","懲處","獎懲"}
# Only clear platform-operation requests are blocked here; uncertain intent still goes to LLM.
PLATFORM = re.compile(r"(?:app|網站|網頁|手機|系統|平台|線上).{0,12}(?:上傳|操作|登入|下載|申請|送出|按鈕)|(?:上傳|登入|下載|操作|送出).{0,12}(?:app|網站|網頁|手機|系統|平台)", re.I)
ASK = re.compile(r"幾|多少|何時|何種|何者|何人|哪[些個種]|多久|是否|能否|可否|可以|需要|如何|怎麼|什麼|有無|上限|期限|規定|嗎")
AMBIGUOUS = re.compile(r"這樣|那樣|這個|那個|上述|剛才|剛剛|[他她它]的|但是|如果|假如|以及|還有|同時|或者|或是|分別|考試|期中考|期末考|缺考|成績|抵銷|紀錄|補辦|能不能|怎麼辦")
def raw_terms(question):
    terms = extract_query_terms(question)
    compact = re.sub(r"\s+", "", question)
    for k, variants in EXTRA_ALIASES.items():
        if k not in GENERIC and any(v in compact for v in variants):
            terms.append(k)
    return list(dict.fromkeys(terms))

def raw_search(question, *, search_fn=search_documents):
    return search_fn(query=question, top_k=3, threshold=0.5, keywords=raw_terms(question))

def scope_block(question):
    return bool(PLATFORM.search(question))

def can_skip_analysis(question, raw):
    terms = set(raw.get("query_keywords", []))
    anchors = terms & PRIMARY
    candidates = raw.get("results", [])
    # Restrict fast path to narrow, explicit topics with a fully matching top candidate.
    return (len(anchors) == 1 and bool(candidates) and candidates[0]["score"] == 1.0
            and bool(ASK.search(question)) and not AMBIGUOUS.search(question)
            and not scope_block(question) and len(question) <= 45
            and len(re.findall(r"[？?]", question)) <= 1
            and bool(anchors & (LEAVE | {"小過","大過","申誡","定期察看","退學","開除"})))

def sanitize_expansion(raw, expanded):
    # An explicit leave type should not be replaced by a different leave type.
    explicit = set(raw.get("query_keywords", [])) & LEAVE
    return [k for k in expanded if not (explicit and k in LEAVE and k not in explicit)]

def fuse(raw, expansion):
    """Interleave two Top-3 lists; keep original first when it has a specific anchor.
    Duplicate source/article pairs are collapsed. Scores retain branch-local meaning.
    """
    a, b = raw.get("results", []), expansion.get("results", [])
    if not a: order = [(x, "expanded") for x in b]
    elif not b: order = [(x, "original") for x in a]
    else:
        explicit = bool(set(raw.get("query_keywords", [])) & PRIMARY)
        branches = [(a,"original"),(b,"expanded")] if explicit else [(b,"expanded"),(a,"original")]
        order = [(lst[i], name) for i in range(3) for lst,name in branches if i < len(lst)]
    results, seen = [], set()
    for item, branch in order:
        key = (item["document"],item["article"])
        if key not in seen:
            seen.add(key); results.append({**item,"retrieval_branch":branch})
        if len(results) == 3: break
    return {"status":"success" if results else "no_result","query_keywords":list(dict.fromkeys(raw.get("query_keywords",[])+expansion.get("query_keywords",[]))),"results":results,"threshold":0.5,"top_k":3}
