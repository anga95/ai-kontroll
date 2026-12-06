import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'windows-agent'))
from experiment import request_payload, response_row, scheduled_cases, strata_request, strata_response_row, verify_strata_profile


class ExperimentTest(unittest.TestCase):
    def test_plain_strata_mode_probe_keeps_budget_and_thinking_without_schema_gate(self):
        original = request_payload({'system': 'system', 'prompt': 'neutral probe', 'schema': {'type': 'object'}},
                                   'strata', 256, 'on')
        probe = strata_request(original, structured=False)
        self.assertNotIn('text', probe)
        self.assertEqual(probe['max_output_tokens'], 256)
        self.assertEqual(probe['reasoning'], {'effort': 'high'})
        self.assertEqual(probe['input'], original['messages'])
        self.assertIn('text', strata_request(original))

    def test_extended_thinking_control_preserves_original_source_messages(self):
        case = {'system': 'source rules', 'prompt': 'source data', 'schema': {'type': 'object'}}
        off = request_payload(case, 'model', 8192, 'off', False)
        on = request_payload(case, 'model', 8192, 'on', True)
        self.assertEqual(off['messages'], on['messages'])
        self.assertEqual(off['chat_template_kwargs'], {'enable_thinking': False})
        self.assertEqual(on['chat_template_kwargs'], {'enable_thinking': True})
        self.assertEqual(on['max_tokens'], off['max_tokens'])

    def test_strata_rejects_wrong_compression_or_unverified_server_identity(self):
        loader = {'status': 'ready', 'jsonschemaVersion': '4', 'profile': 'strata-iq2',
                  'config': {'model_name': 'qwen-iq2'}}
        health = {'model': 'qwen-iq2'}
        verify_strata_profile(loader, health, 'strata-iq2')
        with self.assertRaises(ValueError): verify_strata_profile(loader, health, 'strata')
        with self.assertRaises(ValueError): verify_strata_profile(loader, {'model': 'swift-iq2'}, 'strata-iq2')

    def test_facit_is_not_sent_to_either_backend(self):
        case = {'system': 'System', 'prompt': 'User input',
                'schema': {'type': 'object'}, 'expectedResponse': 'SECRET_REFERENCE',
                'rubric': ['SECRET_RUBRIC'], 'reviewGuide': 'SECRET_GUIDE'}
        payload = request_payload(case, 'model', 4096, 'off')
        self.assertEqual(payload['messages'], [{'role': 'system', 'content': 'System'}, {'role': 'user', 'content': 'User input'}])
        self.assertEqual(payload['reasoning_effort'], 'none')
        self.assertNotIn('SECRET', str(payload))

    def test_reasoning_text_is_retained_for_review(self):
        raw = {'choices': [{'message': {'content': '{}', 'reasoning_content': 'thinking'}, 'finish_reason': 'stop'}],
               'usage': {'prompt_tokens': 10, 'completion_tokens': 30, 'completion_tokens_details': {'reasoning_tokens': 20}}}
        row = response_row(raw, 2, {'model': 'test'})
        self.assertEqual(row['reasoningTokens'], 20)
        self.assertEqual(row['reasoningText'], 'thinking')
        self.assertEqual(row['outputTokensPerApiSecond'], 15)

    def test_strata_responses_preserves_prompt_schema_and_generation_budget(self):
        case = {'system': 'system', 'prompt': 'source', 'schema': {'type': 'object'},
                'expectedResponse': 'SECRET', 'rubric': ['SECRET']}
        original = request_payload(case, 'strata', 8192, 'on')
        payload = strata_request(original)
        self.assertEqual(payload['input'], original['messages'])
        self.assertEqual(payload['text']['format']['schema'], case['schema'])
        self.assertEqual(payload['max_output_tokens'], 8192)
        self.assertEqual(payload['reasoning'], {'effort': 'high'})
        self.assertNotIn('SECRET', str(payload))

    def test_strata_uses_reported_reasoning_count_and_never_fills_missing_with_zero(self):
        raw = {'status': 'completed', 'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': '{}'}]}],
               'usage': {'input_tokens': 10, 'output_tokens': 15}}
        self.assertIsNone(strata_response_row(raw, 1, {})['reasoningTokens'])
        raw['usage']['output_tokens_details'] = {'reasoning_tokens': 0}
        self.assertEqual(strata_response_row(raw, 1, {})['reasoningTokens'], 0)
        raw['usage']['output_tokens_details']['reasoning_tokens'] = 7
        raw['output'].append({'type': 'reasoning', 'summary': [{'text': 'thinking'}]})
        row = strata_response_row(raw, 1, {})
        self.assertEqual(row['reasoningTokens'], 7)
        self.assertEqual(row['reasoningText'], 'thinking')

    def test_stability_does_not_start_another_request_after_deadline(self):
        clock = [0]
        schedule = scheduled_cases(['a', 'b'], 5, lambda: clock[0])
        self.assertEqual(next(schedule), ('a', 1))
        clock[0] = 2
        self.assertEqual(next(schedule), ('b', 1))
        clock[0] = 4
        self.assertEqual(next(schedule), ('a', 2))
        clock[0] = 8
        with self.assertRaises(StopIteration): next(schedule)

    def test_quality_suite_is_not_repeated_automatically(self):
        self.assertEqual(list(scheduled_cases(['a', 'b'])), [('a', 1), ('b', 1)])


if __name__ == '__main__': unittest.main()
