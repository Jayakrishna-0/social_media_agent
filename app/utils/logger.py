"""Logging setup with secret redaction and execution-id context."""
from __future__ import annotations

import contextvars
import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

execution_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("execution_id", default="-")

_REDACTIONS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"sk-[A-Za-z0-9_\-]{8,}"), "***"),
    (re.compile(r"tvly-[A-Za-z0-9_\-]{8,}"), "***"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+"), r"\1***"),
    (
        re.compile(r"(?i)((?:api[_-]?key|access[_-]?token|token|secret|password)[\"']?\s*[:=]\s*[\"']?)[^\s\"',}]+"),
        r"\1***",
    ),
]


def redact(text: str) -> str:
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.execution_id = execution_id_var.get()
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - malformed log call
            return True
        redacted = redact(message)
        if redacted != message:
            record.msg, record.args = redacted, ()
        return True


_FORMAT = "%(asctime)s %(levelname)s [%(name)s] [exec=%(execution_id)s] %(message)s"
_configured = False


def setup_logging(level: str = "INFO", log_dir: Path | None = None) -> None:
    global _configured
    if _configured:
        return
    root = logging.getLogger()
    root.setLevel(level.upper())
    formatter = logging.Formatter(_FORMAT)
    redactor = RedactingFilter()

    console = logging.StreamHandler()
    console.setFormatter(formatter)
    console.addFilter(redactor)
    root.addHandler(console)

    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        for filename, handler_level in (("app.log", logging.DEBUG), ("errors.log", logging.ERROR)):
            handler = RotatingFileHandler(log_dir / filename, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
            handler.setLevel(handler_level)
            handler.setFormatter(formatter)
            handler.addFilter(redactor)
            root.addHandler(handler)

    for noisy in ("httpx", "httpcore", "apscheduler.executors.default"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _configured = True


class DatabaseLogHandler(logging.Handler):
    """Writes WARNING and above to the app_logs table, in batches from a background thread.

    Logging never waits on the database: records are queued, and when the database is unreachable they
    are dropped (they are on the console anyway). The handler's own failures are not logged through it.
    """

    def __init__(self, pool, level: int = logging.WARNING, batch: int = 50):
        super().__init__(level)
        import queue
        import threading

        self.pool = pool
        self.batch = batch
        self._queue: "queue.Queue[tuple | None]" = queue.Queue(maxsize=10_000)
        self._thread = threading.Thread(target=self._run, name="app-logs-writer", daemon=True)
        self.addFilter(RedactingFilter())
        self._thread.start()

    def emit(self, record: logging.LogRecord) -> None:
        if record.name.startswith(("psycopg", "app.utils.logger")):
            return  # never log the log writer's own problems into the database
        try:
            from app.auth.context import current_user_or_none

            user = current_user_or_none()
            execution = getattr(record, "execution_id", "-")
            message = self.format(record) if record.exc_info else record.getMessage()
            self._queue.put_nowait((record.levelname, record.name, redact(message)[:20_000],
                                    None if execution == "-" else execution, user.user_id if user else None))
        except Exception:
            pass  # queue full or a bad record: the console still has it

    def _run(self) -> None:
        import queue

        while True:
            item = self._queue.get()
            if item is None:
                return
            rows = [item]
            while len(rows) < self.batch:
                try:
                    nxt = self._queue.get_nowait()
                except queue.Empty:
                    break
                if nxt is None:
                    self._write(rows)
                    return
                rows.append(nxt)
            self._write(rows)

    def _write(self, rows: list[tuple]) -> None:
        try:
            with self.pool.connection() as conn:
                conn.cursor().executemany(
                    "INSERT INTO app_logs (level, logger, message, execution_id, user_id) VALUES (%s, %s, %s, %s, %s)", rows)
                conn.commit()
        except Exception:
            pass

    def close(self) -> None:
        """Write what is queued, then stop."""
        try:
            self._queue.put(None, timeout=1)
            self._thread.join(timeout=5)
        except Exception:
            pass
        super().close()


def attach_database_logging(pool) -> DatabaseLogHandler:
    handler = DatabaseLogHandler(pool)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logging.getLogger().addHandler(handler)
    return handler


def detach_database_logging(handler: DatabaseLogHandler) -> None:
    logging.getLogger().removeHandler(handler)
    handler.close()


def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    if not any(isinstance(f, RedactingFilter) for f in logger.filters):
        logger.addFilter(RedactingFilter())
    return logger
