"""Run from BackEnd: python -m scripts.benchmark_news_semantic [--exact-only]."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
from unittest.mock import patch

from app.modules.news import semantic_retrieval as retrieval

FIXTURE = Path(__file__).resolve().parents[1] / 'tests' / 'fixtures' / 'news_semantic_staged.json'


def evaluate(enabled, cases):
    totals = Counter()
    rows = []
    successful = attempted = 0
    real_embed = retrieval._embed

    def observe(inputs):
        nonlocal successful, attempted
        attempted += 1
        vectors = real_embed(inputs)
        successful += vectors is not None
        return vectors

    with patch.dict(os.environ, {retrieval.ENABLE_ENV: str(int(enabled))}), patch.object(retrieval, '_embed', observe):
        for case in cases:
            labels = {row[0]: row[4] for row in case['candidates']}
            candidates = [dict(id=row_id, ticker=ticker, event_date=day, text=text)
                          for row_id, ticker, day, text, _ in case['candidates']]
            gold = {row_id for row_id, label in labels.items() if label == 'same-event'}
            found = [row['id'] for row in retrieval.rank_semantic(
                case['query'], candidates, ticker=case['ticker'], event_date=case['event_date'],
            )]
            false = [labels[row_id] for row_id in found if row_id not in gold]
            totals.update({'true_positive': len(set(found) & gold), 'false_positive': len(false),
                           'false_negative': len(gold - set(found)), 'empty_no_hit': int(not gold and not found)})
            totals.update(f'false_{label}' for label in false)
            rows.append({'case': case['id'], 'gold': sorted(gold), 'found': found, 'false': false})
    if enabled and (attempted == 0 or successful != attempted):
        return None, {'successful': successful, 'attempted': attempted}
    tp, fp, fn = (totals[key] for key in ('true_positive', 'false_positive', 'false_negative'))
    return {
        'counts': dict(totals), 'precision': tp / (tp + fp) if tp + fp else None,
        'recall': tp / (tp + fn) if tp + fn else None, 'cases': rows,
    }, {'successful': successful, 'attempted': attempted}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exact-only', action='store_true', help='do not access Ollama')
    args = parser.parse_args()
    cases = json.loads(FIXTURE.read_text(encoding='utf-8'))
    exact, _ = evaluate(False, cases)
    report = {'model': retrieval.MODEL, 'model_digest': retrieval.MODEL_DIGEST, 'threshold': retrieval.MIN_COSINE,
              'fixture_cases': len(cases), 'fixture_labels': dict(Counter(
                  candidate[4] for case in cases for candidate in case['candidates'])), 'exact': exact}
    if args.exact_only:
        report['status'] = 'exact-only'
        code = 0
    else:
        hybrid, batches = evaluate(True, cases)
        report.update(hybrid=hybrid, embedding_batches=batches)
        if hybrid is None:
            report['status'] = 'blocked: at least one required batch did not receive local embeddings'
            code = 2
        else:
            exact_hits_retained = all(set(before['found']) & set(before['gold']) <= set(after['found'])
                                      for before, after in zip(exact['cases'], hybrid['cases']))
            passes = (hybrid['counts']['true_positive'] > exact['counts']['true_positive']
                      and hybrid['counts']['false_positive'] == 0 and exact_hits_retained)
            report['status'] = 'pass' if passes else 'precision gate failed'
            code = int(not passes)
    print(json.dumps(report, indent=2))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
