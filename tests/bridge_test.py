import importlib.util
import json
import re
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

spec = importlib.util.spec_from_file_location('bridge', Path(__file__).parent.parent / 'local-help/bridge.py')
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)

class Mock(BaseHTTPRequestHandler):
    received = []
    def log_message(self, *_): pass
    def do_GET(self):
        self.send_response(200); self.end_headers()
        self.wfile.write(json.dumps({'models': [{'type': 'llm', 'key': 'qwen3-8b'}]}).encode())
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        Mock.received.append((self.path, body, self.headers.get('Authorization')))
        self.send_response(200); self.end_headers()
        data = {'output': [{'type': 'message', 'content': 'Svar från native'}], 'stats': {'input_tokens': 24, 'total_output_tokens': 60}} if self.path == '/api/v1/chat' else {'choices': [{'message': {'content': 'Svar från OpenAI'}}], 'usage': {'prompt_tokens': 24, 'completion_tokens': 60}}
        self.wfile.write(json.dumps(data).encode())

class BridgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = ThreadingHTTPServer(('127.0.0.1', 0), Mock)
        cls.server = bridge.Bridge(('127.0.0.1', 0), f'http://127.0.0.1:{cls.api.server_port}')
        for s in (cls.api, cls.server): threading.Thread(target=s.serve_forever, daemon=True).start()
    @classmethod
    def tearDownClass(cls):
        for s in (cls.api, cls.server): s.shutdown(); s.server_close()
    def call(self, path, payload=None, headers=None):
        h = {'X-Bridge-Token': self.server.token, **(headers or {})}
        if payload is not None: h['Content-Type'] = 'application/json'
        req = urllib.request.Request(self.server.origin + path, data=json.dumps(payload).encode() if payload is not None else None, headers=h)
        return urllib.request.urlopen(req, timeout=3)
    def test_limited_loopback_and_local_secret(self):
        self.assertEqual(self.server.server_address[0], '127.0.0.1')
        with self.call('/') as response:
            page = response.read().decode()
            self.assertIn('globalThis.LOCAL_BRIDGE=', page)
            self.assertIn(self.server.token, page)
        with self.assertRaises(urllib.error.HTTPError) as e: self.call('/api/v1/models', headers={'X-Bridge-Token': ''})
        self.assertEqual(e.exception.code, 403)
    def test_apis_and_token_forwarding(self):
        with self.call('/api/v1/models') as r: self.assertEqual(json.load(r)['models'][0]['key'], 'qwen3-8b')
        for path in ('/api/v1/chat', '/v1/chat/completions', '/api/v1/models/load', '/api/v1/models/unload', '/agent/optimize', '/agent/stop'):
            with self.call(path, {'input': 'Test'}, {'Authorization': 'Bearer demo'}) as r: self.assertEqual(r.status, 200)
        self.assertEqual(Mock.received[-1][2], 'Bearer demo')
    def test_external_origin_and_arbitrary_routes_blocked(self):
        for path, headers, code in [('/api/v1/models', {'Origin': 'https://example.com'}, 403), ('/api/v1/models', {'Host': 'evil.example'}, 403), ('/api/v1/models/download', {}, 404), ('/../bridge.py', {}, 404)]:
            with self.assertRaises(urllib.error.HTTPError) as e: self.call(path, headers=headers)
            self.assertEqual(e.exception.code, code)
    def test_invalid_targets(self):
        for value in ('https://example.com', 'http://8.8.8.8', 'http://u:p@192.168.0.1', 'http://192.168.0.1?x=1'):
            with self.assertRaises(Exception): bridge.validate_server(value)
        self.assertEqual(bridge.validate_server('http://10.0.0.12:1234/'), 'http://10.0.0.12:1234')

if __name__ == '__main__': unittest.main()
