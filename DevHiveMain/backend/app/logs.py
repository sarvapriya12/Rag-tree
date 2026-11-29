"""Logging for the API process. Uvicorn may already have configured handlers; then only the level is set."""
import logging
from .config import Settings

NAMES = ("devhive", "devhive.ask", "devhive.providers", "devhive.sync", "devhive.scheduler", "devhive.local")


def configure(settings: Settings) -> None:
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    for name in NAMES:
        logging.getLogger(name).setLevel(settings.log_level)
