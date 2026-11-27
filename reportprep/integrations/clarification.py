"""Keep an independent original request across calls to the question-understanding service."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Literal
from unicodedata import category

import httpx

State = Literal["unavailable", "invalid", "incomplete"]

_HTML = re.compile(r"^\s*(?:<!doctype\s+html\b|<(?:html|head|body|title|h1|h2|pre)\b)", re.I)
_GATEWAY = re.compile(
    r"^\s*(?:(?:HTTP(?:/\d(?:\.\d)?)?\s+)?(?:4\d\d|5\d\d)\s*[-:：]?\s*)?"
    r"(?:bad gateway|gateway (?:time[ -]?out|error)|service unavailable|internal server error|"
    r"upstream (?:connect error|request timeout)|too many requests|网关超时|网关错误|服务不可用)"
    r"(?:[.!。\s]*|\s*[-:：]\s*[^\n]{0,90})(?:\s+(?:nginx|envoy|cloudflare)(?:/[\d.]+)?)?\s*$",
    re.I,
)


def readable_text(value: object) -> bool:
    """Reject empty responses, clear encoding damage and punctuation-only output."""
    if not isinstance(value, str) or not value.strip() or len(value) > 6000:
        return False
    if (
        value.strip().lower() in {"null", "none", "undefined"}
        or _HTML.match(value)
        or _GATEWAY.fullmatch(value)
    ):
        return False
    if any(marker in value for marker in ("\ufffd", "ï¿½", "锟斤拷")):
        return False
    if any(category(ch) in {"Cc", "Cs", "Co"} and ch not in "\n\r\t" for ch in value):
        return False
    # UTF-8 Chinese decoded as Latin-1/Windows-1252 yields several consecutive non-ASCII symbols.
    # Reject only spans that can be round-tripped to multiple Han characters.
    for damaged in re.findall(r"[^\x00-\x7f\u3400-\u9fff]{6,}", value):
        for codec in ("latin1", "cp1252"):
            try:
                decoded = damaged.encode(codec).decode("utf-8")
            except UnicodeError:
                continue
            if len(re.findall(r"[\u3400-\u9fff]", decoded)) >= 2:
                return False
    for damaged in re.findall(r"[\u3100-\u312f\u3400-\u9fff]{3,}", value):
        if len(re.findall(r"[鐢銆鏌鎶缁璇閿鎴鍚鍒瀛]", damaged)) < 2:
            continue
        try:
            decoded = damaged.encode("gbk").decode("utf-8")
        except UnicodeError:
            continue
        if len(re.findall(r"[\u3400-\u9fff]", decoded)) >= 2:
            return False
    return any(ch.isalnum() for ch in value)


def valid_reply(value: object) -> bool:
    if not isinstance(value, dict) or set(value) != {"answer_type", "content"}:
        return False
    return value["answer_type"] in ("rewritten_question", "clarification_question") and readable_text(
        value["content"]
    )


@dataclass
class ClarificationSession:
    """One dialogue. A checkpoint supplied by the caller belongs to this same dialogue."""

    initial_request: str
    last_valid_rewrite: dict | None = None
    confirmed_answers: list[str] = field(default_factory=list)
    simulated_answers: list[dict] = field(default_factory=list)
    last_valid_answer_count: int | None = None
    result: dict | None = field(default=None, init=False)
    state: State | None = field(default=None, init=False)

    def __post_init__(self):
        if not isinstance(self.initial_request, str) or not self.initial_request.strip():
            raise ValueError("需要当前对话的首条用户需求")
        if self.last_valid_rewrite is not None:
            if (
                not valid_reply(self.last_valid_rewrite)
                or self.last_valid_rewrite["answer_type"] != "rewritten_question"
            ):
                self.last_valid_rewrite = None
            else:
                self.last_valid_rewrite = dict(self.last_valid_rewrite)
        if (
            not self.last_valid_rewrite
            or type(self.last_valid_answer_count) is not int
            or not 0 <= self.last_valid_answer_count <= len(self.confirmed_answers)
        ):
            self.last_valid_answer_count = None

    def accept(self, reply) -> bool:
        if not valid_reply(reply):
            self.fail("invalid")
            return False
        self.result = dict(reply)
        self.state = None
        if reply["answer_type"] == "rewritten_question":
            self.last_valid_rewrite = dict(reply)
            self.last_valid_answer_count = len(self.confirmed_answers)
        return True

    def fail(self, state: State):
        if state != "incomplete" or not self.result or self.result["answer_type"] != "clarification_question":
            self.result = None
        self.state = state

    async def ask(
        self, client: httpx.AsyncClient, url: str, messages: list[dict], *, simulated_user: bool = False
    ) -> dict | None:
        """Retain the latest usable rewrite even if a later upstream round fails."""
        first = next((m for m in messages if m.get("role") == "user"), None)
        if not first or first.get("content") != self.initial_request:
            raise ValueError("首问与当前对话不一致")
        if not simulated_user:
            incoming = [
                m["content"]
                for m in messages[messages.index(first) + 1 :]
                if m.get("role") == "user" and readable_text(m.get("content"))
            ]
            if self.confirmed_answers[: len(incoming)] != incoming:
                overlap = min(len(incoming), len(self.confirmed_answers))
                while overlap and self.confirmed_answers[-overlap:] != incoming[:overlap]:
                    overlap -= 1
                self.confirmed_answers.extend(incoming[overlap:])
        try:
            response = await client.post(url, json={"messages": messages})
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            try:
                body = exc.response.json()
            except (ValueError, RecursionError):
                body = None
            detail = body.get("detail") if isinstance(body, dict) else None
            malformed = isinstance(detail, str) and detail.startswith(
                ("模型返回不是合法 JSON", "模型返回必须恰含", "模型返回不是文本", "模型返回的")
            )
            self.fail("invalid" if malformed else "unavailable")
            return {
                "http_status": exc.response.status_code,
                "reason": "upstream_invalid_reply" if malformed else "upstream_http_error",
            }
        except httpx.RequestError as exc:
            self.fail("unavailable")
            return {"reason": type(exc).__name__}
        try:
            reply = response.json()
        except (ValueError, RecursionError):
            self.fail("invalid")
            return {"reason": "upstream_invalid_json"}
        if not self.accept(reply):
            return {"reason": "upstream_invalid_reply"}
        return None

    def payload(self, tenant: str = "851315") -> dict:
        data = {
            "initial_request": self.initial_request,
            "clarification_result": self.result,
            "tenant": tenant,
        }
        if self.state:
            data["clarification_state"] = self.state
        if self.last_valid_rewrite and self.result != self.last_valid_rewrite:
            data["last_valid_rewrite"] = self.last_valid_rewrite
            if self.last_valid_answer_count is not None:
                data["last_valid_answer_count"] = self.last_valid_answer_count
        data["confirmed_answers"] = list(self.confirmed_answers)
        if self.simulated_answers:
            data["simulated_answers"] = list(self.simulated_answers)
        return data

    async def preprocess(self, client: httpx.AsyncClient, url: str, tenant: str = "851315") -> dict:
        response = await client.post(url, json=self.payload(tenant))
        response.raise_for_status()
        return response.json()
