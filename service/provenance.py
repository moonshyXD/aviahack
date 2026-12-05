import re
import unicodedata
from datetime import datetime, timezone
from urllib.parse import urlsplit

from .domain import Invalid


def is_web_url(value: str) -> bool:
    if not isinstance(value, str) or not value or len(value) > 4096:
        return False
    if any(c.isspace() or unicodedata.category(c).startswith("C") or c in '\\<>"' for c in value):
        return False
    try:
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None:
            return False
        if parts.port == 0 or parts.netloc.endswith(":"):
            return False
        if parts.netloc.startswith("["):
            return bool(re.fullmatch(r"\[[0-9a-fA-F:.]+\](?::[0-9]+)?", parts.netloc))
        host = parts.hostname.encode("idna").decode("ascii").removesuffix(".")
        return len(host) <= 253 and all(
            re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
            for label in host.split(".")
        )
    except (ValueError, UnicodeError):
        return False


def observation_time(value: str) -> str:
    match = re.fullmatch(
        r"([0-9]{4}-[0-9]{2}-[0-9]{2}[Tt ][0-9]{2}:[0-9]{2}(?::[0-9]{2})?)"
        r"(?:[.,]([0-9]+))?(Z|[+-](?:[01][0-9]|2[0-3])(?::?[0-5][0-9])?)",
        value if isinstance(value, str) and len(value) <= 100 else "",
    )
    if match:
        clock, fraction, offset = match.groups()
        if fraction and len(clock) != 19:
            raise Invalid("Доля секунды в observed_at требует часов, минут и секунд.")
        try:
            instant = datetime.fromisoformat(clock + offset.replace("Z", "+00:00")).astimezone(timezone.utc)
        except (ValueError, OverflowError) as error:
            raise Invalid("Некорректная дата или время observed_at.") from error
        fraction = (fraction or "").rstrip("0")
        return instant.replace(tzinfo=None).isoformat() + ("." + fraction if fraction else "") + "Z"
    raise Invalid("Укажите observed_at в формате ISO 8601 с часовым поясом.")
