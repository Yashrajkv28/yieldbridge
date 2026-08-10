from __future__ import annotations

import uvicorn

from yieldbridge_api.config import get_settings
from yieldbridge_api.logging_config import configure_logging


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    uvicorn.run(
        "yieldbridge_api.main:app",
        host=settings.api_host,
        port=settings.api_port,
        access_log=False,
        log_config=None,
    )


if __name__ == "__main__":
    main()
