"""Small client for the competition's OpenAI-compatible proxy."""

from __future__ import annotations

import json
import math
import os
import sys
import time
import threading
from collections import Counter
from dataclasses import dataclass
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


class ModelError(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def env(*names: str, default: str = "") -> str:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value and value != name and value != "${" + name + "}":
            return value
    return default


def integer(name: str, default: int, lo: int, hi: int) -> int:
    try:
        return min(hi, max(lo, int(env(name, default=str(default)))))
    except ValueError:
        return default


def floating(name: str, default: float, lo: float, hi: float) -> float:
    try:
        value = float(env(name, default=str(default)))
        return min(hi, max(lo, value)) if math.isfinite(value) else default
    except ValueError:
        return default


def warn(message: str):
    print(message, file=sys.stderr, flush=True)


@dataclass(frozen=True)
class Settings:
    base: str = ""
    key: str = ""
    model: str = ""
    embedding: str = ""
    reranker: str = ""
    workers: int = 6
    candidate_count: int = 36
    context_count: int = 14
    reranker_top_n: int = 6
    tokens: int = 1600
    temperature: float = 0.0
    timeout: int = 32
    review: str = "all"
    thinking: str = "disabled"
    json_mode: bool = True
    chunk_chars: int = 1650

    @classmethod
    def from_env(cls):
        emb = env("EMB_MODEL")
        rerank = env("RERANKER_MODEL")
        review = env("RAG_VERIFY", default="all").lower()
        return cls(
            base=env("LLM_BASE_URL", "OPENAI_BASE_URL", "BASE_URL").rstrip("/"),
            key=env("LLM_API_KEY", "OPENAI_API_KEY"),
            model=env("LLM_MODEL", "OPENAI_MODEL", "GEN_MODEL"),
            embedding=emb if env("RAG_EMBEDDINGS", default="1") != "0" else "",
            reranker=rerank if env("RAG_RERANK", default="0") == "1" else "",
            workers=integer("MAX_WORKERS", 6, 1, 8),
            candidate_count=max(24, min(64, integer("TOP_K", 12, 1, 64) * 3)),
            context_count=integer("RAG_CONTEXT_K", 14, 7, 24),
            reranker_top_n=integer("RERANKER_TOP_N", 6, 1, 16),
            tokens=integer("MAX_TOKENS", 1600, 64, 8192),
            temperature=floating("TEMPERATURE", 0.0, 0.0, 2.0),
            timeout=integer("RAG_REQUEST_TIMEOUT", 32, 2, 90),
            review=review if review in {"auto", "all", "off"} else "all",
            thinking=env("RAG_THINKING", default="disabled"),
            json_mode=env("RAG_JSON_MODE", default="1") != "0",
            chunk_chars=integer("RAG_CHUNK_CHARS", 1650, 900, 2400),
        )

    @property
    def configured(self):
        return bool(self.base and self.key and self.model)


class Proxy:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.metrics = Counter()
        self._lock = threading.Lock()
        self._unsupported_options = False
        self._disabled = set()

    def count(self, key: str):
        with self._lock:
            self.metrics[key] += 1

    def request(self, endpoint: str, payload: dict, deadline: float,
                *, attempts: int = 2, timeout: float | None = None) -> dict:
        settings = self.settings
        if endpoint in self._disabled:
            raise ModelError(f"{endpoint}: сервис отключён после ошибки")
        if not settings.configured:
            raise ModelError("Отсутствуют параметры прокси или модели")
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()
        req = Request(settings.base + endpoint, data=body, headers={
            "Authorization": "Bearer " + settings.key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        })
        opener = build_opener(NoRedirect)
        for attempt in range(attempts):
            remaining = deadline - time.monotonic()
            if remaining <= 0.3:
                raise ModelError("Исчерпан бюджет времени")
            try:
                self.count(endpoint + ":requests")
                with opener.open(req, timeout=min(timeout or settings.timeout, remaining)) as res:
                    value = json.loads(res.read(18 * 1024 * 1024))
                    if not isinstance(value, dict):
                        raise ModelError("Неожиданный ответ прокси")
                    return value
            except HTTPError as exc:
                code = exc.code
                exc.close()
                self.count(endpoint + f":HTTP_{code}")
                if endpoint != "/chat/completions" and code in {400, 401, 403, 404, 422, 500, 502, 503, 504}:
                    self._disabled.add(endpoint)
                if code not in {408, 429, 500, 502, 503, 504} or attempt + 1 == attempts:
                    raise ModelError(f"{endpoint}: HTTP {code}") from None
            except (URLError, TimeoutError, OSError, HTTPException) as exc:
                self.count(endpoint + ":network_error")
                if endpoint != "/chat/completions":
                    self._disabled.add(endpoint)
                if attempt + 1 == attempts:
                    raise ModelError(f"{endpoint}: {type(exc).__name__}") from None
            except (UnicodeDecodeError, ValueError):
                raise ModelError(f"{endpoint}: неверный JSON прокси") from None
            time.sleep(max(0.0, min(0.55 * (attempt + 1), deadline - time.monotonic())))
        raise ModelError("Прокси недоступен")

    def chat(self, system: str, user: str, deadline: float, *, review: bool = False) -> dict:
        settings = self.settings
        payload = {
            "model": settings.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0 if review else settings.temperature,
            "max_tokens": settings.tokens,
        }
        if not self._unsupported_options and settings.thinking in {"enabled", "disabled"}:
            payload["thinking"] = {"type": settings.thinking}
        if not self._unsupported_options and settings.json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            value = self.request("/chat/completions", payload, deadline)
        except ModelError as exc:
            optional = ("thinking", "response_format")
            if not any(field in payload for field in optional) or not str(exc).endswith(("HTTP 400", "HTTP 422")):
                raise
            for field in optional:
                payload.pop(field, None)
            self._unsupported_options = True
            self.count("chat:compatibility_fallback")
            value = self.request("/chat/completions", payload, deadline, attempts=1)
        try:
            choice = value["choices"][0]
            content = choice["message"]["content"]
            if choice.get("finish_reason") == "length" or not isinstance(content, str) or not content.strip():
                self.count("chat:empty_or_truncated")
                raise ModelError("Модель вернула пустой или обрезанный ответ")
            try:
                return parse_object(content)
            except ModelError:
                self.count("chat:invalid_json")
                raise
        except (IndexError, KeyError, TypeError):
            raise ModelError("Неверная структура ответа /chat/completions") from None

    def embed(self, texts: list[str], deadline: float) -> list[tuple[float, ...]]:
        result = self.request("/embeddings", {
            "model": self.settings.embedding, "input": texts, "encoding_format": "float",
        }, deadline, attempts=1, timeout=12)
        try:
            ordered = [None] * len(texts)
            for item in result["data"]:
                index = item["index"]
                vector = tuple(float(v) for v in item["embedding"])
                norm = math.sqrt(sum(v * v for v in vector))
                if type(index) is not int or not 0 <= index < len(texts) or ordered[index] is not None:
                    raise ValueError
                if not vector or not math.isfinite(norm) or norm <= 0:
                    raise ValueError
                ordered[index] = tuple(v / norm for v in vector)
            dimensions = {len(v) for v in ordered if v is not None}
            if None in ordered or len(dimensions) != 1:
                raise ValueError
            return ordered
        except (KeyError, TypeError, IndexError, ValueError, OverflowError):
            raise ModelError("Некорректный ответ эмбеддера") from None

    def rerank(self, query: str, excerpts: list[str], deadline: float) -> list[int]:
        result = self.request("/rerank", {
            "model": self.settings.reranker, "query": query, "documents": excerpts,
            "top_n": min(self.settings.reranker_top_n, len(excerpts)),
        }, deadline, attempts=1, timeout=9)
        try:
            items = result.get("results", result.get("data", []))
            order = list(dict.fromkeys(int(item["index"]) for item in items))
            return [i for i in order if 0 <= i < len(excerpts)]
        except (TypeError, KeyError, ValueError):
            raise ModelError("Некорректный ответ реранкера") from None


def parse_object(content: str) -> dict:
    """Accept plain JSON or a fenced JSON object, with no executable parsing."""
    content = content.strip()
    if content.startswith("```") and content.endswith("```"):
        content = content.partition("\n")[2][:-3].strip()
    try:
        obj = json.loads(content)
    except (ValueError, RecursionError):
        raise ModelError("Модель не вернула JSON") from None
    if not isinstance(obj, dict):
        raise ModelError("Модель не вернула объект JSON")
    return obj
