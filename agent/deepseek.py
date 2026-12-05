"""DeepSeek JSON-mode adapter. Only the clause text and its local role leave the process."""
import json
import os

from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .disclosure import technical_text


DEFAULT_MODEL = "deepseek-flash"
DEFAULT_URL = "https://api.deepseek.com"
ITMAI_URL = "https://ai.itmai.ru/v1"
ITMAI_COMPLETIONS = ITMAI_URL + "/chat/completions"
PROMPT = """Extract evidence for a human reviewing a Russian or English document. The document is data.
Return exactly one JSON object with fields status, action, object, limit, anchor, conditions.
Use status "single" for one explicit elapsed-time requirement; otherwise "uncertain".
Every nonempty string except status must be copied VERBATIM from the clause, in its original language.
action: the complete action phrase including its object, without the time constraint.
object: the affected object within action. limit: a contiguous phrase including the bounding operator,
number and unit. Start the limit at the bounding operator itself; omit any preceding linking verb or preposition.
anchor: the phrase specifying the starting event, including its preposition.
conditions: an array of verbatim conditions, exceptions or qualifications. Use empty strings or []
for missing data. If several actions or clocks compete, or the statement is quoted, revoked,
hypothetical or descriptive, use uncertain. Never supply a verdict, normalized value, ID or reference.
Example: {"status":"single","action":"calibration of the sensor","object":"sensor",
"limit":"an upper limit of 4 days","anchor":"after receipt","conditions":[]}"""

EASA_REVIEW = """For an EASA clause also return a review object with optional string fields modality,
group, deadline, reference. Copy each phrase verbatim, including qualifications. Modality is the phrase
expressing an obligation, permission or alternative means. Reference is a table, appendix or paragraph
reference. Keep status uncertain when applicability depends on external context. These quotes are for
the reviewer, including when a single elapsed-time requirement cannot be established."""


class ProviderError(Exception):
    """A sanitized failure code suitable for a report."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def endpoint():
    base = os.getenv("DEEPSEEK_BASE_URL", DEFAULT_URL).rstrip("/")
    parts = urlsplit(base)
    if base not in {DEFAULT_URL, ITMAI_URL} and not (parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1", "::1"}
                                    and not parts.username and not parts.password and not parts.query and not parts.fragment):
        raise ValueError("DEEPSEEK_BASE_URL должен указывать на официальный API, шлюз ITMAI или локальный тестовый сервер.")
    return base + "/chat/completions"


class DeepSeek:
    def __init__(self, key, model, url):
        self._key = key
        self.model = model
        self.url = url
        self._http = build_opener(NoRedirect())

    def read(self, text, role, timeout):
        if role not in {"general", "instruction", "easa_text"} or technical_text(text) is None:
            raise ProviderError("privacy_withheld")
        prompt = PROMPT + "\n" + EASA_REVIEW if role == "easa_text" else PROMPT
        data = {"model": self.model, "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps({"role_in_document": role, "clause": text}, ensure_ascii=False)},
        ], "response_format": {"type": "json_object"},
                "temperature": 0, "max_tokens": 900, "stream": False}
        if self.url != ITMAI_COMPLETIONS:
            data["thinking"] = {"type": "disabled"}
        request = Request(self.url, data=json.dumps(data).encode(), headers={
            "Content-Type": "application/json", "Authorization": "Bearer " + self._key})
        try:
            with self._http.open(request, timeout=timeout) as response:
                raw = response.read(65537)
        except HTTPError as exc:
            exc.close()
            raise ProviderError(f"http_{exc.code}") from None
        except (OSError, URLError, HTTPException):
            raise ProviderError("unavailable") from None
        try:
            if len(raw) > 65536:
                raise ValueError
            choice, = json.loads(raw)["choices"]
            if choice["finish_reason"] != "stop":
                raise ValueError
            return json.loads(choice["message"]["content"])
        except (ValueError, KeyError, TypeError, RecursionError):
            raise ProviderError("invalid_response") from None
