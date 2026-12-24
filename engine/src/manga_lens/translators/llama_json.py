"""Translator adapter for a llama.cpp server running a GGUF model, answering with schema-constrained JSON."""
from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
import threading
import time
import urllib.error
from collections.abc import Callable
from dataclasses import dataclass

from .. import fingerprint as _fp
from .. import languages
from ..errors import ConfigError, TranslatorUnavailable
from ..languages import Language, prompt_notes
from ..languages.es import LANGUAGE as SPANISH
from ..registry import BuildContext
from ..runtime.llama_server import NO_WINDOW, HttpLlamaClient, LlamaServer, LlamaServerError, find_llama_server
from ..types import FAIL, OK, Cancelled, Check, Context
from . import prompts, text
from .prompts import GLOSSARY_HEADER, TEMPLATES, PromptVariant, instruction_for
from .text import RE_CJK, clean_input, estimate_tokens, is_translatable, mentions, normalize, sentence_case, similarity

log = logging.getLogger("manga_lens.translator")
TOO_LONG = "too_long"        # the prompt did not fit the model's context window


@dataclass
class TranslatorOptions:
    prompt: str = "base"          # "base", "natural" or "manga"; `instruction` overrides it
    instruction: str = ""
    temperature: float = 0.0
    context_pages: int = 0        # earlier pages shown to the model (0 = none; the glossary still applies)
    glossary: bool = True
    seed: int = 1234
    max_text: int = 400
    context_size: int = 6144      # llama-server context window, tokens
    gpu_layers: int = 99
    device: str = "auto"          # llama.cpp device name, or "auto" to prefer an NVIDIA GPU
    startup_timeout: float = 120.0
    timeout: float = 120.0        # per request
    page_timeout: float = 25.0    # for a whole page; the browser extension gives up after 30 s
    server: str = ""              # path to llama-server; empty = look it up
    extra_args: tuple = ()        # more llama-server arguments, e.g. ["-ot", "token_embd=CPU"] to keep a tensor in RAM
    url: str = ""                 # use an already running OpenAI-compatible server instead of starting one
    api_key: str = ""


def variant_from(options: TranslatorOptions) -> PromptVariant:
    if not options.instruction and options.prompt not in TEMPLATES:
        raise ConfigError(f"unknown prompt {options.prompt!r}; use one of {', '.join(TEMPLATES)} or set `instruction`")
    return PromptVariant(options.prompt if not options.instruction else "custom", options.instruction, options.temperature,
                         options.context_pages, options.glossary, options.seed, options.max_text)


class LlamaJsonTranslator:
    """Translates a whole page per request, as a JSON object constrained by a JSON schema (llama-server grammar).

    ``server`` needs ``post(path, body, timeout)`` and ``ensure_running()``, plus ``start()``/``close()`` when owned.
    """

    def __init__(self, server, variant: PromptVariant | None = None, context_tokens: int = 6144,
                 timeout: float = 120.0, model_id: str = "", owns_server: bool = False,
                 page_timeout: float = 25.0, language: Language = SPANISH) -> None:
        self.server = server
        self.language = language
        self.v = variant or PromptVariant()
        self.context_tokens = context_tokens
        self.timeout = timeout
        self.page_timeout = page_timeout
        self._deadline = 0.0
        self._cancelled: Callable[[], bool] = lambda: False
        self.model_id = model_id
        self.owns_server = owns_server
        self._lock = threading.Lock()
        self._language = language            # of the page being translated (set under the lock)
        self._instruction = ""
        self.stats = {"requests": 0, "page_retries": 0, "single": 0, "empty": 0}

    @property
    def fingerprint(self) -> str:
        return _fp.fingerprint((self.model_id, self.v, self.context_tokens, self.language.code), prompts, text,
                               *languages.modules(self.language), sys.modules[__name__])

    def instruction(self, language: Language, source: str) -> str:
        """The system prompt to translate a page written in ``source``; a custom `instruction` is used as it is."""
        notes = prompt_notes(language, source)
        return (self.v.instruction or instruction_for(self.v.name, language.name, notes, source)
                or instruction_for("base", language.name))

    def load(self) -> None:
        if self.owns_server:
            self.server.start()

    @property
    def missing_runtime(self) -> str | None:
        """The manifest runtime that `setup` has to fetch (llama.cpp), or None when it is present or not needed."""
        return "llama-cpp" if self.owns_server and self.server.find_exe() is None else None

    def diagnose(self) -> list[Check]:
        if not self.owns_server:
            return [Check("llama-server", OK, f"using the server at {self.server.url}")]
        exe = self.server.find_exe()
        if exe is None:
            return [Check("llama-server", FAIL, "not found; run `manga-lens setup` or set MANGA_LENS_LLAMA_SERVER")]
        try:
            r = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=30,
                               creationflags=NO_WINDOW, encoding="utf-8", errors="replace")
            lines = (r.stdout + r.stderr).strip().splitlines()
            version = next((ln for ln in lines if "version" in ln.lower()), "version unknown").strip()
        except (OSError, subprocess.TimeoutExpired):
            return [Check("llama-server", FAIL, f"{exe} could not be run")]
        return [Check("llama-server", OK, f"{exe} ({version})")]

    def close(self) -> None:
        if self.owns_server:
            self.server.close()

    def translate(self, texts: list[str], context: Context) -> list[str]:
        """One translation per text, ``""`` where the model gave nothing usable for that text.

        Raises ``TranslatorUnavailable`` when the model server cannot answer (a page must not be reported as
        translated when nothing was asked of the model) and ``Cancelled`` when ``context.cancelled()`` turns True.
        """
        result = [""] * len(texts)
        if not texts:
            return result
        with self._lock:
            self._deadline = time.monotonic() + self.page_timeout
            self._cancelled = context.cancelled
            self._language = languages.get(context.target) if context.target else self.language
            self._instruction = self.instruction(self._language, context.source)
            return self._translate(texts, context, result)

    def _translate(self, texts, context, result):
        variant = self.v
        cleaned = [sentence_case(clean_input(t, variant.max_text), context.source) if isinstance(t, str) else "" for t in texts]
        idx = [position for position, t in enumerate(cleaned) if is_translatable(t)]
        if not idx:
            return result
        source = [cleaned[position] for position in idx]
        ctx_pages = self._prepare_context(context)
        previous = {target for page in ctx_pages for (_, target) in page}
        previous_source = {source_text for page in ctx_pages for (source_text, _) in page}
        pairs = [(source_text, target_text) for page in ctx_pages for (source_text, target_text) in page]
        gloss = self._glossary_for(context, source)

        accepted: list[str | None] = [None] * len(source)
        suspicious: set[str] = set(previous)
        for attempt in range(2):
            output = self._translate_page(source, ctx_pages, gloss, attempt)
            if attempt:
                self.stats["page_retries"] += 1
            if output is not None:
                bad = self._bad(source, output, previous, previous_source, pairs)
                suspicious |= {output[index].strip() for index in bad if len(output[index].strip()) >= 8}
                for index, candidate in enumerate(output):
                    if accepted[index] is None and index not in bad:
                        accepted[index] = candidate
            if all(choice is not None for choice in accepted):
                break

        for index, choice in enumerate(accepted):
            if choice is None:
                self.stats["single"] += 1
                text = self._single(source[index], gloss, suspicious, pairs)
                accepted[index] = text if text is not None else ""
                if not accepted[index]:
                    self.stats["empty"] += 1
        for index, position in enumerate(idx):
            text = self._language.postprocess(accepted[index] or "")
            if text.casefold() == source[index].casefold():
                text = ""
            result[position] = text
        return result

    def _prepare_context(self, context: Context) -> list[list[tuple[str, str]]]:
        kept = []
        for page in (context.pages or [])[-self.v.context_pages:] if self.v.context_pages > 0 else []:
            pairs = [(clean_input(source_text, self.v.max_text), clean_input(target_text, self.v.max_text))
                     for source_text, target_text in page
                     if is_translatable(source_text) and target_text and target_text.strip()]
            if pairs:
                kept.append(pairs)
        return kept

    def _glossary_for(self, context: Context, source: list[str]) -> dict[str, str]:
        if not self.v.glossary or not context.glossary:
            return {}
        everything = "\n".join(source)
        found = {}
        for key, value in context.glossary.items():
            term, rendering = clean_input(str(key), 40), clean_input(str(value), 60)
            if term and rendering and mentions(everything, term):
                found[term] = rendering
            if len(found) >= 20:
                break
        return found

    def _messages(self, source, ctx_pages, gloss):
        system = self._instruction
        if gloss:
            system += "\n" + GLOSSARY_HEADER.format(language=self._language.name) + "\n" + "\n".join(
                f"{key} = {rendering}" for key, rendering in gloss.items())
        messages = [{"role": "system", "content": system}]
        for page in ctx_pages:
            keys = keys_for(len(page))
            shown = {key: source_text for key, (source_text, _) in zip(keys, page)}
            answered = {key: target_text for key, (_, target_text) in zip(keys, page)}
            messages.append({"role": "user", "content": json.dumps(shown, ensure_ascii=False)})
            messages.append({"role": "assistant", "content": json.dumps(answered, ensure_ascii=False)})
        keys = keys_for(len(source))
        messages.append({"role": "user", "content": json.dumps(dict(zip(keys, source)), ensure_ascii=False)})
        return messages, keys

    def _trim_context(self, source, ctx_pages, gloss):
        ctx_pages = list(ctx_pages)
        output_reserve = self._max_output(source)
        while True:
            messages, _ = self._messages(source, ctx_pages, gloss)
            total = sum(estimate_tokens(m["content"]) + 8 for m in messages) + output_reserve + 64
            if total <= self.context_tokens or not ctx_pages:
                return messages, ctx_pages
            ctx_pages.pop(0)

    def _max_output(self, source):
        return min(2048, 48 + sum(int(len(t) * 1.6) + 16 for t in source))

    def _translate_page(self, source, ctx_pages, gloss, attempt) -> list[str] | None:
        kept_pages = ctx_pages
        while True:
            messages, kept_pages = self._trim_context(source, kept_pages, gloss)
            keys = keys_for(len(source))
            schema = {"type": "object",
                       "properties": {key: {"type": "string"} for key in keys},
                       "required": keys, "additionalProperties": False}
            body = {"messages": messages, "temperature": 0.0 if attempt == 0 else max(0.3, self.v.temperature),
                      "top_k": 1 if attempt == 0 and self.v.temperature == 0 else 40, "top_p": 0.95,
                      "seed": self.v.seed + attempt, "max_tokens": self._max_output(source), "stream": False,
                      "response_format": {"type": "json_schema", "json_schema": {"name": "page", "strict": True, "schema": schema}}}
            if attempt == 0 and self.v.temperature > 0:
                body["temperature"] = self.v.temperature
                body["top_k"] = 40
            answer = self._send(body)
            if answer == TOO_LONG and kept_pages:
                kept_pages = kept_pages[1:]
                continue
            if not isinstance(answer, str):
                return None
            return self._validate(answer, keys)

    @staticmethod
    def _validate(text: str, keys: list[str]) -> list[str] | None:
        """The values in key order, or None unless the answer is exactly an object with these keys and string values."""
        try:
            answer = json.loads(text)
        except (ValueError, TypeError):
            return None
        if not isinstance(answer, dict) or set(answer) != set(keys) or len(answer) != len(keys):
            return None
        if not all(isinstance(answer[key], str) for key in keys):
            return None
        return [answer[key] for key in keys]

    def _remaining(self) -> float:
        if self._cancelled():
            raise Cancelled("cancelled")
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise TranslatorUnavailable(f"the page was not translated within {self.page_timeout:.0f} s")
        return left

    def _send(self, body):
        """The text of the model's answer, TOO_LONG, or None when the answer is unusable (a per-text failure)."""
        last_error: BaseException | None = None
        for _ in range(2):
            self.stats["requests"] += 1
            try:
                r = self.server.post("/v1/chat/completions", body, min(self.timeout, self._remaining()), self._cancelled)
                ch = r["choices"][0]
                if ch.get("finish_reason") == "length":
                    return None
                c = ch["message"]["content"]
                return c if isinstance(c, str) else None
            except urllib.error.HTTPError as e:
                if e.code == 400:
                    return TOO_LONG
                if e.code < 500:
                    raise TranslatorUnavailable(f"the model server refused the request (HTTP {e.code})") from e
                last_error = e
            except (KeyError, IndexError, TypeError, ValueError):
                return None
            except OSError as e:          # includes timeouts and a dead server
                last_error = e
            try:
                self.server.ensure_running(self._remaining())
            except (LlamaServerError, OSError) as e:
                raise TranslatorUnavailable(f"the model server is not running: {e}") from e
        raise TranslatorUnavailable("the model server did not answer") from last_error

    def _bad(self, source, target, previous, previous_source, pairs=()) -> set[int]:
        bad: set[int] = set()
        seen: dict[str, int] = {}
        for index, (source_text, target_text) in enumerate(zip(source, target)):
            stripped = target_text.strip()
            if not stripped or RE_CJK.search(stripped):
                bad.add(index)
                continue
            if len(stripped) > 8 * len(source_text) + 40 or self._loop(source_text, stripped):
                bad.add(index)
                continue
            if len(stripped) >= 8 and stripped in previous and source_text not in previous_source:
                bad.add(index)
                continue
            normalized = normalize(stripped)
            if len(normalized) >= 14 and any(
                    similarity(normalized, normalize(earlier_target)) >= 0.66
                    and similarity(source_text, earlier_source) < 0.4
                    for earlier_source, earlier_target in pairs):
                bad.add(index)
                continue
            if len(stripped) >= 12:
                if stripped in seen and source[seen[stripped]] != source_text:
                    bad.add(index)
                    continue
                seen.setdefault(stripped, index)
        return bad

    @staticmethod
    def _loop(source_text: str, target_text: str) -> bool:
        match = re.search(r"(.{2,20}?)\1{6,}", target_text)
        return bool(match) and not re.search(r"(.{1,10}?)\1{3,}", source_text)

    def _single(self, source: str, gloss, forbidden: set[str], pairs) -> str | None:
        messages, keys = self._messages([source], [], gloss)
        schema = {"type": "object", "properties": {keys[0]: {"type": "string"}},
                   "required": keys, "additionalProperties": False}
        body = {"messages": messages, "temperature": 0.3, "top_k": 40, "top_p": 0.95, "seed": self.v.seed + 2,
                  "max_tokens": self._max_output([source]), "stream": False,
                  "response_format": {"type": "json_schema", "json_schema": {"name": "texto", "strict": True, "schema": schema}}}
        answer = self._send(body)
        if not isinstance(answer, str) or answer == TOO_LONG:
            return None
        translation = self._validate(answer, keys)
        if not translation:
            return None
        if self._bad([source], translation, forbidden, set(), pairs):
            return None
        return translation[0]


def keys_for(n: int) -> list[str]:
    """Keys of the JSON object: zero padded so the model sees them in reading order."""
    width = 2 if n < 10 else max(3, len(str(n)) + 1)
    return [str(i).zfill(width) for i in range(n)]


def create(ctx: BuildContext) -> LlamaJsonTranslator:
    options = ctx.parse_options(TranslatorOptions)
    variant = variant_from(options)
    if options.url:
        server = HttpLlamaClient(options.url, options.api_key or "x")
        return LlamaJsonTranslator(server, variant, options.context_size, options.timeout,
                                   ctx.require_model().key, page_timeout=options.page_timeout,
                                   language=ctx.language)
    # llama-server is looked up again when it starts, so `setup` can fetch it after the pipeline was built.
    server = LlamaServer(ctx.weights(), find_llama_server(options.server), options.context_size, options.gpu_layers,
                         options.device, options.startup_timeout, args_extra=[str(a) for a in options.extra_args],
                         server_hint=options.server)
    return LlamaJsonTranslator(server, variant, options.context_size, options.timeout, ctx.require_model().key,
                               owns_server=True, page_timeout=options.page_timeout, language=ctx.language)
