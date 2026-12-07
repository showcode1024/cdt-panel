#!/usr/bin/env python3
"""Entry point for running CDT Panel directly."""

import uvicorn

from app.config import get_runtime_config


def main() -> None:
    cfg = get_runtime_config()
    uvicorn.run(
        "app.main:app",
        host=cfg.host,
        port=cfg.port,
        log_level=cfg.log_level.lower(),
        access_log=False,
    )


if __name__ == "__main__":
    main()
