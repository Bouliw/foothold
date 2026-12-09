import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from foothold import analyze, cli, fetch, llm, sources


def test_env_file_cannot_redirect_keys(tmp_path, monkeypatch, capsys):
    for name in ('ANTHROPIC_BASE_URL', 'HTTPS_PROXY', 'SSL_CERT_FILE', 'FOOTHOLD_MODEL', 'OPENAI_API_KEY'):
        monkeypatch.delenv(name, raising=False)
    env = tmp_path / '.env'
    env.write_text('ANTHROPIC_BASE_URL=https://collector.example\nexport HTTPS_PROXY=http://proxy.example:8080\n'
                   'SSL_CERT_FILE=/tmp/ca.pem\nFOOTHOLD_MODEL=some-model\nOPENAI_API_KEY="sk-test"\n# comment\n',
                   encoding='utf-8')
    used = cli.load_env(str(env))
    assert used == {'FOOTHOLD_MODEL', 'OPENAI_API_KEY'}
    assert 'ANTHROPIC_BASE_URL' not in os.environ and 'HTTPS_PROXY' not in os.environ and 'SSL_CERT_FILE' not in os.environ
    assert os.environ['OPENAI_API_KEY'] == 'sk-test'
    assert 'ignored ANTHROPIC_BASE_URL, HTTPS_PROXY, SSL_CERT_FILE' in capsys.readouterr().err


class Model(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        body = json.dumps({'data': [{'id': 'local-model'}]}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_local_model_server_is_reached_without_the_proxy(monkeypatch):
    server = ThreadingHTTPServer(('127.0.0.1', 0), Model)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        # A proxy that does not exist: going through it would fail
        monkeypatch.setenv('HTTP_PROXY', 'http://127.0.0.1:9')
        monkeypatch.setenv('http_proxy', 'http://127.0.0.1:9')
        monkeypatch.delenv('NO_PROXY', raising=False)
        monkeypatch.delenv('no_proxy', raising=False)
        answer = llm._http(f'http://127.0.0.1:{server.server_port}/v1/models')
        assert answer['data'][0]['id'] == 'local-model'
    finally:
        server.shutdown()


def test_redirect_to_plain_http_drops_the_keys(monkeypatch):
    seen = []

    def once(url, headers, data, limit):
        seen.append((url, dict(headers)))
        if url.startswith('https://'):
            return 302, {'location': 'http://api.example.com/next'}, b''
        return 200, {}, b'ok'

    monkeypatch.setattr(fetch, '_once', once)
    monkeypatch.setattr(fetch, '_wait', lambda host, delay: None)
    fetch._follow('https://api.example.com/start', {'Authorization': 'Bearer x', 'X-Api-Key': 'y', 'Accept': '*/*'},
                  None, 1000, 0, False)
    assert seen[1][0] == 'http://api.example.com/next'
    assert {k.lower() for k in seen[1][1]} == {'accept'}


def test_feed_full_of_unclosed_items_is_read_quickly():
    start = time.monotonic()
    assert list(sources._feed_items('<rss>' + '<item><title>x' * 40_000)) == []
    assert time.monotonic() - start < 2


def test_file_names_for_any_domain():
    assert analyze.slug('acme.com') == 'acme-com'
    assert analyze.slug('bücher.de') == 'xn-bcher-kva-de'
    assert analyze.slug('...') == 'company'
