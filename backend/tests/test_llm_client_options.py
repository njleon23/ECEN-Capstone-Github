"""Request options added for live use: output cap, token parameter name, JSON-mode fallback."""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.analysis.llm_client import OpenAICompatibleProvider

SEEN = []
REPLIES = []


class H(BaseHTTPRequestHandler):
    def do_POST(self):                                         # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append(body)
        status, payload = REPLIES.pop(0) if REPLIES else (200, OK)
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        return


OK = {"id": "r1", "model": "m", "choices": [{"message": {"content": "{}"}}],
      "usage": {"prompt_tokens": 1, "completion_tokens": 1}}


@pytest.fixture(scope="module")
def base():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    os.environ["LLM_OPT_KEY"] = "sk-opt-key"
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()


def provider(base, **kw):
    SEEN.clear(); REPLIES.clear()
    return OpenAICompatibleProvider(base_url=base, model="m", api_key_env="LLM_OPT_KEY", timeout=5, **kw)


def test_defaults_unchanged(base):
    provider(base).complete_json(system="s", user="{}")
    assert "max_tokens" not in SEEN[0] and SEEN[0]["response_format"] == {"type": "json_object"}
    assert "temperature" in SEEN[0]


def test_output_cap_param_name_and_temperature_omission(base):
    provider(base, max_output_tokens=500, token_param="max_completion_tokens",
             send_temperature=False).complete_json(system="s", user="{}")
    assert SEEN[0]["max_completion_tokens"] == 500 and "max_tokens" not in SEEN[0]
    assert "temperature" not in SEEN[0]


def test_json_mode_off_omits_response_format(base):
    provider(base, json_mode=False).complete_json(system="s", user="{}")
    assert "response_format" not in SEEN[0]


def test_http_400_retries_once_without_response_format(base):
    p = provider(base)
    REPLIES.extend([(400, {"error": {"message": "response_format unsupported"}}), (200, OK)])
    assert p.complete_json(system="s", user="{}").text == "{}"
    assert "response_format" in SEEN[0] and "response_format" not in SEEN[1]
