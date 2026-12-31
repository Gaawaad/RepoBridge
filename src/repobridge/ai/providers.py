"""Talk to Groq, Google Gemini, NVIDIA or a local Ollama, on the standard library."""

from __future__ import annotations

import http.client
import json
import queue
import re
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field

from .. import __version__
from ..errors import AppError, Cancelled

MAX_ANSWER = 4 * 1024 * 1024
OLLAMA_ADDRESS = "http://localhost:11434"
OLLAMA_CONTEXT = 16384  # Ollama's own default is smaller and cuts off long requests silently


class AIError(AppError):
    pass


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    base: str
    key_page: str
    preferred: tuple[str, ...]  # Preselected if the provider still offers them
    privacy: str
    local: bool = False


PROVIDERS = {provider.id: provider for provider in (
    Provider("groq", "Groq", "https://api.groq.com/openai/v1", "https://console.groq.com/keys",
             ("openai/gpt-oss-120b", "openai/gpt-oss-20b"),
             "What you send goes to Groq. See https://console.groq.com/docs/your-data for how it is handled."),
    Provider("gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai",
             "https://aistudio.google.com/apikey", ("gemini-3.8-flash", "gemini-2.5-flash"),
             "What you send goes to Google. In the free tier outside the EEA, Switzerland and the UK, Google may use "
             "it to improve its products and people may read it, so do not send confidential projects. See "
             "https://ai.google.dev/gemini-api/terms."),
    Provider("nvidia", "NVIDIA", "https://integrate.api.nvidia.com/v1", "https://build.nvidia.com",
             ("openai/gpt-oss-120b", "openai/gpt-oss-20b"),
             "What you send goes to NVIDIA. Read the terms shown at https://build.nvidia.com before you send "
             "confidential projects."),
    Provider("ollama", "Ollama (on this computer)", OLLAMA_ADDRESS, "https://ollama.com/download", (),
             "What you send stays on this computer, unless you pick a model with \"cloud\" in its name or enter the "
             "address of another computer.", local=True),
)}

# The model lists also contain models for speech, images, search and moderation.
_NOT_CHAT = re.compile(r"(?i)whisper|tts|orpheus|embed|guard|imagen|image|veo|omni|audio|live|rerank|retriev|parse"
                       r"|translate|gliner|jailbreak|safety|reward|vila|clip|aqa|robotics|deplot|detect")


@dataclass(frozen=True)
class Connection:
    provider: Provider
    model: str = ""
    key: str = field(default="", repr=False)
    address: str = ""  # Ollama only

    @property
    def base(self) -> str:
        return (self.address or self.provider.base).rstrip("/")

    @property
    def leaves_computer(self) -> bool:
        if not self.provider.local or "cloud" in self.model.rpartition(":")[2].lower():
            return True
        return urllib.parse.urlsplit(self.base).hostname not in ("localhost", "127.0.0.1", "::1")

    @property
    def description(self) -> str:
        return f"{self.provider.name.split(' (')[0]}, {self.model}"


def valid_address(address: str) -> bool:
    try:
        parts = urllib.parse.urlsplit(address)
        return parts.scheme in ("http", "https") and bool(parts.hostname) and "@" not in parts.netloc \
            and parts.port != 0 and not parts.query and not parts.fragment
    except ValueError:
        return False


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """Never carry a key or a project's content to another address."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def models(connection: Connection, cancelled: Callable[[], bool] = lambda: False) -> list[str]:
    if connection.provider.local:
        data = _call(connection, "/api/tags", None, 15, cancelled)
        found = [item["name"] for item in _items(data, "models") if isinstance(item.get("name"), str)]
        if not found:
            raise AIError("Ollama has no models yet. Install one, for example with: ollama pull gemma3")
        return found
    data = _call(connection, "/models", None, 30, cancelled)
    found = [item["id"].removeprefix("models/") for item in _items(data, "data")
             if isinstance(item.get("id"), str) and item.get("active", True)]
    return sorted(name for name in found if not _NOT_CHAT.search(name))


def preferred(connection: Connection, available: list[str]) -> str:
    if connection.model in available:
        return connection.model
    return next((name for name in connection.provider.preferred if name in available), "")


def ask(connection: Connection, system: str, user: str, cancelled: Callable[[], bool] = lambda: False) -> str:
    """Send one request and return the text of the answer."""
    if not connection.model:
        raise AIError("Choose a model in the AI settings first.")
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    body = {"model": connection.model, "messages": messages, "stream": False}
    if connection.provider.local:
        data = _call(connection, "/api/chat", {**body, "options": {"num_ctx": OLLAMA_CONTEXT}}, 900, cancelled)
        message, reason = data.get("message"), data.get("done_reason")
    else:
        data = _call(connection, "/chat/completions", body, 180, cancelled)
        choice = next(iter(_items(data, "choices")), {})
        message, reason = choice.get("message"), choice.get("finish_reason")
    text = message.get("content") if isinstance(message, dict) else None
    if isinstance(text, str):
        text = re.sub(r"(?s)^\s*<think>.*?</think>", "", text).strip()
    if reason == "length":
        raise AIError("The answer was cut off because it became too long. Try again, or choose another model.")
    if not isinstance(text, str) or not text:
        raise AIError("The model gave an empty answer. Try again, or choose another model.")
    return text


def _items(data: dict, name: str) -> list[dict]:
    found = data.get(name)
    return [item for item in found if isinstance(item, dict)] if isinstance(found, list) else []


def _call(connection: Connection, path: str, body: dict | None, timeout: float,
          cancelled: Callable[[], bool]) -> dict:
    """Wait for the answer in a thread of its own, so that cancelling does not have to wait for it."""
    answers: queue.Queue = queue.Queue()

    def work() -> None:
        try:
            answers.put(_request(connection, path, body, timeout))
        except Exception as error:
            answers.put(error)

    threading.Thread(target=work, daemon=True).start()
    while True:
        try:
            answer = answers.get(timeout=0.1)
        except queue.Empty:
            if cancelled():
                raise Cancelled("Cancelled") from None
            continue
        if isinstance(answer, Exception):
            raise answer
        return answer


def _request(connection: Connection, path: str, body: dict | None, timeout: float) -> dict:
    name = connection.provider.name.split(" (")[0]
    handlers: list = [_NoRedirects, urllib.request.HTTPSHandler(context=ssl.create_default_context())]
    if not connection.leaves_computer or connection.provider.local:
        handlers.append(urllib.request.ProxyHandler({}))
    headers = {"Content-Type": "application/json", "User-Agent": f"RepoBridge/{__version__}"}
    if connection.key:
        headers["Authorization"] = f"Bearer {connection.key}"
    try:
        request = urllib.request.Request(connection.base + path, headers=headers,
                                         data=json.dumps(body).encode() if body is not None else None)
        with urllib.request.build_opener(*handlers).open(request, timeout=timeout) as response:
            content = response.read(MAX_ANSWER + 1)
        if len(content) > MAX_ANSWER:
            raise AIError(f"{name} sent an answer that is too large.")
        data = json.loads(content)
        if not isinstance(data, dict):
            raise ValueError("unexpected content")
        return data
    except urllib.error.HTTPError as error:
        raise _explain(connection, name, error) from None
    except TimeoutError:
        raise AIError(f"{name} did not answer in time. Try again, or choose a smaller model.") from None
    except urllib.error.URLError as error:
        if isinstance(error.reason, ssl.SSLError):
            raise AIError(f"A secure connection to {name} failed: {error.reason}") from None
        if isinstance(error.reason, TimeoutError):
            raise AIError(f"{name} did not answer in time.") from None
        if connection.provider.local:
            raise AIError(f"Ollama does not answer at {connection.base}. Install it from https://ollama.com, start "
                          "it, then try again.") from None
        raise AIError(f"{name} could not be reached. Check your internet connection.") from None
    except (OSError, ValueError, http.client.HTTPException):
        raise AIError(f"{name} did not answer properly. Try again.") from None


def _explain(connection: Connection, name: str, error: urllib.error.HTTPError) -> AIError:
    detail = ""
    try:
        data = json.loads(error.read(100_000))
        if isinstance(data, list):  # Gemini wraps some errors in a list
            data = data[0]
        problem = data.get("error", data)
        detail = problem if isinstance(problem, str) else problem.get("message") or problem.get("detail") or ""
    except (ValueError, AttributeError, OSError, IndexError, TypeError):
        pass
    detail = " ".join(str(detail).split())[:300]
    if connection.key:
        detail = detail.replace(connection.key, "***")
    said = f" {name} said: {detail}" if detail else ""
    if error.code in (401, 403) or "api key not valid" in detail.lower():
        return AIError(f"{name} did not accept the API key. Check it in the AI settings.{said}")
    if error.code == 429:
        return AIError(f"The request limit of your {name} account is reached. Try again later.{said}")
    if error.code == 404:
        return AIError(f"{name} does not offer the model {connection.model or 'list'}. Choose another one in the AI "
                       f"settings.{said}")
    if error.code == 413:
        return AIError(f"The request is too large for this model. Send less, or choose another model.{said}")
    if error.code >= 500:
        return AIError(f"{name} has a problem right now ({error.code}). Try again later.")
    return AIError(f"{name} refused the request ({error.code}).{said}")
