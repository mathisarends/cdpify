import asyncio
import ipaddress
from typing import TypedDict
from urllib.parse import urlsplit

from websockets.exceptions import InvalidStatus, InvalidURI, SecurityError
from websockets.uri import WebSocketURI, parse_uri

from cdpify.error import CdpConnectionError


class ConnectionOptions(TypedDict, total=False):
    proxy: None
    # smelt: ignore-next[modeling/implicit-duration-unit] -- Passed on as a keyword that asyncio names.
    happy_eyeballs_delay: float


_RFC_8305_CONNECTION_ATTEMPT_DELAY_SECONDS = 0.25


def parse_endpoint(url: str) -> WebSocketURI:
    try:
        return parse_uri(url)
    except InvalidURI as error:
        problem = error.msg
    except ValueError:
        problem = "malformed host or port"
    raise CdpConnectionError(
        f"Expected a ws:// or wss:// URL, got {redact_url(url)} ({problem})"
    )


def redact_url(url: str) -> str:
    try:
        parts = urlsplit(url)
        port = "" if parts.port is None else f":{parts.port}"
    except ValueError:
        return "<invalid URL>"
    host = parts.hostname
    if host is None:
        return "<invalid URL>"
    if ":" in host:
        host = f"[{host}]"
    return f"{parts.scheme}://{host}{port}"


def connection_options(
    endpoint: WebSocketURI, loop: asyncio.AbstractEventLoop
) -> ConnectionOptions:
    return _loopback_options(loop) if _is_loopback(endpoint.host) else {}


def failed_to_follow_redirect(error: Exception) -> bool:
    return isinstance(error, (InvalidURI, SecurityError)) or isinstance(
        error.__context__, InvalidStatus
    )


def _is_loopback(host: str) -> bool:
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _loopback_options(loop: asyncio.AbstractEventLoop) -> ConnectionOptions:
    options: ConnectionOptions = {"proxy": None}
    loop_accepts_address_delay = isinstance(loop, asyncio.BaseEventLoop)
    if loop_accepts_address_delay:
        options["happy_eyeballs_delay"] = _RFC_8305_CONNECTION_ATTEMPT_DELAY_SECONDS
    return options
