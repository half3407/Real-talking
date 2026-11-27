"""Server-controlled model destinations and transport settings."""

import logging
import os
import re
from urllib.parse import urlsplit

from openai import AsyncOpenAI, DefaultAsyncHttpxClient, DefaultHttpxClient, OpenAI

_DEFAULT_URLS = ("https://api.deepseek.com", "https://api.deepseek.com/v1")
_URL_CHARACTERS = re.compile(r"[A-Za-z0-9.:/\[\]_~-]+")

# SDK debug logging can include complete request bodies.
for name in ("openai", "httpx", "httpcore", "httpx2", "httpcore2"):
    logging.getLogger(name).setLevel(logging.CRITICAL + 1)


class ModelURLNotAllowed(ValueError):
    pass


def _canonical_url(raw: str) -> str:
    if not _URL_CHARACTERS.fullmatch(raw):
        raise ModelURLNotAllowed()
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        raise ModelURLNotAllowed() from None
    host = parts.hostname
    path = parts.path.rstrip("/")
    if (parts.scheme not in ("http", "https") or not host or "//" in parts.path
            or any(segment in (".", "..") for segment in path.split("/"))
            or parts.netloc.endswith(":") or port == 0):
        raise ModelURLNotAllowed()
    if ":" in host:
        host = f"[{host}]"
    default_port = 443 if parts.scheme == "https" else 80
    authority = host if port in (None, default_port) else f"{host}:{port}"
    if parts.netloc.lower() not in (host, f"{host}:{port}"):
        raise ModelURLNotAllowed()
    return f"{parts.scheme}://{authority}{path}"


def configured_model_urls(production: bool) -> set[str]:
    urls = set(_DEFAULT_URLS)
    for item in os.environ.get("RT_MODEL_BASE_URLS", "").split(","):
        if not item.strip():
            continue
        try:
            url = _canonical_url(item.strip())
        except ModelURLNotAllowed:
            raise RuntimeError("RT_MODEL_BASE_URLS contains an invalid base URL.") from None
        if production and not url.startswith("https://"):
            raise RuntimeError("Production RT_MODEL_BASE_URLS entries must use HTTPS.")
        urls.add(url)
    return urls


def model_base_url(requested: str) -> str:
    allowed = configured_model_urls(os.environ.get("RT_ENV", "development") == "production")
    url = _canonical_url(requested)
    if url not in allowed:
        raise ModelURLNotAllowed()
    return url


_SDK_OPTIONS = {"timeout": 60.0, "max_retries": 0}
_TRANSPORT_OPTIONS = {"follow_redirects": False, "trust_env": False}


def new_async_model_client(api_key: str, base_url: str) -> AsyncOpenAI:
    return AsyncOpenAI(
        api_key=api_key, base_url=model_base_url(base_url),
        http_client=DefaultAsyncHttpxClient(**_TRANSPORT_OPTIONS), **_SDK_OPTIONS,
    )


def new_model_client(api_key: str, base_url: str) -> OpenAI:
    return OpenAI(
        api_key=api_key, base_url=model_base_url(base_url),
        http_client=DefaultHttpxClient(**_TRANSPORT_OPTIONS), **_SDK_OPTIONS,
    )
