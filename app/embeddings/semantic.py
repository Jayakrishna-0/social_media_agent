"""Meaning-based checks and search over PostgreSQL + pgvector.

Every method is an addition to a word-based check that still runs: when embeddings are off (no model,
JSON storage) the methods return "nothing found" and the app behaves exactly as before.

* angle_conflict / content_duplicate: a recent post of the same owner and topic says the same thing
  in other words.
* new_ideas / remember_ideas: Step 3 ideas already shown to this brand are not suggested again.
* store_page / relevant_passages: website text kept as passages; the writer gets the relevant ones.
* search_posts: hybrid search (keywords + meaning, merged by reciprocal rank fusion).
* refresh_post / backfill: embeddings are filled after a post is saved, off the request path.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
from typing import Any, Iterable, Optional, Sequence

from app.auth.context import OWNER_USER_ID, UserContext, current_user_or_none
from app.embeddings.embedder import Embedder, Kind
from app.utils.logger import get_logger

log = get_logger(__name__)

_HOLDING = ("PENDING", "RUNNING", "COMPLETED", "PARTIALLY_COMPLETED")  # as HistoryManager._ANGLE_HOLDING_STATUSES


def _vec(values: Sequence[float]) -> str:
    return "[" + ",".join(f"{x:.7f}" for x in values) + "]"


def _visible_sql(user: Optional[UserContext], alias: str = "") -> tuple[str, dict[str, Any]]:
    """SQL for app.auth.context.visible(): the current user's rows, and the selected brand's."""
    a = f"{alias}." if alias else ""
    if user is None:
        return "TRUE", {}
    sql = f"coalesce({a}user_id, '{OWNER_USER_ID}') = %(vis_user)s"
    params: dict[str, Any] = {"vis_user": user.user_id}
    if user.brand_id is not None:
        sql += f" AND ({a}brand_id = %(vis_brand)s" + (f" OR {a}brand_id IS NULL)" if user.default_brand else ")")
        params["vis_brand"] = user.brand_id
    return sql, params


def _by_sentence(block: str, target: int) -> list[str]:
    parts, current = [], ""
    for sentence in re.split(r"(?<=[.!?])\s+", block):
        while len(sentence) > target:  # a "sentence" with no stops (lists, tables)
            if current:
                parts.append(current)
                current = ""
            parts.append(sentence[:target])
            sentence = sentence[target:]
        if current and len(current) + len(sentence) + 1 > target:
            parts.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        parts.append(current)
    return parts


def split_passages(text: str, target: int = 700) -> list[str]:
    """Passages of at most ``target`` characters that follow the page's own blocks (lines/paragraphs).

    A block is never glued to an unrelated one, except short pieces (headings, menu items) which join
    the next block; a long block is split at sentence ends.
    """
    passages, short = [], ""
    for block in (b.strip() for b in re.split(r"\n+", text or "")):
        if not block:
            continue
        for part in ([block] if len(block) <= target else _by_sentence(block, target)):
            if short and len(short) + len(part) + 1 <= target:
                part = f"{short}\n{part}"
            elif short:
                passages.append(short)
            short = ""
            if len(part) < target // 4:
                short = part  # wait for the next block
            else:
                passages.append(part)
    if short:
        passages.append(short)
    return passages


class SemanticIndex:
    def __init__(self, pool, embedder: Optional[Embedder], *, angle_threshold: float, content_threshold: float,
                 idea_threshold: float):
        self.pool = pool
        self.embedder = embedder
        self.angle_threshold = angle_threshold
        self.content_threshold = content_threshold
        self.idea_threshold = idea_threshold
        self._tasks: set[asyncio.Task] = set()

    # -- basics ---------------------------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return self.embedder is not None and self.embedder.available

    @property
    def model_name(self) -> str:
        return self.embedder.model_name if self.embedder else ""

    async def embed(self, texts: Sequence[str], kind: Kind = "similarity") -> Optional[list[list[float]]]:
        if not self.enabled or not texts:
            return None
        return await asyncio.to_thread(self.embedder.encode, list(texts), kind)

    def _query(self, sql: str, params: Any = None, fetch: bool = True) -> list[dict]:
        with self.pool.connection() as conn:
            cur = conn.execute(sql, params)
            rows = cur.fetchall() if fetch and cur.description else []
            conn.commit()
        return rows

    async def query(self, sql: str, params: Any = None, fetch: bool = True) -> list[dict]:
        return await asyncio.to_thread(self._query, sql, params, fetch)

    # -- angles and duplicate posts ------------------------------------------------------------
    async def angle_conflict(self, execution_id: str, owner: str, brand_id: Optional[str], topic_key: str,
                             angle: str, lookback: int) -> Optional[str]:
        """A recent angle of the same owner, brand and topic that means the same thing, else None."""
        vectors = await self.embed([angle])
        if not vectors:
            return None
        rows = await self.query(
            "SELECT content_angle, 1 - (angle_embedding <=> %(v)s::vector) AS sim FROM ("
            "  SELECT content_angle, angle_embedding FROM posts"
            "  WHERE execution_id <> %(eid)s AND topic_key = %(topic)s AND coalesce(user_id, %(owner_default)s) = %(owner)s"
            "    AND brand_id IS NOT DISTINCT FROM %(brand)s AND status = ANY(%(holding)s) AND content_angle IS NOT NULL"
            "  ORDER BY created_at DESC LIMIT %(lookback)s) recent "
            "WHERE angle_embedding IS NOT NULL ORDER BY sim DESC LIMIT 1",
            {"v": _vec(vectors[0]), "eid": execution_id, "topic": topic_key, "owner": owner,
             "owner_default": OWNER_USER_ID, "brand": brand_id, "holding": list(_HOLDING), "lookback": lookback},
        )
        if rows and rows[0]["sim"] >= self.angle_threshold:
            log.info("Angle '%s' means the same as recent angle '%s' (%.2f)", angle, rows[0]["content_angle"], rows[0]["sim"])
            return rows[0]["content_angle"]
        return None

    async def content_duplicate(self, text: str, candidate_ids: Iterable[str]) -> Optional[tuple[str, float]]:
        """The most similar of ``candidate_ids`` (recent posts already compared by words) when it says the same."""
        ids = [i for i in candidate_ids if i]
        if not ids or not text.strip():
            return None
        vectors = await self.embed([text])
        if not vectors:
            return None
        rows = await self.query(
            "SELECT execution_id, 1 - (content_embedding <=> %(v)s::vector) AS sim FROM posts "
            "WHERE execution_id = ANY(%(ids)s) AND content_embedding IS NOT NULL ORDER BY sim DESC LIMIT 1",
            {"v": _vec(vectors[0]), "ids": ids},
        )
        if rows and rows[0]["sim"] >= self.content_threshold:
            return rows[0]["execution_id"], float(rows[0]["sim"])
        return None

    # -- filling embeddings -----------------------------------------------------------------------
    def schedule_refresh(self, execution_id: str) -> None:
        """Fill this post's missing embeddings in the background (never delays the caller)."""
        if not self.enabled:
            return
        try:
            task = asyncio.get_running_loop().create_task(self._refresh_safely(execution_id))
        except RuntimeError:
            return
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _refresh_safely(self, execution_id: str) -> None:
        try:
            await self.refresh_posts([execution_id])
        except Exception as exc:  # the backfill job retries later
            log.warning("Could not embed post %s: %s", execution_id, exc)

    async def refresh_posts(self, execution_ids: Optional[list[str]] = None, limit: int = 50) -> int:
        """Embed posts whose angle or text has no embedding yet. Returns how many were updated."""
        if not self.enabled:
            return 0
        where = "execution_id = ANY(%(ids)s) AND " if execution_ids is not None else ""
        rows = await self.query(
            "SELECT execution_id, content_angle, content_headline, generated_content, "
            "angle_embedding IS NULL AND content_angle IS NOT NULL AS need_angle, "
            "content_embedding IS NULL AND generated_content IS NOT NULL AS need_content FROM posts "
            f"WHERE {where}((angle_embedding IS NULL AND content_angle IS NOT NULL) "
            "OR (content_embedding IS NULL AND generated_content IS NOT NULL)) LIMIT %(limit)s",
            {"ids": execution_ids, "limit": limit},
        )
        jobs: list[tuple[str, str, str, str]] = []  # (execution_id, column, guard column, text)
        for r in rows:
            if r["need_angle"]:
                jobs.append((r["execution_id"], "angle_embedding", "content_angle", r["content_angle"]))
            if r["need_content"]:
                text = f"{r['content_headline'] or ''}\n{r['generated_content']}".strip()
                jobs.append((r["execution_id"], "content_embedding", "generated_content", text))
        if not jobs:
            return 0
        vectors = await self.embed([j[3] for j in jobs])
        if not vectors:
            return 0
        guards = {r["execution_id"]: r for r in rows}

        def write() -> None:
            with self.pool.connection() as conn:
                for (eid, column, guard, _), vector in zip(jobs, vectors):
                    # only if the text is still what was embedded (it may have changed meanwhile)
                    conn.execute(
                        f"UPDATE posts SET {column} = %s::vector, embedding_model = %s "
                        f"WHERE execution_id = %s AND {guard} IS NOT DISTINCT FROM %s",
                        (_vec(vector), self.model_name, eid, guards[eid][guard]),
                    )
                conn.commit()

        await asyncio.to_thread(write)
        return len({j[0] for j in jobs})

    async def backfill(self) -> None:
        """Scheduler job: catch up on anything the background refresh missed."""
        try:
            done = await self.refresh_posts()
            if done:
                log.info("Embedded %d post(s)", done)
        except Exception:
            log.exception("Embedding backfill failed")

    # -- Step 3 ideas -------------------------------------------------------------------------------
    @staticmethod
    def _idea_text(idea: Any) -> str:
        return f"{idea.title}. {idea.angle or ''}".strip()

    async def new_ideas(self, ideas: list[Any]) -> tuple[list[Any], list[str]]:
        """Split ideas into new ones and repeats of ideas this brand was shown before (titles)."""
        if not ideas or not self.enabled:
            return ideas, []
        vectors = await self.embed([self._idea_text(i) for i in ideas])
        if not vectors:
            return ideas, []
        vis, params = _visible_sql(current_user_or_none())
        fresh, repeats, kept_vectors = [], [], []
        for idea, vector in zip(ideas, vectors):
            rows = await self.query(
                f"SELECT title, 1 - (embedding <=> %(v)s::vector) AS sim FROM idea_suggestions WHERE {vis} "
                "ORDER BY embedding <=> %(v)s::vector LIMIT 1", {"v": _vec(vector), **params})
            within = max((sum(a * b for a, b in zip(vector, k)) for k in kept_vectors), default=0.0)
            if (rows and rows[0]["sim"] >= self.idea_threshold) or within >= self.idea_threshold:
                repeats.append(idea.title)
            else:
                fresh.append(idea)
                kept_vectors.append(vector)
        return fresh, repeats

    async def remember_ideas(self, ideas: list[Any]) -> None:
        if not ideas or not self.enabled:
            return
        vectors = await self.embed([self._idea_text(i) for i in ideas])
        if not vectors:
            return
        user = current_user_or_none()
        rows = [(user.user_id if user else None, user.brand_id if user and not user.default_brand else None,
                 i.title, i.description, i.angle, i.audience, getattr(i.format, "value", i.format), i.why_it_works,
                 _vec(v), self.model_name) for i, v in zip(ideas, vectors)]

        def write() -> None:
            with self.pool.connection() as conn:
                conn.cursor().executemany(
                    "INSERT INTO idea_suggestions (user_id, brand_id, title, description, angle, audience, format, "
                    "why_it_works, embedding, embedding_model) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::vector, %s)",
                    rows)
                conn.commit()

        await asyncio.to_thread(write)

    # -- website passages (RAG) -----------------------------------------------------------------
    async def store_page(self, url: str, text: str) -> int:
        """Keep a page's text as embedded passages for the current user and brand. Returns the count."""
        passages = split_passages(text)
        if not passages or not self.enabled:
            return 0
        vectors = await self.embed(passages, "document")
        if not vectors:
            return 0
        user = current_user_or_none()
        owner = user.user_id if user else None
        brand = user.brand_id if user and not user.default_brand else None
        hashes = [hashlib.sha256(p.encode()).hexdigest() for p in passages]

        def write() -> None:
            with self.pool.connection() as conn:
                # the page's current text replaces what an earlier visit stored
                conn.execute(
                    "DELETE FROM brand_knowledge_chunks WHERE user_id IS NOT DISTINCT FROM %s "
                    "AND brand_id IS NOT DISTINCT FROM %s AND source_url = %s AND NOT (content_hash = ANY(%s))",
                    (owner, brand, url, hashes))
                conn.cursor().executemany(
                    "INSERT INTO brand_knowledge_chunks (user_id, brand_id, source_url, chunk_index, content, content_hash, "
                    "embedding, embedding_model) VALUES (%s, %s, %s, %s, %s, %s, %s::vector, %s) ON CONFLICT DO NOTHING",
                    [(owner, brand, url, n, p, h, _vec(v), self.model_name)
                     for n, (p, h, v) in enumerate(zip(passages, hashes, vectors))])
                conn.commit()

        await asyncio.to_thread(write)
        return len(passages)

    async def relevant_passages(self, url: str, query: str, max_chars: int) -> Optional[str]:
        """The page's passages most relevant to ``query`` (meaning + keywords), in page order."""
        if not self.enabled or not query.strip():
            return None
        vectors = await self.embed([query], "query")
        if not vectors:
            return None
        user = current_user_or_none()
        owner = user.user_id if user else None
        brand = user.brand_id if user and not user.default_brand else None
        rows = await self.query(
            "WITH page AS (SELECT chunk_id, chunk_index, content, embedding, search_tsv FROM brand_knowledge_chunks "
            "  WHERE user_id IS NOT DISTINCT FROM %(owner)s AND brand_id IS NOT DISTINCT FROM %(brand)s AND source_url = %(url)s), "
            "sem AS (SELECT chunk_id, row_number() OVER (ORDER BY embedding <=> %(v)s::vector) AS r FROM page), "
            "kw AS (SELECT chunk_id, row_number() OVER (ORDER BY ts_rank(search_tsv, q) DESC) AS r "
            "  FROM page, websearch_to_tsquery('english', %(q)s) q WHERE search_tsv @@ q), "
            "ranked AS (SELECT chunk_id, sum(1.0 / (60 + r)) AS score FROM (SELECT * FROM sem UNION ALL SELECT * FROM kw) x "
            "  GROUP BY chunk_id) "
            "SELECT p.chunk_index, p.content, ranked.score FROM ranked JOIN page p USING (chunk_id) ORDER BY ranked.score DESC",
            {"owner": owner, "brand": brand, "url": url, "v": _vec(vectors[0]), "q": query},
        )
        chosen, used = [], 0
        for row in rows:
            if used + len(row["content"]) > max_chars and chosen:
                continue
            chosen.append(row)
            used += len(row["content"]) + 2
            if used >= max_chars:
                break
        if not chosen:
            return None
        return "\n\n".join(r["content"] for r in sorted(chosen, key=lambda r: r["chunk_index"]))[:max_chars]

    # -- search -------------------------------------------------------------------------------------
    async def search_posts(self, query: str, limit: int = 20) -> list[tuple[str, float]]:
        """The current user's posts best matching ``query``: keywords and meaning, merged by rank."""
        query = query.strip()
        if not query:
            return []
        vis, params = _visible_sql(current_user_or_none())
        vectors = await self.embed([query], "query")
        sem = ""
        if vectors:
            sem = ("UNION ALL SELECT execution_id, row_number() OVER (ORDER BY least("
                   "coalesce(content_embedding <=> %(v)s::vector, 2), coalesce(angle_embedding <=> %(v)s::vector, 2))) AS r "
                   "FROM vis WHERE content_embedding IS NOT NULL OR angle_embedding IS NOT NULL")
            params["v"] = _vec(vectors[0])
        rows = await self.query(
            f"WITH vis AS (SELECT execution_id, search_tsv, content_embedding, angle_embedding FROM posts WHERE {vis}), "
            "kw AS (SELECT execution_id, row_number() OVER (ORDER BY ts_rank(search_tsv, q) DESC) AS r "
            "  FROM vis, websearch_to_tsquery('english', %(q)s) q WHERE search_tsv @@ q) "
            f"SELECT execution_id, sum(1.0 / (60 + r)) AS score FROM (SELECT * FROM kw {sem}) x "
            "WHERE r <= 50 GROUP BY execution_id ORDER BY score DESC LIMIT %(limit)s",
            {**params, "q": query, "limit": limit},
        )
        return [(r["execution_id"], float(r["score"])) for r in rows]

    async def close(self) -> None:
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
