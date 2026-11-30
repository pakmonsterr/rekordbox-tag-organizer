"""Run the API with uvicorn, loopback only (NFR-2, R-LAUNCH-3, OQ-20)."""

from __future__ import annotations

import ipaddress

import uvicorn

from .api import AppState, create_app
from .config import Paths, load_paths

DEFAULT_PORT = 47821


class NotLoopback(ValueError):
    pass


def check_host(host: str) -> str:
    """Only loopback addresses are allowed; 'localhost' is pinned to 127.0.0.1."""
    if host == "localhost":
        return "127.0.0.1"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        raise NotLoopback(f"{host!r} is not an IP address; only 127.0.0.1 is allowed") from None
    if not ip.is_loopback:
        raise NotLoopback(f"refusing to listen on {host}; only loopback is allowed")
    return host


def build_server(host: str = "127.0.0.1", port: int = DEFAULT_PORT,
                 paths: Paths | None = None, **state_kw) -> uvicorn.Server:
    host = check_host(host)
    holder: dict[str, uvicorn.Server] = {}

    def stop() -> None:
        holder["server"].should_exit = True

    st = AppState(paths or load_paths(), on_shutdown=stop, **state_kw)
    config = uvicorn.Config(create_app(st), host=host, port=port, log_level="info",
                            access_log=False, server_header=False)
    holder["server"] = uvicorn.Server(config)
    return holder["server"]


def run(host: str = "127.0.0.1", port: int = DEFAULT_PORT) -> None:
    build_server(host, port).run()
