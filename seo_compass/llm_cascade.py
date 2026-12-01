"""Multi-Provider LLM Fallback Cascade (Groq -> OpenRouter -> Gemini -> Local Deterministic).

Gracefully handles missing API keys, HTTP 429 rate-limiting, timeouts, and 5xx outages
without crashing brief generation. Caches successful syntheses in `CompassDB`.
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.parse
from typing import Any, TypedDict

from .async_http import AsyncHttpClient, AsyncHttpError, run_async
from .db import CompassDB
from .env_loader import get_env


class CascadeAttempt(TypedDict):
    provider: str
    model: str
    status: str
    latency_ms: int


class CascadeResult(TypedDict):
    provider_used: str
    model_used: str
    editorial_hook: str
    differentiation_angle: str
    section_talking_points: list[str]
    cascade_trace: list[CascadeAttempt]


class LLMCascadeClient:
    """Executes an ordered Groq -> OpenRouter -> Gemini fallback cascade for SEO Brief synthesis."""

    def __init__(self, db: CompassDB | None = None) -> None:
        self.db = db

    def has_any_provider_key(self) -> bool:
        return bool(
            get_env("GROQ_API_KEY")
            or get_env("OPENROUTER_API_KEY")
            or get_env("GEMINI_API_KEY")
        )

    async def synthesize_brief_strategy_async(
        self,
        primary_keyword: str,
        brand_name: str,
        angle: str,
        in_topic_keywords: list[str],
        competitor_h2s: list[str],
    ) -> CascadeResult:
        prompt_sig = hashlib.sha256(
            f"{primary_keyword}|{brand_name}|{angle}|{','.join(in_topic_keywords[:8])}".encode("utf-8")
        ).hexdigest()[:16]
        cache_key = f"llm_brief:v1:{prompt_sig}"
        if self.db is not None:
            cached = self.db.get_cache(cache_key, allow_stale=True)
            if isinstance(cached, dict) and cached.get("provider_used"):
                return cached  # type: ignore[return-value]

        system_msg = (
            "You are a senior SEO Content Strategist. Return ONLY valid JSON with keys: "
            '"editorial_hook" (string, 1-2 sentences), '
            '"differentiation_angle" (string, how to beat generic Top-10 articles), and '
            '"section_talking_points" (array of 3-5 concise bullet strings).'
        )
        user_msg = (
            f"Brand: {brand_name}\n"
            f"Primary Keyword: {primary_keyword}\n"
            f"Editorial Angle: {angle}\n"
            f"In-Topic Concepts to Cover: {', '.join(in_topic_keywords[:10]) or 'none'}\n"
            f"Competitor H2s on SERP: {'; '.join(competitor_h2s[:5]) or 'none'}\n"
            "Produce JSON strategy."
        )

        trace: list[CascadeAttempt] = []
        providers = [
            ("groq", get_env("GROQ_API_KEY"), get_env("GROQ_MODEL", "llama-3.3-70b-versatile")),
            (
                "openrouter",
                get_env("OPENROUTER_API_KEY"),
                get_env("OPENROUTER_MODEL", "meta-llama/llama-3.1-70b-instruct:free"),
            ),
            ("gemini", get_env("GEMINI_API_KEY"), get_env("GEMINI_MODEL", "gemini-2.5-flash")),
        ]

        async with AsyncHttpClient(concurrency=2, default_timeout=9.0) as http:
            for provider_name, api_key, model_name in providers:
                if not api_key:
                    trace.append(
                        {
                            "provider": provider_name,
                            "model": model_name,
                            "status": "skipped_no_key",
                            "latency_ms": 0,
                        }
                    )
                    continue

                t0 = time.monotonic()
                try:
                    raw_json_str = await self._call_provider(
                        http, provider_name, api_key, model_name, system_msg, user_msg
                    )
                    parsed = self._parse_llm_json(raw_json_str)
                    elapsed = int((time.monotonic() - t0) * 1000)
                    trace.append(
                        {
                            "provider": provider_name,
                            "model": model_name,
                            "status": "ok",
                            "latency_ms": elapsed,
                        }
                    )
                    result: CascadeResult = {
                        "provider_used": provider_name,
                        "model_used": model_name,
                        "editorial_hook": str(parsed.get("editorial_hook") or ""),
                        "differentiation_angle": str(parsed.get("differentiation_angle") or ""),
                        "section_talking_points": [
                            str(x) for x in (parsed.get("section_talking_points") or [])[:5]
                        ],
                        "cascade_trace": trace,
                    }
                    if self.db is not None:
                        self.db.set_cache(cache_key, "llm", result, ttl_seconds=172800)
                    return result
                except AsyncHttpError as exc:
                    elapsed = int((time.monotonic() - t0) * 1000)
                    code_lbl = f"http_{exc.status}" if exc.status else "network_error"
                    trace.append(
                        {
                            "provider": provider_name,
                            "model": model_name,
                            "status": code_lbl,
                            "latency_ms": elapsed,
                        }
                    )
                except Exception:
                    elapsed = int((time.monotonic() - t0) * 1000)
                    trace.append(
                        {
                            "provider": provider_name,
                            "model": model_name,
                            "status": "parse_or_runtime_error",
                            "latency_ms": elapsed,
                        }
                    )

        # Deterministic zero-key fallback so brief generation NEVER breaks
        return self._deterministic_fallback(
            primary_keyword, brand_name, angle, in_topic_keywords, trace
        )

    def synthesize_brief_strategy(
        self,
        primary_keyword: str,
        brand_name: str,
        angle: str,
        in_topic_keywords: list[str],
        competitor_h2s: list[str],
    ) -> CascadeResult:
        return run_async(
            self.synthesize_brief_strategy_async(
                primary_keyword, brand_name, angle, in_topic_keywords, competitor_h2s
            )
        )

    async def _call_provider(
        self,
        http: AsyncHttpClient,
        provider: str,
        api_key: str,
        model: str,
        system_msg: str,
        user_msg: str,
    ) -> str:
        if provider == "groq":
            resp = await http.post_json(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json_body={
                    "model": model,
                    "temperature": 0.3,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system_msg},
                        {"role": "user", "content": user_msg},
                    ],
                },
            )
            data = resp.json()
            return str(data["choices"][0]["message"]["content"])

        if provider == "openrouter":
            resp = await http.post_json(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "HTTP-Referer": "https://github.com/Modified242/SEO-Compass",
                    "X-Title": "SEO-Compass",
                },
                json_body={
                    "model": model,
                    "temperature": 0.3,
                    "messages": [
                        {"role": "system", "content": system_msg},
                        {"role": "user", "content": user_msg},
                    ],
                },
            )
            data = resp.json()
            return str(data["choices"][0]["message"]["content"])

        if provider == "gemini":
            qs = urllib.parse.urlencode({"key": api_key})
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?{qs}"
            resp = await http.post_json(
                url,
                json_body={
                    "contents": [{"parts": [{"text": f"{system_msg}\n\n{user_msg}"}]}],
                    "generationConfig": {
                        "temperature": 0.3,
                        "responseMimeType": "application/json",
                    },
                },
            )
            data = resp.json()
            return str(data["candidates"][0]["content"]["parts"][0]["text"])

        raise ValueError(f"Unsupported provider: {provider}")

    @staticmethod
    def _parse_llm_json(raw_text: str) -> dict[str, Any]:
        cleaned = raw_text.strip()
        if cleaned.startswith("```"):
            lines = cleaned.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].startswith("```"):
                lines = lines[:-1]
            cleaned = "\n".join(lines).strip()
        obj = json.loads(cleaned)
        if not isinstance(obj, dict):
            raise ValueError("LLM output is not a JSON object")
        return obj

    @staticmethod
    def _deterministic_fallback(
        primary_keyword: str,
        brand_name: str,
        angle: str,
        in_topic_keywords: list[str],
        trace: list[CascadeAttempt],
    ) -> CascadeResult:
        top_concepts = ", ".join(in_topic_keywords[:4]) or "specific planetary & symbolic correspondences"
        return {
            "provider_used": "local_deterministic",
            "model_used": "rule-engine-v2",
            "editorial_hook": (
                f"Open with a direct, vivid answer to '{primary_keyword}' in the first 60 words, "
                f"immediately grounding the reader in {top_concepts}."
            ),
            "differentiation_angle": (
                f"Outperform generic Sun-sign listicles by weaving verified domain concepts ({top_concepts}) "
                f"with {brand_name}'s interactive tools rather than surface-level clichés."
            ),
            "section_talking_points": [
                f"Define core mechanics of {primary_keyword} clearly for Featured Snippet eligibility.",
                f"Integrate high-signal in-topic entities ({top_concepts}) across dedicated H2 sections.",
                "Bridge conceptual insight into hands-on self-reflection via interactive widget CTAs.",
            ],
            "cascade_trace": trace,
        }
