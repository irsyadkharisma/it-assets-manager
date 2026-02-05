"""WSGI entrypoint for the IT asset manager."""

import os

from app import create_app

app = create_app()


def str_to_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


if __name__ == "__main__":
    debug_mode = str_to_bool(os.getenv("FLASK_DEBUG", "false"))
    host = os.getenv("FLASK_RUN_HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "5000"))
    app.run(host=host, port=port, debug=debug_mode)
