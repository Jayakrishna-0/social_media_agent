"""PostgreSQL storage behind the same contract as JsonStorage (``BaseStorage``).

Each collection maps to normalized tables (app/db/migrations). A record goes in as the dict the
managers already build (``to_record(model)``) and comes back as the same dict, so HistoryManager,
ScheduleManager, UserStore and the rest work unchanged.

``mutate`` keeps the JSON semantics: the collection is loaded, ``fn`` changes it in place, and only the
records that changed are written, all in one transaction under a per-collection advisory lock, so
read-modify-write steps (angle reservation, sign-up, status changes) cannot interleave.
"""
from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from typing import Any, Callable, Iterable, Optional, TypeVar

import psycopg
from psycopg.types.json import Jsonb

from app.db.migrate import apply_migrations
from app.db.pool import ConnectionPool
from app.storage.base_storage import BaseStorage, Collection, Items, Record
from app.utils.logger import get_logger

T = TypeVar("T")
log = get_logger(__name__)

_LOCK_NAMESPACE = 727_301


# ---------------------------------------------------------------------------------------------
# small SQL helpers
# ---------------------------------------------------------------------------------------------
def _canonical(record: Record) -> str:
    return json.dumps(record, sort_keys=True, default=str)


def _wrap(row: dict[str, Any], jsonb: Iterable[str]) -> dict[str, Any]:
    out = dict(row)
    for col in jsonb:
        if col in out and out[col] is not None:
            out[col] = Jsonb(out[col])
    return out


def _upsert(cur: psycopg.Cursor, table: str, pk: tuple[str, ...], row: dict[str, Any], jsonb: Iterable[str] = ()) -> None:
    cols = list(row)
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c not in pk) or f"{pk[0]} = EXCLUDED.{pk[0]}"
    cur.execute(
        f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('%(' + c + ')s' for c in cols)}) "
        f"ON CONFLICT ({', '.join(pk)}) DO UPDATE SET {updates}",
        _wrap(row, jsonb),
    )


def _insert_many(cur: psycopg.Cursor, table: str, rows: list[dict[str, Any]], jsonb: Iterable[str] = ()) -> None:
    if not rows:
        return
    cols = list(rows[0])
    cur.executemany(
        f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('%(' + c + ')s' for c in cols)})",
        [_wrap(r, jsonb) for r in rows],
    )


def _select(cur: psycopg.Cursor, sql: str, key_col: str, keys: Optional[list[str]]) -> list[dict[str, Any]]:
    if keys is None:
        return cur.execute(sql).fetchall()
    return cur.execute(f"{sql} WHERE {key_col} = ANY(%s)", (keys,)).fetchall()


def _children(cur: psycopg.Cursor, table: str, key_col: str, keys: list[str], order: str = "position") -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = defaultdict(list)
    if keys:
        for row in cur.execute(f"SELECT * FROM {table} WHERE {key_col} = ANY(%s) ORDER BY {key_col}, {order}", (keys,)):
            grouped[row[key_col]].append(row)
    return grouped


def _pick(data: dict[str, Any], cols: Iterable[str]) -> dict[str, Any]:
    return {c: data.get(c) for c in cols}


def _split_targets(rows: list[dict]) -> tuple[list[str], list[str], list[str]]:
    """post_targets / schedule_targets rows -> (platforms, WhatsApp group ids, "<platform>:<id>" channel ids)."""
    platforms = [t["platform"] for t in rows if t["group_id"] is None]
    groups = [t["group_id"] for t in rows if t["group_id"] is not None and t["platform"] == "whatsapp"]
    channels = [f"{t['platform']}:{t['group_id']}" for t in rows if t["group_id"] is not None and t["platform"] != "whatsapp"]
    return platforms, groups, channels


def _join_targets(data: dict[str, Any]) -> list[tuple[str, Optional[str]]]:
    """The reverse of _split_targets: one row per platform, per WhatsApp group and per channel."""
    targets: list[tuple[str, Optional[str]]] = [(p, None) for p in data["platforms"]]
    targets += [("whatsapp", g) for g in data.get("whatsapp_group_ids") or []]
    for key in data.get("channel_ids") or []:
        platform, _, destination_id = key.partition(":")
        if destination_id:
            targets.append((platform, destination_id))
    return targets


# ---------------------------------------------------------------------------------------------
# collection mappers
# ---------------------------------------------------------------------------------------------
class _Mapper:
    table: str
    key_col: str

    def load(self, cur: psycopg.Cursor, keys: Optional[list[str]] = None) -> dict[str, Record]:
        raise NotImplementedError

    def write(self, cur: psycopg.Cursor, key: str, record: Record) -> None:
        raise NotImplementedError

    def delete(self, cur: psycopg.Cursor, key: str) -> bool:
        return cur.execute(f"DELETE FROM {self.table} WHERE {self.key_col} = %s", (key,)).rowcount > 0


def _json(model: Any) -> Record:
    return model.model_dump(mode="json")


class _Users(_Mapper):
    table, key_col = "users", "user_id"
    COLS = ("user_id", "email", "password_hash", "composio_user_id", "session_version", "email_verified", "created_at")
    CODE_COLS = ("otp_hash", "otp_expires_at", "otp_sent_at", "otp_attempts", "otp_purpose")

    def load(self, cur, keys=None):
        from app.auth.users import UserRecord

        sql = ("SELECT u.user_id, u.email::text AS email, u.password_hash, u.composio_user_id, u.session_version, "
               "u.email_verified, u.created_at, a.otp_hash, a.otp_expires_at, a.otp_sent_at, a.otp_attempts, a.otp_purpose "
               "FROM users u LEFT JOIN auth_codes a ON a.user_id = u.user_id")
        out = {}
        for row in _select(cur, sql, "u.user_id", keys):
            data = {k: v for k, v in row.items() if v is not None or k in self.COLS}
            out[row["user_id"]] = _json(UserRecord.model_validate(data))
        return out

    def write(self, cur, key, record):
        from app.auth.users import UserRecord

        data = _json(UserRecord.model_validate({**record, "user_id": key}))
        _upsert(cur, "users", ("user_id",), _pick(data, self.COLS))
        _upsert(cur, "auth_codes", ("user_id",), {"user_id": key, **_pick(data, self.CODE_COLS)})


class _Brands(_Mapper):
    table, key_col = "brands", "brand_id"
    COLS = ("brand_id", "user_id", "composio_user_id", "is_default", "website_url", "name", "product", "audience",
            "voice", "avoid", "competitors", "content_pillars", "key_facts", "use_in_posts", "theme_color",
            "logo_urls", "pillar_cursor", "analyzed_at", "created_at", "updated_at")

    def load(self, cur, keys=None):
        from app.schemas.brand_schema import BrandProfile

        rows = _select(cur, f"SELECT {', '.join(self.COLS)} FROM brands", "brand_id", keys)
        return {row["brand_id"]: _json(BrandProfile.model_validate(row)) for row in rows}

    def write(self, cur, key, record):
        from app.schemas.brand_schema import BrandProfile

        data = _json(BrandProfile.model_validate({**record, "brand_id": record.get("brand_id") or key}))
        data["brand_id"] = key
        _upsert(cur, "brands", ("brand_id",), _pick(data, self.COLS))


class _Topics(_Mapper):
    table, key_col = "topics", "topic_id"
    COLS = ("topic_id", "user_id", "brand_id", "name", "topic_key", "description", "source_execution_ids",
            "created_at", "updated_at")

    def load(self, cur, keys=None):
        from app.schemas.topic_schema import TopicRecord

        rows = _select(cur, f"SELECT {', '.join(self.COLS)} FROM topics", "topic_id", keys)
        return {row["topic_id"]: _json(TopicRecord.model_validate(row)) for row in rows}

    def write(self, cur, key, record):
        from app.schemas.topic_schema import TopicRecord

        data = _json(TopicRecord.model_validate({**record, "topic_id": key}))
        _upsert(cur, "topics", ("topic_id",), _pick(data, self.COLS))


class _WhatsAppGroups(_Mapper):
    table, key_col = "whatsapp_groups", "store_key"
    COLS = ("group_id", "user_id", "brand_id", "name", "selected", "enabled", "available", "discovered_at", "last_seen_at")

    def load(self, cur, keys=None):
        from app.schemas.connector_schema import WhatsAppGroup

        rows = _select(cur, f"SELECT store_key, {', '.join(self.COLS)} FROM whatsapp_groups", "store_key", keys)
        return {row["store_key"]: _json(WhatsAppGroup.model_validate(row)) for row in rows}

    def write(self, cur, key, record):
        from app.schemas.connector_schema import WhatsAppGroup

        data = _json(WhatsAppGroup.model_validate(record))
        _upsert(cur, "whatsapp_groups", ("store_key",), {"store_key": key, **_pick(data, self.COLS)})


class _Destinations(_Mapper):
    """Facebook Pages / Slack channels (connector_schema.Destination)."""

    table, key_col = "destinations", "store_key"
    COLS = ("platform", "destination_id", "user_id", "brand_id", "name", "kind", "selected", "enabled", "available",
            "can_post", "problem", "discovered_at", "last_seen_at")

    def load(self, cur, keys=None):
        from app.schemas.connector_schema import Destination

        rows = _select(cur, f"SELECT store_key, {', '.join(self.COLS)} FROM destinations", "store_key", keys)
        return {row["store_key"]: _json(Destination.model_validate(row)) for row in rows}

    def write(self, cur, key, record):
        from app.schemas.connector_schema import Destination

        data = _json(Destination.model_validate(record))
        _upsert(cur, "destinations", ("store_key",), {"store_key": key, **_pick(data, self.COLS)})


class _ConnectorStatus(_Mapper):
    table, key_col = "connector_status", "store_key"
    COLS = ("platform", "mode", "state", "connected_account_id", "capabilities", "error", "last_checked")

    def load(self, cur, keys=None):
        from app.schemas.connector_schema import ConnectorStatus

        rows = _select(cur, f"SELECT store_key, user_id, brand_id, {', '.join(self.COLS)} FROM connector_status",
                       "store_key", keys)
        return {
            row["store_key"]: _json(ConnectorStatus.model_validate(_pick(row, self.COLS)))
            | {"user_id": row["user_id"], "brand_id": row["brand_id"]}
            for row in rows
        }

    def write(self, cur, key, record):
        from app.schemas.connector_schema import ConnectorStatus

        data = _json(ConnectorStatus.model_validate(record))
        row = {"store_key": key, "user_id": record.get("user_id"), "brand_id": record.get("brand_id"),
               **_pick(data, self.COLS)}
        _upsert(cur, "connector_status", ("store_key",), row, jsonb=("capabilities",))


class _Schedules(_Mapper):
    table, key_col = "schedules", "schedule_id"
    COLS = ("schedule_id", "user_id", "brand_id", "source_execution_id", "topic_id", "original_topic", "topic_key",
            "input_type", "source_content_fingerprint", "uploaded_image", "website_url", "frequency", "weekdays",
            "timezone", "start_date", "end_date", "start_at", "end_at", "preferences", "status", "next_execution",
            "execution_count", "created_at", "updated_at")
    LAST = ("last_execution_id", "last_execution_slot_id", "last_execution_status", "last_execution_at")

    def load(self, cur, keys=None):
        from app.schemas.schedule_schema import ScheduleRecord

        rows = _select(cur, f"SELECT {', '.join(self.COLS + self.LAST)} FROM schedules", "schedule_id", keys)
        ids = [r["schedule_id"] for r in rows]
        slots = _children(cur, "schedule_slots", "schedule_id", ids)
        targets = _children(cur, "schedule_targets", "schedule_id", ids)
        out = {}
        for row in rows:
            sid = row["schedule_id"]
            data = _pick(row, self.COLS)
            data["slots"] = [{"slot_id": s["slot_id"], "time": s["time"]} for s in slots[sid]]
            data["platforms"], data["whatsapp_group_ids"], data["channel_ids"] = _split_targets(targets[sid])
            if row["last_execution_id"]:
                data["last_execution"] = {"execution_id": row["last_execution_id"], "slot_id": row["last_execution_slot_id"],
                                          "status": row["last_execution_status"], "at": row["last_execution_at"]}
            out[sid] = _json(ScheduleRecord.model_validate(data))
        return out

    def write(self, cur, key, record):
        from app.schemas.schedule_schema import ScheduleRecord

        data = _json(ScheduleRecord.model_validate({**record, "schedule_id": key}))
        last = data.get("last_execution") or {}
        row = _pick(data, self.COLS) | {
            "last_execution_id": last.get("execution_id"), "last_execution_slot_id": last.get("slot_id"),
            "last_execution_status": last.get("status"), "last_execution_at": last.get("at"),
        }
        _upsert(cur, "schedules", ("schedule_id",), row, jsonb=("preferences",))
        cur.execute("DELETE FROM schedule_slots WHERE schedule_id = %s", (key,))
        cur.execute("DELETE FROM schedule_targets WHERE schedule_id = %s", (key,))
        _insert_many(cur, "schedule_slots", [{"schedule_id": key, "position": i, "slot_id": s["slot_id"], "time": s["time"]}
                                             for i, s in enumerate(data["slots"])])
        targets = _join_targets(data)
        _insert_many(cur, "schedule_targets", [{"schedule_id": key, "position": i, "platform": p, "group_id": g}
                                               for i, (p, g) in enumerate(targets)])


class _Posts(_Mapper):
    """ExecutionRecord <-> posts + its child tables."""

    table, key_col = "posts", "execution_id"
    COLS = ("execution_id", "user_id", "brand_id", "execution_type", "status", "schedule_id", "slot_id",
            "source_execution_id", "topic_id", "original_topic", "topic_key", "input_type", "website_url",
            "website_title", "content_angle", "angle_reserved_at", "generated_content", "content_headline",
            "content_fingerprint", "content_approved", "content_description", "content_descriptions",
            "content_version_id", "caption", "whatsapp_message", "instagram_caption", "twitter_text", "hashtags",
            "image_status", "image_path", "image_variants", "image_slides", "image_version_id", "image_provider",
            "image_model", "image_concept", "image_art_style", "uploaded_image", "preferences", "request_snapshot",
            "pending_payloads", "pending_schedule", "retry_info", "errors", "warnings", "recurring_decision",
            "feed_state", "planned_for", "scheduled_time", "created_at", "started_at", "finished_at", "updated_at")
    JSONB = ("content_descriptions", "image_variants", "preferences", "request_snapshot", "pending_payloads",
             "pending_schedule", "retry_info")
    VIDEO = ("video_status", "video_path", "video_summary", "video_claims_needing_check", "video_cost_usd")
    CONTENT_VERSION = ("id", "label", "headline", "body", "caption", "whatsapp_message", "instagram_caption",
                       "twitter_text", "hashtags", "description", "created_at")
    IMAGE_VERSION = ("id", "label", "status", "concept", "alt_text", "provider", "model", "formats", "created_at")
    DESTINATION = ("destination_id", "platform", "target_id", "target_name", "status", "external_post_id", "error",
                   "error_kind", "attempts", "needs_verification", "idempotency_key", "published_at", "warnings")
    TOKENS = ("input_tokens", "output_tokens", "total_tokens", "llm_calls")
    TIMING = ("started_at", "finished_at", "seconds", "error")
    CHILD_TABLES = ("post_targets", "post_steps", "content_versions", "image_versions", "post_videos",
                    "research_sources", "post_destinations", "token_usage")
    # Fields stored outside the posts row (checked by tests/test_postgres_storage.py)
    CHILD_FIELDS = ("platforms", "whatsapp_group_ids", "channel_ids", "steps", "step_timings", "content_versions", "image_versions",
                    "research_sources", "destination_results", "token_usage", "token_usage_by_agent",
                    "total_token_usage") + VIDEO

    def load(self, cur, keys=None):
        from app.schemas.post_schema import ExecutionRecord

        rows = _select(cur, f"SELECT {', '.join(self.COLS)} FROM posts", "execution_id", keys)
        ids = [r["execution_id"] for r in rows]
        targets = _children(cur, "post_targets", "execution_id", ids)
        steps = _children(cur, "post_steps", "execution_id", ids)
        cversions = _children(cur, "content_versions", "execution_id", ids)
        ctexts = _children(cur, "content_version_texts", "execution_id", ids, order="version_position, platform")
        iversions = _children(cur, "image_versions", "execution_id", ids)
        ifiles = _children(cur, "image_version_files", "execution_id", ids, order="version_position, role, slide_index")
        videos = _children(cur, "post_videos", "execution_id", ids, order="execution_id")
        research = _children(cur, "research_sources", "execution_id", ids)
        dests = _children(cur, "post_destinations", "execution_id", ids)
        tokens = _children(cur, "token_usage", "execution_id", ids, order="kind, name")

        out = {}
        for row in rows:
            eid = row["execution_id"]
            data = dict(row)
            data["platforms"], data["whatsapp_group_ids"], data["channel_ids"] = _split_targets(targets[eid])
            data["steps"] = {s["step"]: s["status"] for s in steps[eid]}
            data["step_timings"] = {s["step"]: _pick(s, self.TIMING) for s in steps[eid] if s["started_at"] is not None}

            texts_by_version: dict[int, list[dict]] = defaultdict(list)
            for t in ctexts[eid]:
                texts_by_version[t["version_position"]].append(t)
            data["content_versions"] = [
                _pick(v, self.CONTENT_VERSION) | {
                    "texts": {t["platform"]: t["text"] for t in texts_by_version[v["position"]] if t["text"] is not None},
                    "descriptions": {t["platform"]: t["description"] for t in texts_by_version[v["position"]]
                                     if t["description"] is not None},
                }
                for v in cversions[eid]
            ]

            files_by_version: dict[int, list[dict]] = defaultdict(list)
            for f in ifiles[eid]:
                files_by_version[f["version_position"]].append(f)
            image_versions = []
            for v in iversions[eid]:
                files = files_by_version[v["position"]]
                image_versions.append(_pick(v, self.IMAGE_VERSION) | {
                    "path": next((f["path"] for f in files if f["role"] == "main"), None),
                    "variants": {f["platform"]: f["path"] for f in files if f["role"] == "variant"},
                    "slides": [f["path"] for f in sorted((f for f in files if f["role"] == "slide"),
                                                         key=lambda f: f["slide_index"])],
                })
            data["image_versions"] = image_versions

            if videos[eid]:
                data.update(_pick(videos[eid][0], self.VIDEO))
            data["research_sources"] = [_pick(r, ("fact", "source_url", "source_title")) for r in research[eid]]
            data["destination_results"] = [_pick(d, self.DESTINATION) for d in dests[eid]]
            usage = {"step": {}, "agent": {}, "total": {}}
            for t in tokens[eid]:
                usage[t["kind"]][t["name"]] = _pick(t, self.TOKENS)
            data["token_usage"] = usage["step"]
            data["token_usage_by_agent"] = usage["agent"]
            if "total" in usage["total"]:
                data["total_token_usage"] = usage["total"]["total"]
            out[eid] = _json(ExecutionRecord.model_validate(data))
        return out

    def write(self, cur, key, record):
        from app.schemas.post_schema import ExecutionRecord

        data = _json(ExecutionRecord.model_validate({**record, "execution_id": key}))
        _upsert(cur, "posts", ("execution_id",), _pick(data, self.COLS), jsonb=self.JSONB)
        for table in self.CHILD_TABLES:  # content_version_texts / image_version_files cascade from their versions
            cur.execute(f"DELETE FROM {table} WHERE execution_id = %s", (key,))

        targets = _join_targets(data)
        _insert_many(cur, "post_targets", [{"execution_id": key, "position": i, "platform": p, "group_id": g}
                                           for i, (p, g) in enumerate(targets)])
        timings = data["step_timings"]
        step_names = list(dict.fromkeys([*data["steps"], *timings]))
        _insert_many(cur, "post_steps", [
            {"execution_id": key, "position": i, "step": step, "status": data["steps"].get(step, "PENDING"),
             **{c: (timings.get(step) or {}).get(c) for c in self.TIMING}}
            for i, step in enumerate(step_names)])

        versions, texts = [], []
        for i, v in enumerate(data["content_versions"]):
            versions.append({"execution_id": key, "position": i, **_pick(v, self.CONTENT_VERSION)})
            platforms = list(dict.fromkeys([*v["texts"], *v["descriptions"]]))
            texts += [{"execution_id": key, "version_position": i, "platform": p,
                       "text": v["texts"].get(p), "description": v["descriptions"].get(p)} for p in platforms]
        _insert_many(cur, "content_versions", versions)
        _insert_many(cur, "content_version_texts", texts)

        images, files = [], []
        for i, v in enumerate(data["image_versions"]):
            images.append({"execution_id": key, "position": i, **_pick(v, self.IMAGE_VERSION)})
            base = {"execution_id": key, "version_position": i}
            if v.get("path"):
                files.append(base | {"role": "main", "platform": "", "slide_index": 0, "path": v["path"]})
            files += [base | {"role": "variant", "platform": p, "slide_index": 0, "path": path}
                      for p, path in v["variants"].items()]
            files += [base | {"role": "slide", "platform": "", "slide_index": n, "path": path}
                      for n, path in enumerate(v["slides"])]
        _insert_many(cur, "image_versions", images, jsonb=("formats",))
        _insert_many(cur, "image_version_files", files)

        video = _pick(data, self.VIDEO)
        if any(video[c] for c in self.VIDEO):
            _insert_many(cur, "post_videos", [{"execution_id": key, **video}])
        _insert_many(cur, "research_sources", [{"execution_id": key, "position": i, **_pick(r, ("fact", "source_url", "source_title"))}
                                               for i, r in enumerate(data["research_sources"])])
        _insert_many(cur, "post_destinations", [{"execution_id": key, "position": i, **_pick(d, self.DESTINATION)}
                                                for i, d in enumerate(data["destination_results"])])
        usage = [("step", n, u) for n, u in data["token_usage"].items()]
        usage += [("agent", n, u) for n, u in data["token_usage_by_agent"].items()]
        usage.append(("total", "total", data["total_token_usage"]))
        _insert_many(cur, "token_usage", [{"execution_id": key, "kind": k, "name": n, **_pick(u, self.TOKENS)}
                                          for k, n, u in usage])


MAPPERS: dict[Collection, _Mapper] = {
    Collection.USERS: _Users(),
    Collection.BRANDS: _Brands(),
    Collection.TOPICS: _Topics(),
    Collection.WHATSAPP_GROUPS: _WhatsAppGroups(),
    Collection.DESTINATIONS: _Destinations(),
    Collection.CONNECTOR_STATUS: _ConnectorStatus(),
    Collection.SCHEDULES: _Schedules(),
    Collection.HISTORY: _Posts(),
}


# ---------------------------------------------------------------------------------------------
# the storage
# ---------------------------------------------------------------------------------------------
class PostgresStorage(BaseStorage):
    def __init__(self, url: str, pool_size: int = 5):
        self.pool = ConnectionPool(url, max_size=pool_size)

    # -- transactions (sync, run in a worker thread) ---------------------------------------
    def _read(self, fn: Callable[[psycopg.Cursor], T]) -> T:
        with self.pool.connection() as conn:
            with conn.transaction():
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                with conn.cursor() as cur:
                    return fn(cur)

    def _write(self, collection: Collection, fn: Callable[[psycopg.Cursor], T]) -> T:
        # READ COMMITTED: every statement after the lock sees what the previous holder committed
        with self.pool.connection() as conn:
            with conn.transaction():
                conn.execute("SELECT pg_advisory_xact_lock(%s, hashtext(%s))", (_LOCK_NAMESPACE, collection.value))
                with conn.cursor() as cur:
                    return fn(cur)

    # -- BaseStorage --------------------------------------------------------------------------
    async def initialize(self) -> None:
        def init() -> list[str]:
            with self.pool.connection() as conn:
                return apply_migrations(conn)

        await asyncio.to_thread(init)

    async def get(self, collection: Collection, key: str) -> Optional[Record]:
        mapper = MAPPERS[collection]
        found = await asyncio.to_thread(self._read, lambda cur: mapper.load(cur, [key]))
        return found.get(key)

    async def list(self, collection: Collection) -> list[Record]:
        mapper = MAPPERS[collection]
        found = await asyncio.to_thread(self._read, lambda cur: mapper.load(cur))
        return list(found.values())

    async def upsert(self, collection: Collection, key: str, value: Record) -> None:
        mapper = MAPPERS[collection]
        await asyncio.to_thread(self._write, collection, lambda cur: mapper.write(cur, key, value))

    async def delete(self, collection: Collection, key: str) -> bool:
        mapper = MAPPERS[collection]
        return await asyncio.to_thread(self._write, collection, lambda cur: mapper.delete(cur, key))

    async def mutate(self, collection: Collection, fn: Callable[[Items], T]) -> T:
        mapper = MAPPERS[collection]

        def txn(cur: psycopg.Cursor) -> T:
            items = mapper.load(cur)
            before = {k: _canonical(v) for k, v in items.items()}
            result = fn(items)
            for key in before.keys() - items.keys():
                mapper.delete(cur, key)
            for key, record in items.items():
                if before.get(key) != _canonical(record):
                    mapper.write(cur, key, record)
            return result

        return await asyncio.to_thread(self._write, collection, txn)

    # -- targeted reads and writes (see BaseStorage.find) ---------------------------------------
    _SQL_OPS = {"<": "<", "<=": "<=", ">": ">", ">=": ">="}

    def _find_keys(self, cur: psycopg.Cursor, collection: Collection, *, where: Optional[dict[str, Any]] = None,
                   visible_only: bool = False, order_by: Optional[str] = None, descending: bool = False,
                   limit: Optional[int] = None, offset: int = 0, count: bool = False) -> Any:
        from app.auth.context import OWNER_USER_ID, current_user_or_none

        mapper = MAPPERS[collection]
        columns = set(getattr(mapper, "COLS", ())) | {mapper.key_col}
        clauses, params = [], []
        for field, cond in (where or {}).items():
            if field == "owner":
                column = f"coalesce(user_id, '{OWNER_USER_ID}')"
            elif field in columns:
                column = field
            else:
                raise ValueError(f"{collection.value}: cannot filter on {field!r}")
            if isinstance(cond, tuple):
                op, expected = cond
                if op == "!=":
                    clauses.append(f"{column} IS NOT NULL" if expected is None else f"{column} IS DISTINCT FROM %s")
                    params += [] if expected is None else [expected]
                else:
                    clauses.append(f"{column} {self._SQL_OPS[op]} %s")
                    params.append(expected)
            elif isinstance(cond, list):
                clauses.append(f"{column} = ANY(%s)")
                params.append(list(cond))
            elif cond is None:
                clauses.append(f"{column} IS NULL")
            else:
                clauses.append(f"{column} = %s")
                params.append(cond)
        user = current_user_or_none() if visible_only else None
        if user is not None:  # app.auth.context.visible(), in SQL
            clauses.append(f"coalesce(user_id, '{OWNER_USER_ID}') = %s")
            params.append(user.user_id)
            if user.brand_id is not None:
                clauses.append("(brand_id = %s OR brand_id IS NULL)" if user.default_brand else "brand_id = %s")
                params.append(user.brand_id)
        sql_where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        if count:
            return cur.execute(f"SELECT count(*) AS n FROM {mapper.table}{sql_where}", params).fetchone()["n"]
        sql = f"SELECT {mapper.key_col} AS k FROM {mapper.table}{sql_where}"
        if order_by:
            if order_by not in columns:
                raise ValueError(f"{collection.value}: cannot sort on {order_by!r}")
            sql += f" ORDER BY {order_by} {'DESC' if descending else 'ASC'} NULLS {'LAST' if descending else 'FIRST'}"
        if limit is not None:
            sql += " LIMIT %s"
            params.append(limit)
        if offset:
            sql += " OFFSET %s"
            params.append(offset)
        return [row["k"] for row in cur.execute(sql, params).fetchall()]

    def _load_ordered(self, cur: psycopg.Cursor, collection: Collection, keys: list[str]) -> list[Record]:
        found = MAPPERS[collection].load(cur, keys) if keys else {}
        return [found[k] for k in keys if k in found]

    async def find(self, collection: Collection, **kwargs: Any) -> list[Record]:
        def read(cur: psycopg.Cursor) -> list[Record]:
            return self._load_ordered(cur, collection, self._find_keys(cur, collection, **kwargs))

        return await asyncio.to_thread(self._read, read)

    async def count(self, collection: Collection, **kwargs: Any) -> int:
        return await asyncio.to_thread(self._read, lambda cur: self._find_keys(cur, collection, count=True, **kwargs))

    async def mutate_one(self, collection: Collection, key: str, fn, *, related: Optional[dict[str, Any]] = None):
        mapper = MAPPERS[collection]

        def txn(cur: psycopg.Cursor):
            current = mapper.load(cur, [key]).get(key)
            others = self._load_ordered(cur, collection, self._find_keys(cur, collection, **related)) if related else []
            result, record = fn(current, others)
            if record is not None and (current is None or _canonical(current) != _canonical(record)):
                mapper.write(cur, key, record)
            return result

        return await asyncio.to_thread(self._write, collection, txn)

    async def find_destination(self, idempotency_key: str) -> Optional[Record]:
        from app.schemas.post_schema import DestinationResult

        cols = _Posts.DESTINATION

        def read(cur: psycopg.Cursor) -> Optional[Record]:
            row = cur.execute(f"SELECT {', '.join(cols)} FROM post_destinations WHERE idempotency_key = %s LIMIT 1",
                              (idempotency_key,)).fetchone()
            return _json(DestinationResult.model_validate(row)) if row else None

        return await asyncio.to_thread(self._read, read)

    async def close(self) -> None:
        await asyncio.to_thread(self.pool.close)
