"""Application logging: rotating file log plus the live frpc log file."""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

from ..utils import paths

LOGGER_NAME = "frp_gui"
FRPC_LOGGER_NAME = "frp_gui.frpc"

_configured = False


def setup_logging(level: str = "info") -> logging.Logger:
    global _configured
    logger = logging.getLogger(LOGGER_NAME)
    numeric = getattr(logging, str(level).upper(), logging.INFO)
    logger.setLevel(numeric)
    if _configured:
        for handler in logger.handlers:
            handler.setLevel(numeric)
        return logger
    try:
        log_file = paths.logs_dir() / "frp-gui.log"
        handler = logging.handlers.RotatingFileHandler(
            log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
        )
        logger.addHandler(handler)
    except OSError:
        # A GUI must still run if the log file cannot be created.
        logger.addHandler(logging.NullHandler())
    logger.propagate = False
    _configured = True
    return logger


def get_logger(name: str = LOGGER_NAME) -> logging.Logger:
    return logging.getLogger(name)


def frpc_log_path() -> Path:
    return paths.logs_dir() / "frpc.log"


class FrpcLogWriter:
    """Append frpc output with timestamps; keeps the last N lines on rotation."""

    def __init__(self, max_bytes: int = 2_000_000, backups: int = 3):
        self.path = frpc_log_path()
        self.max_bytes = max_bytes
        self.backups = backups

    def append(self, text: str) -> None:
        if not text:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._rotate_if_needed()
            with self.path.open("a", encoding="utf-8", errors="replace") as handle:
                handle.write(text if text.endswith("\n") else text + "\n")
        except OSError as exc:
            get_logger().warning("Cannot write frpc log: %s", exc)

    def _rotate_if_needed(self) -> None:
        try:
            if self.path.is_file() and self.path.stat().st_size >= self.max_bytes:
                for index in range(self.backups - 1, 0, -1):
                    src = self.path.with_name(f"{self.path.name}.{index}")
                    dst = self.path.with_name(f"{self.path.name}.{index + 1}")
                    if src.is_file():
                        src.replace(dst)
                self.path.replace(self.path.with_name(f"{self.path.name}.1"))
        except OSError:
            pass

    def tail(self, lines: int = 200) -> str:
        if not self.path.is_file():
            return ""
        try:
            with self.path.open("r", encoding="utf-8", errors="replace") as handle:
                return "".join(handle.readlines()[-lines:])
        except OSError:
            return ""
