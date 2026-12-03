"""JSON file storage with atomic writes, cross-process file locks, backups and corruption recovery.

Suitable for a single-instance deployment. High-concurrency production deployments should
move to a transactional database by implementing ``BaseStorage``.
"""
from __future__ import annotations

import asyncio
import copy
import json
import os
import shutil
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional, TypeVar

from filelock import FileLock, Timeout

from app.storage.base_storage import BaseStorage, Collection, Items, Record, StorageError
from app.utils.logger import get_logger

T = TypeVar("T")
log = get_logger(__name__)

SCHEMA_VERSION = 1
LOCK_TIMEOUT_SECONDS = 15


class JsonStorage(BaseStorage):
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._locks: dict[Collection, FileLock] = {
            c: FileLock(str(self._path(c)) + ".lock", timeout=LOCK_TIMEOUT_SECONDS) for c in Collection
        }

    # -- paths ---------------------------------------------------------------
    def _path(self, collection: Collection) -> Path:
        return self.data_dir / f"{collection.value}.json"

    def _backup_path(self, collection: Collection) -> Path:
        return self.data_dir / f"{collection.value}.json.bak"

    # -- low level (sync, called under lock in a worker thread) ---------------
    @staticmethod
    def _parse(raw: str) -> Items:
        doc = json.loads(raw)
        if isinstance(doc, dict) and isinstance(doc.get("items"), dict):
            items = doc["items"]
        elif isinstance(doc, dict) and "items" not in doc:
            items = doc  # tolerate a bare mapping written by hand
        else:
            raise ValueError("unexpected document shape")
        if not all(isinstance(k, str) and isinstance(v, dict) for k, v in items.items()):
            raise ValueError("items must map string keys to objects")
        return items

    def _read_sync(self, collection: Collection) -> Items:
        path = self._path(collection)
        if not path.exists():
            return {}
        try:
            return self._parse(path.read_text(encoding="utf-8") or '{"items": {}}')
        except (ValueError, OSError) as exc:
            return self._recover_sync(collection, exc)

    def _recover_sync(self, collection: Collection, exc: Exception) -> Items:
        path, backup = self._path(collection), self._backup_path(collection)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        quarantine = path.with_name(f"{path.name}.corrupt-{stamp}")
        log.error("Corrupted storage file %s (%s); quarantining to %s", path.name, exc, quarantine.name)
        try:
            shutil.copy2(path, quarantine)
        except OSError:
            log.exception("Could not quarantine %s", path)
        items: Items = {}
        if backup.exists():
            try:
                items = self._parse(backup.read_text(encoding="utf-8"))
                log.warning("Restored %s from backup (%d records)", path.name, len(items))
            except (ValueError, OSError):
                log.error("Backup for %s is also unreadable; starting empty", path.name)
        self._write_sync(collection, items, make_backup=False)
        return items

    def _write_sync(self, collection: Collection, items: Items, make_backup: bool = True) -> None:
        path = self._path(collection)
        payload = json.dumps(
            {"schema_version": SCHEMA_VERSION, "collection": collection.value, "items": items},
            indent=2,
            ensure_ascii=False,
            default=str,
        )
        fd, tmp_name = tempfile.mkstemp(prefix=f".{collection.value}.", suffix=".tmp", dir=self.data_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            if make_backup and path.exists():
                shutil.copy2(path, self._backup_path(collection))
            self._replace_with_retry(tmp_name, path)
        except BaseException:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

    @staticmethod
    def _replace_with_retry(src: str, dst: Path, attempts: int = 5) -> None:
        # On Windows os.replace can fail transiently while another process (AV, indexer) holds dst.
        for i in range(attempts):
            try:
                os.replace(src, dst)
                return
            except PermissionError:
                if i == attempts - 1:
                    raise
                time.sleep(0.05 * (i + 1))

    def _locked(self, collection: Collection, fn: Callable[[], T]) -> T:
        lock = self._locks[collection]
        try:
            with lock:
                return fn()
        except Timeout as exc:
            raise StorageError(f"Timed out waiting for lock on {collection.value}") from exc

    # -- public async API ---------------------------------------------------
    async def initialize(self) -> None:
        def init() -> None:
            for c in Collection:
                if not self._path(c).exists():
                    self._locked(c, lambda c=c: self._write_sync(c, {}, make_backup=False))
                else:
                    self._locked(c, lambda c=c: self._read_sync(c))

        await asyncio.to_thread(init)

    async def get(self, collection: Collection, key: str) -> Optional[Record]:
        items = await asyncio.to_thread(self._locked, collection, lambda: self._read_sync(collection))
        value = items.get(key)
        return copy.deepcopy(value) if value is not None else None

    async def list(self, collection: Collection) -> list[Record]:
        items = await asyncio.to_thread(self._locked, collection, lambda: self._read_sync(collection))
        return [copy.deepcopy(v) for v in items.values()]

    async def upsert(self, collection: Collection, key: str, value: Record) -> None:
        def op(items: Items) -> None:
            items[key] = value

        await self.mutate(collection, op)

    async def delete(self, collection: Collection, key: str) -> bool:
        def op(items: Items) -> bool:
            return items.pop(key, None) is not None

        return await self.mutate(collection, op)

    async def mutate(self, collection: Collection, fn: Callable[[Items], T]) -> T:
        def txn() -> T:
            items = self._read_sync(collection)
            snapshot = json.dumps(items, sort_keys=True, default=str)
            result = fn(items)
            if json.dumps(items, sort_keys=True, default=str) != snapshot:
                self._write_sync(collection, items)
            return result

        return await asyncio.to_thread(self._locked, collection, txn)


def to_record(model: Any) -> Record:
    """Serialise a pydantic model to a JSON-safe dict."""
    return model.model_dump(mode="json")
