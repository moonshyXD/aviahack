from collections.abc import Callable
from urllib.parse import urljoin

import requests


MAX_HTML_BYTES = 3 * 1024 * 1024


def download(
    session: requests.Session, url: str, limit: int, publisher_url: Callable[[str], str],
    *, publisher: str, headers: dict[str, str] | None = None, verify: bool | None = None,
) -> tuple[str, bytes]:
    for _ in range(4):
        with session.get(
            publisher_url(url), stream=True, allow_redirects=False, timeout=(6, 35),
            headers=headers, verify=verify,
        ) as res:
            if res.is_redirect:
                url = urljoin(url, res.headers["Location"])
                continue
            res.raise_for_status()
            if res.status_code != 200:
                raise ValueError(f"Incomplete HTTP response ({res.status_code})")
            body = bytearray()
            for chunk in res.iter_content(chunk_size=65536):
                if len(body) + len(chunk) > limit:
                    raise ValueError(f"Source exceeds the {limit}-byte limit")
                body.extend(chunk)
            if not body:
                raise ValueError("Source returned an empty body")
            return url, bytes(body)
    raise ValueError(f"Too many redirects from {publisher}")
