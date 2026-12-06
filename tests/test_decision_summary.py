import json
import unittest
from unittest.mock import patch


DAILY = {'status': 'available', 'session_date': '2026-12-04', 'prior_sessions': 20,
         'required_prior_sessions': 20, 'relation': 'above', 'volume_meets_threshold': True,
         'relative_volume': 1.8, 'close': 126, 'prior_high': 123.2, 'prior_low': 73.85}


class DecisionTests(unittest.TestCase):
    def test_mixed_distinguishes_evidence_conflicts_from_model_choice(self):
        from app.modules.research.decision_summary import summarize_decision
        examples = [
            ('inside', 20.03, {'category': 'bearish', 'similarity': 'close'}, 'mixed', 'opposing_visual'),
            ('below', 20.03, None, 'mixed', 'opposing_range'),
            ('inside', 20.03, None, 'mixed', 'model_mixed'),
            ('inside', 20.03, None, 'bearish', 'model_disagrees'),
            ('inside', .2, None, 'mixed', 'momentum_below_threshold'),
            ('above', .2, None, 'mixed', 'range_without_volume'),
        ]
        for relation, momentum, pattern, model_choice, reason in examples:
            with self.subTest(reason=reason), patch('app.modules.research.decision_summary.ask_nimble') as ask:
                scores = dict.fromkeys(('bullish', 'bearish', 'mixed'), .05)
                scores[model_choice] = .90
                ask.return_value = {'type': 'choice', 'choice': model_choice, 'probabilities': scores}
                result = summarize_decision({**DAILY, 'relation': relation, 'volume_meets_threshold': False,
                                             'five_session_return_pct': momentum}, pattern, [], timeout=30)
                self.assertEqual(result['label'], 'mixed')
                self.assertIsNone(result['score'])
                self.assertEqual(result['mixed_detail'], {'cause': reason, 'direction': 'bullish' if momentum >= 1 else None,
                                                          'model_choice': model_choice, 'confirmed_range': False})

    def test_inside_range_can_have_a_directional_lean_without_confirming_a_break(self):
        from app.modules.research.decision_summary import summarize_decision
        for label, momentum, context in [('bullish', 3.2, 'bullish'), ('bearish', -3.2, 'bearish')]:
            scores = dict.fromkeys(('bullish', 'bearish', 'mixed'), .05)
            scores[label] = .9
            with self.subTest(label=label), patch('app.modules.research.decision_summary.ask_nimble', return_value={
                'type': 'choice', 'choice': label, 'probabilities': scores,
            }):
                result = summarize_decision({**DAILY, 'relation': 'inside', 'volume_meets_threshold': False,
                                             'five_session_return_pct': momentum},
                                            {'category': context, 'similarity': 'close'}, [], timeout=30)
            self.assertEqual(result, {'label': label, 'reason': 'momentum_lean', 'score': 90})

    def test_momentum_cannot_override_an_opposing_range_break_or_visual_match(self):
        from app.modules.research.decision_summary import summarize_decision
        answer = {'type': 'choice', 'choice': 'bullish', 'probabilities': {'bullish': .9, 'bearish': .05, 'mixed': .05}}
        for relation, pattern in [('below', None), ('inside', {'category': 'bearish', 'similarity': 'close'})]:
            with self.subTest(relation=relation), patch('app.modules.research.decision_summary.ask_nimble', return_value=answer):
                result = summarize_decision({**DAILY, 'relation': relation, 'volume_meets_threshold': False,
                                             'five_session_return_pct': 3.2}, pattern, [], timeout=30)
            self.assertEqual((result['label'], result['reason'], result['score']), ('mixed', 'direction_unconfirmed', None))

    def test_limited_history_never_calls_model_or_shows_score(self):
        from app.modules.research.decision_summary import summarize_decision
        with patch('app.modules.research.decision_summary.ask_nimble') as ask:
            result = summarize_decision({**DAILY, 'status': 'limited', 'prior_sessions': 10},
                                        {'category': 'bullish'}, [], timeout=30)
        ask.assert_not_called()
        self.assertEqual(result, {'label': 'insufficient_data', 'reason': 'short_history', 'score': None})

    def test_model_choice_uses_validated_distribution_and_only_grounded_inputs(self):
        from app.modules.research.decision_summary import summarize_decision
        for label, relation in [('bullish', 'above'), ('bearish', 'below')]:
            with self.subTest(label=label), patch('app.modules.research.decision_summary.ask_nimble') as ask:
                probabilities = dict.fromkeys(('bullish', 'bearish', 'mixed'), .04)
                probabilities[label] = .92
                ask.return_value = {'type': 'choice', 'choice': label, 'probabilities': probabilities}
                result = summarize_decision({**DAILY, 'relation': relation},
                    {'category': label, 'similarity': 'close', 'visual_basis': 'Never pass this'}, [
                        {'relevance':'industry', 'kind':'reported', 'evidence_field':'excerpt', 'evidence':'Industry text'},
                        {'relevance':'direct', 'kind':'analysis', 'evidence_field':'title', 'evidence':'Headline text'},
                        {'relevance':'direct', 'kind':'reported', 'evidence_field':'excerpt', 'evidence':'Issuer excerpt'},
                    ], timeout=30)
                self.assertEqual(result, {'label': label, 'reason': 'model_choice', 'score': 92})
                state = json.dumps(ask.call_args.args[0])
                self.assertIn('Issuer excerpt', state)
                for text in ('Industry text', 'Headline text', 'Never pass this'):
                    self.assertNotIn(text, state)

    def test_weak_volume_or_opposite_close_cannot_be_confirmed_by_model(self):
        from app.modules.research.decision_summary import summarize_decision
        for changes in ({'volume_meets_threshold': False}, {'relation': 'below'}):
            with patch('app.modules.research.decision_summary.ask_nimble', return_value={
                'type':'choice', 'choice':'bullish', 'probabilities':{'bullish':.92,'bearish':.04,'mixed':.04},
            }):
                result = summarize_decision({**DAILY, **changes}, None, [], timeout=30)
            self.assertEqual((result['label'], result['reason'], result['score']), ('mixed', 'direction_unconfirmed', None))

    def test_invalid_model_score_or_unavailable_returns_no_decision(self):
        from app.modules.research.decision_summary import summarize_decision
        for reply in (None, {'type':'choice','choice':'bullish','probabilities':{'bullish':float('nan'),'bearish':0,'mixed':0}}):
            with patch('app.modules.research.decision_summary.ask_nimble', return_value=reply):
                result = summarize_decision(DAILY, None, [], timeout=30)
            self.assertEqual(result, {'label':'unavailable', 'reason':'model_unavailable', 'score':None})
