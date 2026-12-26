"""批次評估；狀態與來源自動比對，答案語意保留人工審查。"""
import argparse
import csv
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from agent import run_agent
from search_tool import search_documents
from final_retrieval import raw_search
from llm_client import chat_with_ollama
from query_understanding import analyze_query

REFUSALS = {'no_result', 'insufficient_evidence'}


def source_match(case, items):
    expected = {(x['document'], x['article']) for x in case['required_sources']}
    if not expected:
        return None
    actual = {(x['document'], x['article']) for x in items}
    return bool(expected & actual) if case['source_policy'] == 'any' else expected <= actual


def action_match(expected, status):
    if expected == 'answer':
        return status == 'answered'
    if expected == 'clarify':
        return status in {'clarification_needed', 'needs_clarification', 'clarify'}
    return status in REFUSALS


def evaluate(case, retrieval_only=False, mode="baseline"):
    calls = 0
    def counted_llm(*args, **kwargs):
        nonlocal calls
        calls += 1
        return chat_with_ollama(*args, enhanced=(mode in ("enhanced","final")), final=(mode=="final"), **kwargs)

    def counted_query(question):
        nonlocal calls
        calls += 1
        return analyze_query(question)

    start = time.perf_counter()
    if retrieval_only:
        result = raw_search(case['question']) if mode == 'final' else search_documents(case['question'])
        candidates = result.get('results', [])
        result = {'status': result['status'], 'answer': '', 'sources': [], 'trace': []}
    else:
        result = run_agent(case['question'], llm_fn=counted_llm, mode=mode, query_fn=counted_query)
        candidates = [item for step in result.get('trace', [])
                      if step.get('step') == 'Observation' for item in step.get('results', [])]
    elapsed = time.perf_counter() - start
    return {**case, 'status': result['status'], 'answer': result.get('answer', ''),
            'sources': result.get('sources', []), 'evidence_quotes': result.get('evidence_quotes', []), 'candidates': candidates,
            'retrieval_hit': source_match(case, candidates),
            'action_match': None if retrieval_only else action_match(case['expected_action'], result['status']),
            'citation_hit': None if retrieval_only else source_match(case, result.get('sources', [])),
            'latency_seconds': round(elapsed, 4), 'llm_calls': None if retrieval_only else calls,
            'trace': result.get('trace', []), 'detail': result.get('detail')}


def rate(rows, key):
    values = [r[key] for r in rows if r[key] is not None]
    return {'passed': sum(values), 'total': len(values),
            'rate': round(sum(values)/len(values), 4) if values else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--label', default='before')
    parser.add_argument('--limit', type=int)
    parser.add_argument('--retrieval-only', action='store_true')
    parser.add_argument('--mode', choices=('baseline', 'enhanced', 'final'), default='final')
    parser.add_argument('--dataset', choices=('test_dataset.json','holdout_dataset.json'), default='test_dataset.json')
    args = parser.parse_args()
    if args.retrieval_only and args.mode == 'enhanced':
        parser.error('enhanced mode requires LLM query understanding; omit --retrieval-only')
    if args.limit is not None and args.limit < 1:
        parser.error('--limit must be positive')
    if not args.label.replace('_', '').replace('-', '').isalnum():
        parser.error('invalid label')
    folder = Path(__file__).resolve().parent
    cases = json.loads((folder / args.dataset).read_text(encoding='utf-8'))
    if args.limit:
        cases = cases[:args.limit]
    out = folder / 'results'
    out.mkdir(exist_ok=True)
    stem = args.label + ('_retrieval' if args.retrieval_only else '') + (f'_first{args.limit}' if args.limit else '')
    json_path = out / f'{stem}.json'
    csv_path = out / f'{stem}_review.csv'
    if json_path.exists() or csv_path.exists():
        parser.error(f'{stem} already exists; use another --label to preserve evidence')
    rows = []
    for case in cases:
        row = evaluate(case, args.retrieval_only, args.mode)
        rows.append(row)
        print(f"{row['id']} {row['status']} | retrieval={row['retrieval_hit']} | {row['latency_seconds']:.2f}s", flush=True)
        # 每題完成即存檔，避免中斷後失去紀錄。
        summary = {k: rate(rows, k) for k in ('retrieval_hit', 'action_match', 'citation_hit')}
        summary['mean_latency_seconds'] = round(sum(r['latency_seconds'] for r in rows)/len(rows), 4)
        summary['mean_llm_calls'] = None if args.retrieval_only else round(sum(r['llm_calls'] for r in rows)/len(rows), 4)
        json_path.write_text(json.dumps({'label': args.label, 'model': os.getenv('OLLAMA_MODEL', 'qwen3:4b'),
            'retrieval_only': args.retrieval_only, 'mode': args.mode, 'dataset': args.dataset, 'completed': len(rows), 'planned': len(cases),
            'summary': summary, 'cases': rows}, ensure_ascii=False, indent=2), encoding='utf-8')
    # 語意忠實性及澄清品質需人工核對，不能只靠狀態或來源 ID。
    fields = ['id','category','question','expected_action','expected_answer','required_sources','status','answer','sources','evidence_quotes',
              'retrieval_hit','action_match','citation_hit','latency_seconds','llm_calls','manual_pass','review_note']
    with csv_path.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        for row in rows:
            writer.writerow({**row, 'sources': json.dumps(row['sources'], ensure_ascii=False),
                             'required_sources': json.dumps(row['required_sources'], ensure_ascii=False),
                             'evidence_quotes': json.dumps(row['evidence_quotes'], ensure_ascii=False),
                             'manual_pass': '', 'review_note': ''})
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(json_path)
    print(csv_path)


if __name__ == '__main__':
    main()
