"""Synthetic grading regressions. No real profile data or model requests."""
import copy
import hashlib
import json
import unittest

from quality_test import agent, suite_fixture
from quality import canonical, grade, model_payload, summary, validate_suite
from reporting import build_report


def v2_fixture():
    return {
        'format': 'ai-kontroll-quality-v1', 'id': 'synthetic-v2', 'name': 'Synthetic v2',
        'gradingVersion': 2, 'repeats': 1, 'maxTokens': 4096,
        'cases': [{
            'id': 'calendar', 'name': 'Calendar and work share', 'weight': 1,
            'system': 'Return documented calendar months and work share separately.',
            'prompt': 'Six calendar months testing at 50 percent working time.',
            'schema': {'type': 'object', 'properties': {
                'months': {'type': 'integer'}, 'percent': {'type': 'integer'},
                'support': {'type': 'string', 'minLength': 1}},
                'required': ['months', 'percent', 'support'], 'additionalProperties': False},
            'expectedResponse': {'months': 6, 'percent': 50, 'support': 'SECRET_REFERENCE'},
            'rubric': [
                {'label': 'Calendar', 'path': '/months', 'kind': 'equals',
                 'expected': 6, 'category': 'timeAndRules', 'critical': True},
                {'label': 'Work share', 'path': '/percent', 'kind': 'equals',
                 'expected': 50, 'category': 'facts', 'critical': True},
                {'label': 'SECRET_MANUAL', 'path': '/support', 'kind': 'manual',
                 'category': 'timeAndRules', 'expected': 'Calendar does not shrink with work share.'}]}]}


class QualityV2Test(unittest.TestCase):
    def setUp(self):
        self.source = v2_fixture()
        self.suite = validate_suite(self.source)
        self.case = self.suite['cases'][0]

    def answer(self, **changes):
        return json.dumps({'months': 6, 'percent': 50, 'support': 'Six months at 50 percent.', **changes})

    def test_three_categories_and_manual_text_cannot_approve_wrong_meaning(self):
        result = grade(self.answer(support='Six months at 50 percent means only three calendar months.'), self.case)
        self.assertEqual(result['score'], 100)
        self.assertEqual(result['scoreKind'], 'automated_only')
        self.assertEqual(result['semanticApproval'], 'pending_manual_review')
        self.assertTrue(result['manualReviewPending'])
        self.assertEqual(result['manualReviewCount'], 1)
        manual = result['checks'][-1]
        self.assertIsNone(manual['passed'])
        self.assertEqual(manual['points'], 0)
        self.assertFalse(manual['heuristic'])
        self.assertEqual(set(result['categoryScores']), {'format', 'facts', 'timeAndRules'})
        self.assertEqual(result['categoryScores']['timeAndRules']['manualPending'], 1)
        wrong = grade(self.answer(months=3), self.case)
        self.assertEqual(wrong['categoryScores']['timeAndRules']['score'], 0)
        self.assertEqual(wrong['categoryScores']['facts']['score'], 100)
        self.assertEqual(wrong['categoryScores']['format']['score'], 100)
        self.assertEqual(wrong['criticalFailures'], 1)

    def test_json_and_factual_failures_are_reported_in_their_own_category(self):
        wrong_fact = grade(self.answer(percent=100), self.case)
        self.assertEqual(wrong_fact['categoryScores']['facts']['score'], 0)
        self.assertEqual(wrong_fact['categoryScores']['timeAndRules']['score'], 100)
        wrong_json = grade('```json\n' + self.answer() + '\n```', self.case)
        self.assertEqual(wrong_json['categoryScores']['format']['score'], 0)
        self.assertEqual(wrong_json['categoryScores']['facts']['score'], 100)
        self.assertFalse(wrong_json['strictJson'])

    def test_no_keyword_scoring_or_automatic_points_for_manual_review(self):
        for mutation in (
            {'kind': 'concepts', 'groups': [['six months']]},
            {'kind': 'absent', 'terms': ['three months']},
            {'review': True}, {'category': 'invalid'}, {'points': 1}, {'critical': True},
        ):
            with self.subTest(mutation=mutation):
                source = copy.deepcopy(self.source)
                source['cases'][0]['rubric'][-1].update(mutation)
                with self.assertRaises(ValueError): validate_suite(source)
        del self.source['cases'][0]['rubric'][0]['category']
        with self.assertRaises(ValueError): validate_suite(self.source)

    def test_hash_and_export_keep_exact_source_and_never_send_facit_to_model(self):
        before = copy.deepcopy(self.source)
        validate_suite(self.source)
        self.assertEqual(self.source, before)
        self.assertEqual(self.suite['hash'], hashlib.sha256(canonical(before).encode()).hexdigest())
        body = model_payload(self.case, 'synthetic-model', 4096, reasoning='off')
        self.assertNotIn('SECRET_', json.dumps(body))
        self.assertNotIn('expectedResponse', json.dumps(body))
        self.assertNotIn('_gradingVersion', json.dumps(body))
        self.assertEqual(body['reasoning_effort'], 'none')
        row = {'caseId': 'calendar', 'elapsed': 1, **grade(self.answer(), self.case)}
        job = {'id': 'synthetic', **agent.Service.quality_header(self.suite, 'off'),
               'results': [row], 'quality': summary([row], self.suite, 384)}
        self.assertEqual(job['protocol'], 'quality-v2-schema-off-reasoning')
        report = build_report([job])
        self.assertEqual(report['runs'][0]['gradingVersion'], 2)
        self.assertIsNone(report['runs'][0]['results'][0]['checks'][-1]['passed'])
        self.assertEqual(report['suites'][self.suite['hash']], before)
        self.assertEqual(validate_suite(report['suites'][self.suite['hash']])['hash'], self.suite['hash'])

    def test_summary_separates_technical_completion_from_semantic_review(self):
        row = {'caseId': 'calendar', 'elapsed': 1, **grade(self.answer(), self.case)}
        result = summary([row], self.suite, 384)
        self.assertTrue(result['comparable'])
        self.assertEqual(result['score'], 100)
        self.assertEqual(result['semanticApproval'], 'pending_manual_review')
        self.assertEqual(result['categoryScores']['format']['score'], 100)
        self.assertFalse(summary([row], self.suite, 383)['comparable'])
        empty = summary([], self.suite)
        self.assertFalse(empty['comparable'])
        self.assertEqual(empty['categoryScores']['timeAndRules']['score'], 0)
        self.assertEqual(empty['semanticApproval'], 'not_manually_reviewed')

    def test_manual_only_categories_do_not_invent_an_automatic_score(self):
        self.source['cases'][0]['rubric'] = [
            {**self.source['cases'][0]['rubric'][-1], 'category': 'facts'}]
        suite = validate_suite(self.source)
        row = {'caseId': 'calendar', 'elapsed': 1, **grade(self.answer(), suite['cases'][0])}
        self.assertIsNone(row['categoryScores']['facts']['score'])
        total = summary([row], suite)
        self.assertIsNone(total['categoryScores']['facts']['score'])
        self.assertEqual(total['categoryScores']['facts']['manualPending'], 1)

    def test_legacy_grading_and_protocol_are_unchanged(self):
        old = suite_fixture()
        old['cases'][0]['_gradingVersion'] = 2  # Input cannot select internal grader mode.
        suite = validate_suite(old)
        result = grade('{"count":6,"status":"okänt"}', suite['cases'][0])
        self.assertEqual(result['score'], 100)
        self.assertNotIn('scoreKind', result)
        self.assertNotIn('categoryScores', result)
        header = agent.Service.quality_header(suite, 'off')
        self.assertEqual(header['protocol'], 'quality-v1-schema-off-reasoning')
        self.assertNotIn('gradingVersion', header)

    def test_known_short_total_unknown_total_and_invented_evidence(self):
        for known, expected_status in ((True, 'ej uppfyllt'), (False, 'okänt')):
            source = v2_fixture()
            case = source['cases'][0]
            case['schema'] = {'type': 'object', 'properties': {
                'known': {'type': 'boolean'}, 'months': {'type': 'integer'},
                'required': {'type': 'integer'}, 'status': {'type': 'string'},
                'evidence': {'type': 'array', 'items': {'type': 'string'}}},
                'required': ['known', 'months', 'required', 'status', 'evidence'], 'additionalProperties': False}
            values = {'known': known, 'months': 6, 'required': 24, 'status': expected_status, 'evidence': ['T1']}
            case['rubric'] = [{'label': key, 'path': '/' + key, 'kind': 'equals', 'expected': value,
                              'category': 'timeAndRules' if key in ('required', 'status') else 'facts',
                              'critical': True} for key, value in values.items()]
            checked = validate_suite(source)['cases'][0]
            self.assertEqual(grade(json.dumps(values), checked)['score'], 100)
            wrong = {**values, 'status': 'okänt' if known else 'ej uppfyllt'}
            self.assertEqual(grade(json.dumps(wrong), checked)['criticalFailures'], 1)
        # No professional test evidence: employer, education or programming is insufficient.
        case['rubric'][-1]['expected'] = []
        case['rubric'][1]['expected'] = 0
        checked = validate_suite(source)['cases'][0]
        fabricated = {**values, 'months': 30, 'evidence': ['PROGRAMMING']}
        result = grade(json.dumps(fabricated), checked)
        self.assertEqual(result['criticalFailures'], 2)
        self.assertLess(result['categoryScores']['facts']['score'], 100)


if __name__ == '__main__': unittest.main()
