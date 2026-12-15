"""Shared setup for the LLM validation scripts (spring tests 21 to 24).

Everything runs on FICTIONAL data (the same agenda and sources as the stage demos).
Two ways to choose the provider:

  --simulate   a local fake server (see fake_llm_server.py). Proves plumbing only.
  (default)    the server environment: LLM_MODE, LLM_MODEL, LLM_BASE_URL, price
               variables and the key variable. This is the run that counts as evidence.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Dict, Iterator, List, Mapping, Optional, Tuple

from app.analysis.llm import InMemoryLedger, LLMSettings, ProviderBundle, build_providers
from app.analysis.pipeline import AnalysisPipeline, InMemoryAudit
from demos._common import agenda_items, retriever_with_samples
from validation.fake_llm_server import FakeLLMServer

SECRET_ENV_NAMES = ("LLM_API_KEY",)


@contextmanager
def provider_env(simulate: bool, behavior: str = "faithful", **server_kw) -> Iterator[Tuple[Mapping[str, str], Optional[FakeLLMServer]]]:
    if simulate:
        with FakeLLMServer(behavior, **server_kw) as srv:
            env = {**os.environ, **srv.env()}
            yield env, srv
    else:
        yield os.environ, None


def make_pipeline(env: Mapping[str, str], ledger=None):
    settings = LLMSettings.from_env(env)
    if not settings.live:
        raise SystemExit("LLM_MODE is offline. Set LLM_MODE=live or live_with_fallback "
                         "(or pass --simulate) to run this test.")
    # The provider reads the key from the process environment at call time.
    for name in {settings.api_key_env}:
        if env.get(name):
            os.environ[name] = env[name]
    bundle = build_providers(settings, ledger or InMemoryLedger())
    audit = InMemoryAudit()
    pipeline = AnalysisPipeline(retriever_with_samples(), bundle.primary, audit=audit,
                                gen_config=bundle.gen_config,
                                fallback_provider=bundle.fallback)
    return bundle, pipeline, audit


def real_items(limit: Optional[int] = None):
    """Non-procedural agenda items from the sample agenda."""
    from app.analysis.scoring import is_procedural
    items = [i for i in agenda_items() if not is_procedural(i)]
    return items[:limit] if limit else items


def show(label: str, ok: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f" - {detail}" if detail else ""))
    return ok
