"""Settings package entrypoint resolving dev, test, or prod settings cleanly."""

import os

_configured_module = os.getenv("DJANGO_SETTINGS_MODULE", "").strip()

# Populate package attributes when DJANGO_SETTINGS_MODULE points to `config.settings`
# (or is unset), without interfering when a submodule like `.dev`/`.prod`/`.test` is imported.
if _configured_module in {"", "config.settings"}:
    _env_name = os.getenv("DJANGO_ENV", "").strip().lower()
    if _env_name == "test" or os.getenv("PYTEST_CURRENT_TEST"):
        from .test import *  # noqa: F403
    elif _env_name == "production" or os.getenv("VERCEL") in {"1", "true", "True"}:
        from .prod import *  # noqa: F403
    else:
        from .dev import *  # noqa: F403
