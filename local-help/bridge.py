#!/usr/bin/env python3
"""Loopback-only companion for AI-kontroll. Python 3 standard library only."""
import argparse
import ipaddress
import json
import secrets
import socket
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ALLOWED_GET = {'/api/v1/models', '/v1/models', '/agent/job', '/agent/history', '/agent/export'}
ALLOWED_POST = {'/api/v1/chat', '/v1/chat/completions', '/api/v1/models/load', '/api/v1/models/unload', '/agent/optimize', '/agent/stop', '/agent/export'}
STATIC = {'/style.css': 'text/css; charset=utf-8', '/app.mjs': 'text/javascript; charset=utf-8', '/api.mjs': 'text/javascript; charset=utf-8', '/optimizer.mjs': 'text/javascript; charset=utf-8'}
STATIC['/history.mjs'] = 'text/javascript; charset=utf-8'
PRIVATE = [ipaddress.ip_network(s) for s in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.0/8')]


def validate_server(value):
    u = urllib.parse.urlsplit(value)
    try:
        address = ipaddress.ip_address(u.hostname or '')
        port = u.port
    except ValueError:
        raise argparse.ArgumentTypeError('Använd en lokal IPv4-adress och port.')
    if u.scheme not in ('http', 'https') or u.username or u.password or u.query or u.fragment or u.path not in ('', '/') or not any(address in n for n in PRIVATE):
        raise argparse.ArgumentTypeError('Ange en lokal IPv4-server, till exempel http://127.0.0.1:1234.')
    if port is not None and not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError('Ogiltig port.')
    return urllib.parse.urlunsplit((u.scheme, u.netloc, '', '', ''))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Bridge(ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self, address, target):
        super().__init__(address, Handler)
        self.target = target
        self.token = secrets.token_urlsafe(32)
        self.origin = f'http://127.0.0.1:{self.server_port}'
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


class Handler(BaseHTTPRequestHandler):
    server_version = 'AI-kontroll'
    sys_version = ''

    def guard(self):
        if self.headers.get('Host') != urllib.parse.urlsplit(self.server.origin).netloc:
            self.json_error(403, 'Ogiltig Host. Öppna panelen via 127.0.0.1.')
            return False
        origin = self.headers.get('Origin')
        if origin and origin != self.server.origin:
            self.json_error(403, 'Den lokala hjälpen accepterar bara sin egen kontrollpanel.')
            return False
        return True

    def send_data(self, code, data, content_type):
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def json_error(self, code, message):
        self.send_data(code, json.dumps({'error': {'message': message}}, ensure_ascii=False).encode(), 'application/json; charset=utf-8')

    def do_GET(self):
        if not self.guard():
            return
        if self.path in ('/', '/index.html'):
            content = (ROOT / 'index.html').read_text('utf-8')
            config = json.dumps({'token': self.server.token, 'target': self.server.target})
            content = content.replace('<script type="module" src="app.mjs"></script>', '<script>globalThis.LOCAL_BRIDGE=' + config + ';</script><script type="module" src="app.mjs"></script>')
            self.send_data(200, content.encode(), 'text/html; charset=utf-8')
        elif self.path in STATIC:
            self.send_data(200, (ROOT / self.path[1:]).read_bytes(), STATIC[self.path])
        elif self.path in ALLOWED_GET:
            self.proxy()
        else:
            self.json_error(404, 'Sökvägen stöds inte.')

    def do_POST(self):
        if not self.guard():
            return
        if self.path not in ALLOWED_POST:
            self.json_error(404, 'Sökvägen stöds inte.')
            return
        self.proxy()

    def do_OPTIONS(self):
        self.json_error(403, 'Åtkomst från andra webbplatser är avstängd.')

    def proxy(self):
        if not secrets.compare_digest(self.headers.get('X-Bridge-Token', ''), self.server.token):
            self.json_error(403, 'Öppna den lokala kontrollpanelen igen för att ansluta.')
            return
        body = None
        if self.command == 'POST':
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 2 * 1024 * 1024:
                    raise ValueError()
                body = self.rfile.read(length)
                json.loads(body)
            except (ValueError, json.JSONDecodeError):
                self.json_error(400, 'Förväntade giltig JSON under 2 MB.')
                return
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
        if self.headers.get('Authorization'):
            headers['Authorization'] = self.headers['Authorization']
        req = urllib.request.Request(self.server.target + self.path, data=body, headers=headers, method=self.command)
        try:
            with self.server.opener.open(req, timeout=590 if body else 10) as response:
                data = response.read(16 * 1024 * 1024 + 1)
                if len(data) > 16 * 1024 * 1024:
                    self.json_error(502, 'API-svaret var för stort.')
                    return
                self.send_data(response.status, data, 'application/json; charset=utf-8')
        except urllib.error.HTTPError as error:
            if 300 <= error.code < 400:
                self.json_error(502, 'API:t försökte omdirigera. Omdirigeringar stöds inte.')
            else:
                self.send_data(error.code, error.read(1024 * 1024), 'application/json; charset=utf-8')
        except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError) as error:
            self.json_error(502, 'Kan inte nå LM Studio. Kontrollera att datorn är vaken, LAN-servern är igång och adressen är rätt. ' + str(error.reason if isinstance(error, urllib.error.URLError) else error))

    def log_message(self, format, *args):
        pass  # Do not log prompts, answers or tokens.


def main():
    parser = argparse.ArgumentParser(description='Öppna AI-kontroll lokalt på MacBooken.')
    parser.add_argument('--server', type=validate_server, default='http://127.0.0.1:1234', help='LM Studios lokala serveradress')
    parser.add_argument('--port', type=int, default=8765, help='Lokal port på MacBooken')
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    try:
        server = Bridge(('127.0.0.1', args.port), args.server)
    except OSError as error:
        parser.exit(1, f'Kunde inte starta hjälpen: {error}\nProva --port 8766 om porten redan används.\n')
    print(f'AI-kontroll: {server.origin}\nLM Studio: {server.target}\nBara tillgänglig på den här datorn. Avsluta med Ctrl+C.', flush=True)
    if not args.no_browser:
        webbrowser.open(server.origin)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nAvslutar.')
    finally:
        server.server_close()


if __name__ == '__main__':
    main()

