"""A small thread-safe pool of psycopg connections.

The storage layer runs blocking psycopg calls in worker threads (``asyncio.to_thread``), as the JSON
storage did with file I/O: psycopg's async mode needs a selector event loop, which uvicorn does not
use on Windows.
"""
from __future__ import annotations

import queue
import threading
from contextlib import contextmanager
from typing import Iterator

import psycopg
from psycopg.rows import dict_row


def normalize_url(url: str) -> str:
    """Accept SQLAlchemy-style URLs too (postgresql+psycopg://, postgres://)."""
    url = url.strip()
    for prefix in ("postgresql+psycopg://", "postgresql+psycopg2://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql://" + url[len(prefix):]
    return url


class ConnectionPool:
    def __init__(self, url: str, max_size: int = 5, connect_timeout: int = 10):
        self.url = normalize_url(url)
        self.max_size = max_size
        self.connect_timeout = connect_timeout
        self._idle: queue.LifoQueue[psycopg.Connection] = queue.LifoQueue()
        self._slots = threading.BoundedSemaphore(max_size)
        self._closed = False

    def _connect(self) -> psycopg.Connection:
        # UTC sessions: timestamps come back exactly as the app wrote them (the app works in UTC)
        return psycopg.connect(self.url, row_factory=dict_row, connect_timeout=self.connect_timeout,
                               options="-c TimeZone=UTC")

    @contextmanager
    def connection(self) -> Iterator[psycopg.Connection]:
        """A connection for one unit of work. Commit or roll back before it goes back to the pool."""
        if self._closed:
            raise RuntimeError("The database pool is closed")
        self._slots.acquire()
        conn = None
        try:
            while conn is None:
                try:
                    candidate = self._idle.get_nowait()
                except queue.Empty:
                    candidate = self._connect()
                if candidate.closed or candidate.broken:
                    continue
                conn = candidate
            yield conn
        finally:
            if conn is not None:
                if conn.closed or conn.broken or self._closed:
                    conn.close()
                else:
                    if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
                        conn.rollback()
                    self._idle.put(conn)
            self._slots.release()

    def close(self) -> None:
        self._closed = True
        while True:
            try:
                self._idle.get_nowait().close()
            except queue.Empty:
                return
