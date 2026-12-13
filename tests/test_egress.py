"""Phase 1 (O5): the running app may reach only loopback and an allow-listed local model host.

These tests do not need a network: a refused connection is refused before any packet is sent, and the allowed case
uses a socket server on 127.0.0.1."""
import os
import re
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from spandan import netguard

ROOT = Path(__file__).resolve().parents[1]
# Modules that may name an outside URL: the one-off model download, the KB source downloader (authoring, not runtime),
# and XML namespace strings that are identifiers, not addresses.
URL_ALLOWED = {'setup_models.py', 'kb/pipeline.py'}
NAMESPACE = re.compile(r'https?://(?:schemas\.openxmlformats\.org|openoffice\.org|www\.w3\.org)/')


class ModelUrlTests(unittest.TestCase):
    def test_loopback_urls_are_allowed(self):
        for url in ('http://127.0.0.1:11434', 'http://localhost:11434', 'http://[::1]:11434', 'http://127.0.0.2:1'):
            self.assertEqual(netguard.check_model_url(url), url)

    def test_other_hosts_are_refused(self):
        for url in ('http://10.0.0.5:11434', 'https://ollama.example.com', 'http://ollama:11434',
                    'http://user:pw@127.0.0.1:11434', 'file:///etc/passwd', 'ftp://127.0.0.1/'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                netguard.check_model_url(url)

    def test_allow_listed_service_name(self):
        with patch.dict(os.environ, {'SPANDAN_ALLOWED_MODEL_HOSTS': 'ollama'}):
            self.assertEqual(netguard.check_model_url('http://ollama:11434'), 'http://ollama:11434')
            with self.assertRaises(ValueError):
                netguard.check_model_url('http://ollama.evil.example:11434')

    def test_local_models_refuse_a_remote_url_at_start_up(self):
        from spandan import models
        with patch.object(models, 'OLLAMA', 'http://203.0.113.7:11434'), self.assertRaises(ValueError):
            models.LocalModels()


class SocketGuardTests(unittest.TestCase):
    def setUp(self):
        netguard.install()

    def tearDown(self):
        netguard.uninstall()

    def test_non_loopback_connection_is_blocked(self):
        attempts = 0
        for address in (('203.0.113.7', 443), ('8.8.8.8', 53), ('2001:db8::1', 80, 0, 0)):
            family = socket.AF_INET6 if ':' in address[0] else socket.AF_INET
            try:
                sock = socket.socket(family, socket.SOCK_STREAM)
            except OSError:
                continue  # no IPv6 in this environment
            attempts += 1
            with self.subTest(address=address), sock, self.assertRaises(netguard.EgressBlocked):
                sock.connect(address)
        self.assertEqual(len(netguard.blocked), attempts)

    def test_connect_ex_is_guarded_too(self):
        with socket.socket() as sock, self.assertRaises(netguard.EgressBlocked):
            sock.connect_ex(('198.51.100.1', 80))

    def test_loopback_connection_is_allowed(self):
        server = socket.socket()
        try:
            server.bind(('127.0.0.1', 0))
        except OSError:
            server.close()
            self.skipTest('loopback is not up in this environment')
        server.settimeout(5)
        server.listen(1)
        accepted = []
        thread = threading.Thread(target=lambda: accepted.append(server.accept()[0].close()))
        thread.start()
        try:
            with socket.socket() as client:
                client.connect(server.getsockname())
            thread.join(5)
        finally:
            server.close()
        self.assertEqual(len(accepted), 1)
        self.assertEqual(netguard.blocked, [])

    def test_httpx_to_an_outside_host_fails_before_sending(self):
        import httpx
        with self.assertRaises(httpx.HTTPError):
            httpx.get('http://203.0.113.7/', timeout=2, trust_env=False)
        self.assertIn(('203.0.113.7', 80), netguard.blocked)

    def test_whole_case_runs_under_the_guard(self):
        """A full scripted case (upload, brief, translation, checks, claims) makes no blocked connection."""
        from fastapi.testclient import TestClient
        from spandan.app import create_app
        from test_claims import WorkflowModels
        with tempfile.TemporaryDirectory() as folder, TestClient(create_app(folder, WorkflowModels)) as client:
            case_id = client.post('/api/cases', files={'file': ('c.txt', b'I saw a red car near the gate.')}).json()['id']
            for _ in range(400):
                if client.get(f'/api/cases/{case_id}/pipeline').json()['waiting']:
                    break
                threading.Event().wait(.03)
            else:
                self.fail('case did not reach an officer gate')
        self.assertEqual(netguard.blocked, [])


class StaticEgressTests(unittest.TestCase):
    def test_runtime_modules_name_no_outside_url(self):
        for path in sorted((ROOT / 'spandan').rglob('*')):
            if path.suffix not in ('.py', '.js', '.html', '.css', '.ps1'):
                continue
            relative = path.relative_to(ROOT / 'spandan').as_posix()
            if relative in URL_ALLOWED:
                continue
            text = NAMESPACE.sub('', path.read_text(encoding='utf-8'))
            for url in re.findall(r'https?://[^\s\'"<>)]+', text):
                host = re.match(r'https?://\[?([^/:\]]+)', url)[1]
                with self.subTest(file=relative, url=url):
                    self.assertTrue(netguard.is_loopback(host), f'{relative} names {url}')

    def test_no_raw_network_imports_outside_the_model_client(self):
        allowed = {'models.py', 'setup_models.py', 'intake.py', 'kb/pipeline.py', 'netguard.py'}
        pattern = re.compile(r'^\s*(?:import|from)\s+(?:requests|urllib\.request|aiohttp|http\.client|httpx|socket)\b', re.M)
        for path in sorted((ROOT / 'spandan').rglob('*.py')):
            relative = path.relative_to(ROOT / 'spandan').as_posix()
            if relative not in allowed:
                with self.subTest(file=relative):
                    self.assertIsNone(pattern.search(path.read_text(encoding='utf-8')))

    def test_compose_keeps_ollama_on_an_internal_network(self):
        text = (ROOT / 'docker-compose.yml').read_text(encoding='utf-8')
        self.assertRegex(text, r'networks:\n  models:\n    internal: true')
        runtime = text.split('\n  spandan:')[0]
        self.assertIn('networks: [models]', runtime)  # the runtime Ollama has no other network
        self.assertIn('SPANDAN_ALLOWED_MODEL_HOSTS: ollama\n', text)
        self.assertIn('profiles: ["setup"]', text.split('ollama-setup:')[1])


if __name__ == '__main__':
    unittest.main()
