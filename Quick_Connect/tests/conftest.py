from __future__ import annotations

import pytest


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "live_tunnel: starts cloudflared and a real public tunnel"
    )
