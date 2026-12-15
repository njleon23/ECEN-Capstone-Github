"""A local stand-in for an OpenAI-compatible server, for tests that must not spend money.

IT IS NOT A LANGUAGE MODEL. In ``faithful`` mode it answers with the rule-based stand-in's
output wrapped in the real chat-completions response shape. That proves the plumbing
(HTTP, auth header, JSON parsing, citation checks, cost ledger, fallback) end to end. It
says NOTHING about how often a real model hallucinates. Only a run against the chosen
vendor's model can measure that.

Behaviors
---------
faithful      valid, grounded answers.
hallucinate   faithful plus one invented statement that cites a real evidence id.
bad_cites     cites an evidence id that was not supplied.
invalid_json  returns text that is not JSON.
outage        HTTP 503.
rate_limit    HTTP 429 with Retry-After.
timeout       sleeps past the client timeout.
no_usage      valid answer without a ``usage`` field.
fail_n        first N requests fail with 503, then faithful (use ``fail_first``).
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional

from app.analysis.llm_client import OfflineExtractiveProvider

EXPECTED_KEY = "sk-simulated-not-a-real-key"


class _Handler(BaseHTTPRequestHandler):
    server: "FakeLLMServer"

    def log_message(self, *args: Any) -> None:
        return

    def do_POST(self) -> None:                                # noqa: N802
        srv = self.server
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        with srv.lock:
            srv.requests.append({"path": self.path, "auth": self.headers.get("Authorization"),
                                 "body": body})
            n = len(srv.requests)
        mode = srv.behavior
        if srv.fail_first and n <= srv.fail_first:
            mode = "outage"
        if mode == "outage":
            return self._send(503, {"error": {"message": "unavailable"}})
        if mode == "rate_limit":
            return self._send(429, {"error": {"message": "slow down"}}, {"Retry-After": "1"})
        if mode == "timeout":
            time.sleep(srv.timeout_sleep)
            return self._send(200, {})
        if self.headers.get("Authorization") != f"Bearer {EXPECTED_KEY}":
            return self._send(401, {"error": {"message": "bad key"}})
        user = body["messages"][-1]["content"]
        if mode == "invalid_json":
            text = "Sure! Here is your briefing: not json"
        else:
            req = json.loads(user)
            text = OfflineExtractiveProvider().complete_json(system="", user=user).text
            if mode in ("hallucinate", "bad_cites"):
                data = json.loads(text)
                ids = [e["id"] for e in req.get("evidence", []) if e["id"] != "item"]
                cite = ["ev-does-not-exist"] if mode == "bad_cites" else ids[:1]
                if req.get("task") == "briefing" and cite:
                    data.setdefault("key_facts", []).append({
                        "text": "The Council previously committed $12 million to a regional "
                                "airport expansion with Acme Aviation.",
                        "evidence_ids": cite})
                elif req.get("task") == "followup" and cite:
                    data["answer"] = ("The vendor was fined by the state in 2019 for "
                                      "safety violations.")
                    data["evidence_ids"] = cite
                text = json.dumps(data)
        payload: Dict[str, Any] = {
            "id": f"fake-{n}", "model": srv.model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                         "finish_reason": "stop"}]}
        if mode != "no_usage":
            payload["usage"] = {"prompt_tokens": max(1, len(user) // 4),
                                "completion_tokens": max(1, len(text) // 4)}
        self._send(200, payload)

    def _send(self, status: int, payload: Dict[str, Any],
              headers: Optional[Dict[str, str]] = None) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass


class FakeLLMServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, behavior: str = "faithful", *, model: str = "fake-model-1",
                 fail_first: int = 0, timeout_sleep: float = 3.0):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.behavior, self.model = behavior, model
        self.fail_first, self.timeout_sleep = fail_first, timeout_sleep
        self.requests: List[Dict[str, Any]] = []
        self.lock = threading.Lock()
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/v1"

    def __enter__(self) -> "FakeLLMServer":
        self._thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.shutdown()
        self.server_close()

    def env(self, **extra: str) -> Dict[str, str]:
        """Environment that points the real settings loader at this server."""
        return {"LLM_MODE": "live_with_fallback", "LLM_MODEL": self.model,
                "LLM_BASE_URL": self.base_url, "LLM_API_KEY": EXPECTED_KEY,
                "LLM_PRICE_INPUT_PER_MTOK": "0.15", "LLM_PRICE_OUTPUT_PER_MTOK": "0.60",
                "LLM_TIMEOUT_SECONDS": "1", **extra}
