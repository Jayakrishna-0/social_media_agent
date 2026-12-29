# How the project works — workflow and code flow

This file explains the **social_media_agent** project in two layers:

1. **The project and its workflow:** what the app does and the journey a post takes, in plain terms.
2. **The code flow, file to file:** for each real flow (startup, login, creating a post, scheduling, the Feed, images, video, publishing), the exact files and functions the code passes through, in order, with short excerpts from the code.

For a reference of what is in each individual file, see [PROJECT_WORKFLOW.md](PROJECT_WORKFLOW.md).

---

# Part 0 — The project

## What it is

A web app that **writes, illustrates and publishes social media posts automatically**. You give it a topic, some text, a script, an image or a website link. A team of AI agents then:

- researches the topic and picks a fresh angle,
- writes the post,
- designs an ad image (and, if asked, a short motion-graphics video),
- writes a caption for each platform,
- publishes to **LinkedIn, Instagram, X (Twitter) and WhatsApp groups**.

You can review a post before it goes out, post it once, or have the app keep posting fresh content on a schedule.

## Who does what

| Part | Built with | Job |
|---|---|---|
| **Web UI** | Plain HTML/CSS/JS (`app/web`) | Pages: Create, Feed, Queue, Posts, Schedules, Brands, Connections, Login |
| **API** | FastAPI (`app/api`) | Receives UI requests, checks who you are, calls the services |
| **Agents** | Agno + OpenAI (`app/agents`) | An orchestrator plus specialists: topic, research, writer, image, video, captions, formatter, poster |
| **Tools** | Plain Python (`app/tools`) | Read websites, search the web, call the image model, format text |
| **Integrations** | Composio (`app/integrations`) | Talk to LinkedIn, Instagram, X and WhatsApp |
| **Scheduler** | APScheduler (`app/scheduler`) | Repeating schedules and the Feed's timed posts |
| **Video** | Claude Code + Node + headless Chrome + ffmpeg (`app/video`, `renderer`) | Build an animated film and render it to MP4 |
| **Storage** | JSON files (`app/storage`, `data/`) | Users, brands, post history, schedules, connections |

## The three ways a post goes out

| Mode | Where you start | What happens |
|---|---|---|
| **Once** | Create → "Post once now" | One post is made and published (optionally after your review). |
| **Repeating** | Create → "Repeat on a schedule" | The first post goes out, then a fresh one every hour / 6 h / 12 h / day until the end date. |
| **Feed** | Feed page | The app makes drafts for a brand. You edit each one, then **Schedule** (once or repeating), **Post now** or **Skip**. |

## The workflow of one post

```
  YOU (browser)
    │  topic / text / website / image  + platforms + "review first?"
    ▼
 ┌─────────────────────────── API (FastAPI) ───────────────────────────┐
 │  who are you? (login cookie or API key) → which brand?              │
 └──────────────────────────────┬──────────────────────────────────────┘
                                ▼
 ┌──────────────────── ORCHESTRATOR (the manager agent) ───────────────┐
 │ 1. Brand       load your brand's voice, colours, logo               │
 │ 2. Analyse     read the website / understand the input              │
 │ 3. Angle       pick a fresh angle not used before                   │
 │ 4. Research    search the web for current facts                     │
 │ 5. Write       write the post (rewrite if too similar to old posts) │
 │ 6. Image       plan → generate → check spelling → add logo          │
 │ 7. Video       (optional) script → voice → animated film → MP4      │
 │ 8. Captions    one caption + hashtags per platform                  │
 │ 9. Format      fit each platform's rules and length limits          │
 └──────────────────────────────┬──────────────────────────────────────┘
                                ▼
                 review on? ── yes ──► WAITING FOR YOU
                                │        edit · regenerate · add video
                                │        approve / Post now / Schedule / Skip
                                ▼ no / approved
 ┌────────────────────── PUBLISH (Poster agent) ───────────────────────┐
 │ LinkedIn · Instagram · X · WhatsApp groups   (via Composio)         │
 └──────────────────────────────┬──────────────────────────────────────┘
                                ▼
   result saved: COMPLETED · PARTIALLY_COMPLETED · FAILED
                                │
         repeat chosen? ──► schedule created ──► scheduler runs the whole
                                                 workflow again each time
```

Every step saves progress to `data/posting_history.json`, so the UI can show live progress, and nothing is lost if one platform fails.

## The code layers (top calls down, never up)

```
app/web/*  (browser)
   │  fetch /api/...
   ▼
app/main.py ── app/api/*  ── app/dependencies.py (builds every service once; checks login)
                  │
      ┌───────────┼──────────────────────────┐
      ▼           ▼                          ▼
app/agents/*   app/scheduler/*          app/auth/*
      │           │ (runs agents on time)
      ├──► app/tools/*         (websites, search, images, formatting)
      ├──► app/integrations/*  (Composio → social platforms)
      ├──► app/video/* + renderer/*  (films → MP4)
      ▼
app/storage/* ──► data/*.json        app/schemas/* (shared data shapes)
app/utils/*   (logging, retries, safety, media helpers — used everywhere)
```

## Map of the code flows below

| Part | Flow | Start here |
|---|---|---|
| 1 | App startup · authenticated requests · accounts · brand setup · connecting platforms · media | [app/main.py](app/main.py) |
| 2 | Create once · review/approve · repeating schedules · Feed · restart recovery | [app/api/posts.py](app/api/posts.py) |
| 3 | Image generation · video generation · publishing · logging and errors | [app/agents/orchestrator.py](app/agents/orchestrator.py) |


---

## Part 1 — Startup, security, accounts and setup

All paths are relative to the `social_media_agent` folder. Every function named here was checked against the source.

---

### Flow 1 — App startup

`uvicorn app.main:app` imports `app.main` and asks it for the `app` attribute. A module-level `__getattr__` builds the FastAPI app only when someone asks for it, so tests can import the module without side effects. `create_app` loads settings, sets up logging, registers exception handlers and routers, and mounts the web UI. The heavy work (building every service and starting the scheduler) waits for the ASGI **lifespan** startup event, where `build_container` wires the object graph and `AppContainer.startup` prepares storage, the owner account, crash recovery and scheduled jobs.

```
uvicorn app.main:app
   │
   ▼
app/main.py  __getattr__("app") ──► create_app()
   │                                  │ get_settings()  ──► app/config.py  Settings() (.env, lru_cache)
   │                                  │ settings.ensure_directories()
   │                                  │ setup_logging()            (app/utils/logger.py)
   │                                  │ FastAPI(lifespan=lifespan) + CORSMiddleware (optional)
   │                                  │ register_exception_handlers(app)
   │                                  │ include_router(health, auth)  + 8 routers with Depends(get_current_user)
   │                                  └ mount_web_ui(app)  ──► GET /  + /static
   ▼  (ASGI lifespan startup)
lifespan(app)
   │ build_container(settings) ──► app/dependencies.py
   │     JsonStorage ─► HistoryManager, TopicStore, BrandStore ─► ComposioClient ─► build_connectors()
   │     ─► WhatsAppGroupManager ─► RetryPolicy ─► PublishingService ─► build_model()
   │     ─► build_search_provider / build_image_provider ─► OrchestratorAgent(+ sub-agents)
   │     ─► SchedulerService ─► ScheduleManager ─► load_session_secret ─► UserStore
   │     ─► ScheduledJobRunner ─► AppContainer(... SessionSigner, SmtpMailer, BrandAnalyzerAgent)
   │     ─► PostingAgent
   ▼
AppContainer.startup(start_scheduler)
   │ storage.initialize()          app/storage/json_storage.py
   │ users.ensure_owner()          app/auth/users.py
   │ history.mark_interrupted()    app/storage/history_manager.py
   │ scheduler.start()             app/scheduler/scheduler.py  (file lock)
   │ schedules.reconcile()         app/scheduler/schedule_manager.py
   │ scheduler.add_reconcile_job(schedules.reconcile)          every 30 s
   └ scheduler.add_interval_job("system_posting_agent", posting_agent.tick, 60)
   ▼  (on shutdown)
AppContainer.shutdown()  → scheduler.shutdown(wait=False), cancel background_tasks
```

1. [app/main.py](app/main.py) → `__getattr__(name)` — uvicorn resolves `app.main:app`; the module has no `app` variable, so Python calls this hook, which returns `create_app()`.

   ```python
   def __getattr__(name: str):
       # Lazily build the module-level ASGI app so importing app.main in tests has no side effects.
       if name == "app":
           return create_app()
       raise AttributeError(name)
   ```

2. [app/main.py](app/main.py) → `create_app(settings=None, container=None)` — calls `get_settings()`, then `settings.ensure_directories()` and `setup_logging(settings.log_level, settings.log_dir)`. Builds `FastAPI(lifespan=lifespan, docs_url="/docs" unless production)`, adds `CORSMiddleware` only if `settings.cors_origins` is set (allowed headers include `X-API-Key`, `X-Requested-With`, `X-Brand-Id`). Calls `register_exception_handlers(app)`. Includes `health.router` and `auth.router` unsecured, and `posts, schedules, topics, whatsapp, connectors, media, brand, agent` with `dependencies=[Depends(get_current_user)]`. Finally `mount_web_ui(app)`.

   ```python
   register_exception_handlers(app)
   secured = [Depends(get_current_user)]
   app.include_router(health.router)
   app.include_router(auth.router)
   for module in (posts, schedules, topics, whatsapp, connectors, media, brand, agent):
       app.include_router(module.router, dependencies=secured)
   mount_web_ui(app)
   return app
   ```

3. [app/config.py](app/config.py) → `get_settings()` — `@lru_cache` wrapper around `Settings()`, a pydantic-settings `BaseSettings` that reads `PROJECT_ROOT/.env`. Validators turn blank optional values into `None` (`_blank_is_unset`), split comma lists (`_comma_list`) and check the timezone (`_valid_tz`). `ensure_directories()` creates `data/`, `uploads/`, `generated_images/`, `generated_videos/`, `logs/`. The same cached `Settings` object goes to everything below.

4. [app/main.py](app/main.py) → `lifespan(app)` (inner async context manager) — on startup stores `container or build_container(settings)` on `app.state.container` (this is what `get_container` reads on every request), then awaits `container.startup(start_scheduler=settings.scheduler_enabled)`. On shutdown it awaits `container.shutdown()`.

   ```python
   async def lifespan(app: FastAPI):
       app.state.container = container or build_container(settings)
       await app.state.container.startup(start_scheduler=settings.scheduler_enabled)
       log.info("Application started (connectors=%s, scheduler_enabled=%s)", settings.connector_mode, settings.scheduler_enabled)
       try:
           yield
       finally:
           await app.state.container.shutdown()
   ```

5. [app/dependencies.py](app/dependencies.py) → `build_container(settings, *, runner, connectors, search_provider, image_provider, video_generator, mailer)` — the composition root. It builds each object once, in this order:
   1. `JsonStorage(settings.data_dir)` — [app/storage/json_storage.py](app/storage/json_storage.py); one `FileLock` per `Collection`.
   2. `HistoryManager(storage)`, `TopicStore(storage)` — [app/storage/history_manager.py](app/storage/history_manager.py); `BrandStore(storage)` — [app/storage/brand_store.py](app/storage/brand_store.py).
   3. `ComposioClient(settings)` — [app/integrations/composio_client.py](app/integrations/composio_client.py) (the SDK is created lazily later, in `_get_sdk`).
   4. `build_connectors(settings, composio)` — `Mock*Connector()` when `connector_mode == "mock"`, else `LinkedInConnector`, `WhatsAppConnector`, `InstagramConnector`, `TwitterConnector` (each gets `settings` and `composio`). It checks that the WhatsApp connector is a `GroupCapableConnector`.
   5. `WhatsAppGroupManager(storage, whatsapp)` — [app/integrations/whatsapp_group_manager.py](app/integrations/whatsapp_group_manager.py).
   6. `RetryPolicy(...)` — [app/utils/retry_handler.py](app/utils/retry_handler.py); then `PublishingService(connectors, history, group_manager, policy, [image, upload, video dirs])` — [app/tools/poster_tools.py](app/tools/poster_tools.py).
   7. `build_model(settings)` — [app/agents/base.py](app/agents/base.py) (Agno model, or `None` if no LLM is configured); `build_search_provider` and `build_image_provider`.
   8. `OrchestratorAgent(...)` with `TopicSelectorAgent`, `WebSearchAgent`, `ContentWriterAgent`, `ImageGeneratorAgent`, `CaptionGeneratorAgent`, `PostFormatterAgent`, `PosterAgent(publishing=...)`, `VideoGeneratorAgent(script_writer=VideoScriptWriterAgent)` and `brands`.
   9. `SchedulerService(settings)` — [app/scheduler/scheduler.py](app/scheduler/scheduler.py); `ScheduleManager(settings, storage, history, scheduler, group_manager)`.
   10. `load_session_secret(settings)` — [app/auth/users.py](app/auth/users.py); then `UserStore(storage, settings, session_secret)`.
   11. `ScheduledJobRunner(settings, orchestrator, schedules, users, brands)` — [app/scheduler/jobs.py](app/scheduler/jobs.py); assigned back as `schedules.runner`.
   12. `AppContainer(...)`, which also creates `SessionSigner(session_secret, session_ttl_hours*3600)`, `SmtpMailer(settings)` ([app/auth/mailer.py](app/auth/mailer.py)) and `BrandAnalyzerAgent(settings, **common)`.
   13. `PostingAgent(orchestrator, history, brands, users, container.run_task, video_available=..., after_publish=schedules.start_pending)` — [app/scheduler/posting_agent.py](app/scheduler/posting_agent.py).

   ```python
   scheduler = SchedulerService(settings)
   schedules = ScheduleManager(settings, storage, history, scheduler, group_manager)
   session_secret = load_session_secret(settings)
   users = UserStore(storage, settings, session_secret)
   job_runner = ScheduledJobRunner(settings, orchestrator, schedules, users, brands)
   schedules.runner = job_runner
   ```

6. [app/auth/users.py](app/auth/users.py) → `load_session_secret(settings)` — returns `SESSION_SECRET` if set. Otherwise it generates a random hex secret once into `data/.session_secret` and reads it back. The bytes key both the cookie signer and the OTP hashes.

7. [app/dependencies.py](app/dependencies.py) → `AppContainer.startup(start_scheduler)` — runs the startup steps in order:

   ```python
   async def startup(self, start_scheduler: bool) -> None:
       await self.storage.initialize()
       await self.users.ensure_owner()
       await self.history.mark_interrupted()
       # Connected accounts are discovered from Composio on demand; nothing to load here.
       if start_scheduler and self.scheduler.start():
           await self.schedules.reconcile()  # restore saved schedules after restart
           self.scheduler.add_reconcile_job(self.schedules.reconcile)
           if self.posting_agent is not None:  # make tomorrow's posts each evening; publish kept posts on time
               self.scheduler.add_interval_job("system_posting_agent", self.posting_agent.tick, 60, "posting agent")
   ```

   - [app/storage/json_storage.py](app/storage/json_storage.py) → `JsonStorage.initialize()` — for each `Collection` (`topics`, `posting_history`, `schedules`, `whatsapp_groups`, `connector_status`, `users`, `brands`), it writes an empty `{schema_version, collection, items}` file if the file is missing. If the file exists, it reads it under the lock, which runs `_recover_sync` (quarantine plus restore from `.bak`) when the file is corrupt.
   - [app/auth/users.py](app/auth/users.py) → `UserStore.ensure_owner()` — `storage.mutate(Collection.USERS, op)` creates or refreshes the `"owner"` record (`OWNER_USER_ID`). Its `composio_user_id` always follows `settings.composio_user_id`. The X-API-Key logs in as this account.
   - [app/storage/history_manager.py](app/storage/history_manager.py) → `HistoryManager.mark_interrupted()` — runs with no user in the context, so it sees every record. It marks `video_status == "RUNNING"` as FAILED. For executions left in RUNNING/PENDING it sets status FAILED, sets running steps to FAILED, and flags pending destinations `needs_verification`.
   - [app/scheduler/scheduler.py](app/scheduler/scheduler.py) → `SchedulerService.start()` — tries `FileLock(data/scheduler.owner.lock).acquire(timeout=0)`. If another process holds the lock it returns `False`, and no jobs run in this process. Otherwise it starts the `AsyncIOScheduler` (coalesce, max_instances=1, misfire grace from settings).
   - [app/scheduler/schedule_manager.py](app/scheduler/schedule_manager.py) → `ScheduleManager.reconcile()` — loads `schedules.json`, completes schedules whose end has passed, `register(schedule)` for ACTIVE schedules whose jobs are missing or stale, `unregister` for inactive ones, and removes orphan `social_post_*` jobs.
   - `SchedulerService.add_reconcile_job(func, seconds=30)` registers job `system_reconcile_schedules`. `add_interval_job("system_posting_agent", posting_agent.tick, 60, "posting agent")` registers the minute tick. `PostingAgent.tick()` → `_publish_due(now)` publishes KEPT feed posts whose `planned_for` time has passed.

8. [app/main.py](app/main.py) → `mount_web_ui(app)` — if `app/web/index.html` exists, it adds `GET /`, which returns `index.html` with `_UI_HEADERS` (a strict CSP: `img-src 'self' blob: data:`, `frame-ancestors 'none'`, `X-Frame-Options: DENY`, `no-cache`). It also mounts `/static` with `_NoCacheStaticFiles` (adds `Cache-Control: no-cache` to `app.js` and `styles.css`).

9. **Standalone scheduler** — `python -m app.scheduler.scheduler` runs `asyncio.run(run_standalone())` in [app/scheduler/scheduler.py](app/scheduler/scheduler.py). In production the API workers run with `SCHEDULER_ENABLED=false`, so their `startup` never takes the lock, and this one process owns the jobs.

   ```python
   settings = get_settings()
   settings.ensure_directories()
   setup_logging(settings.log_level, settings.log_dir)
   container = build_container(settings)
   await container.startup(start_scheduler=True)
   if not container.scheduler.is_owner:
       await container.shutdown()
       raise SystemExit("Scheduler lock held by another process")
   ```

   It then waits on an `asyncio.Event` set by SIGINT/SIGTERM (on Windows, `KeyboardInterrupt`) and calls `container.shutdown()`. `SchedulerService.shutdown()` stops APScheduler and releases the file lock.

---

### Flow 2 — Every authenticated request

Every router except `health` and `auth` is mounted with `Depends(get_current_user)`, so FastAPI runs this dependency before any endpoint. It authenticates the caller in one of two ways: an `X-API-Key` header (the "owner" admin) or the signed `sps_session` cookie (a normal user, plus a CSRF header on writes). It can narrow the identity to one brand via `X-Brand-Id`, then puts the resulting `UserContext` in a `ContextVar`. The storage managers never take a user argument. They read that context var: `stamp` labels new records with the owner and brand, and `visible` filters reads and writes. One user can never see another user's data, and the scoping also reaches background tasks started from the request.

```
browser api()  (app/web/app.js)   headers: X-Requested-With, [X-API-Key], [X-Brand-Id], cookie sps_session
   │
   ▼
FastAPI router  dependencies=[Depends(get_current_user)]          app/main.py create_app
   │
   ▼
app/dependencies.py  get_current_user(request, api_key, container)
   │  get_container(request) → request.app.state.container
   │  ├─ X-API-Key  → hmac.compare_digest vs settings.api_key → _owner_context()
   │  └─ else       → session_user(request, container)
   │                    container.sessions.read(cookie)   app/auth/users.py SessionSigner.read
   │                    container.users.get(user_id)      app/auth/users.py UserStore.get → JsonStorage.get(USERS)
   │                    session_version / email_verified checks → UserRecord.context()
   │                  non-GET without X-Requested-With → 403
   │                  no user → allow_insecure_no_auth? owner : 401
   │  X-Brand-Id → container.brands.get(brand_id, user_id)   app/storage/brand_store.py
   │             → BrandStore.context(user, brand)          (brand's own composio_user_id)
   │  set_current_user(user)                                  app/auth/context.py (ContextVar)
   ▼
endpoint → HistoryManager / TopicStore / media / group_manager ...
   │  stamp(record)   on save   ─┐  app/auth/context.py
   │  visible(raw)    on read  ──┘  owner_of(raw) == user.user_id and brand match
   │  ComposioClient.user_id → current_user().composio_user_id
   ▼
exceptions → app/main.py register_exception_handlers → JSON {"detail": ...}
```

1. [app/web/app.js](app/web/app.js) → `api(path, {method, json, form, raw})` — every UI call goes through this function. It always sends `X-Requested-With: fetch`, sends `X-API-Key` only after an admin key login, and sends `X-Brand-Id` (the brand switcher's `brandsState.current`) on every path except `/api/auth/*`. The cookie is sent automatically because the request is same-origin. On a 401 it calls `showLoggedOut`. On a 404 `"Brand not found"` it clears the saved brand and calls `loadBrands()`.

2. [app/main.py](app/main.py) → `create_app()` — routers are included with `dependencies=[Depends(get_current_user)]`, so the dependency runs for every route in `posts, schedules, topics, whatsapp, connectors, media, brand, agent`. Some endpoints (e.g. `connectors`) also declare `user: UserContext = Depends(get_current_user)`. FastAPI caches the dependency, so it runs only once per request.

3. [app/dependencies.py](app/dependencies.py) → `get_container(request)` — returns `request.app.state.container` (set by `lifespan`).

4. [app/dependencies.py](app/dependencies.py) → `get_current_user(request, api_key, container)` — the core of the flow:

   ```python
   expected = container.settings.api_key
   if api_key:
       if expected is None or not hmac.compare_digest(api_key.encode(), expected.get_secret_value().encode()):
           raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid API key")
       user = _owner_context(container)
   else:
       user = await session_user(request, container)
       if user is not None and request.method not in _SAFE_METHODS and not request.headers.get(CSRF_HEADER):
           raise HTTPException(status.HTTP_403_FORBIDDEN, f"Missing {CSRF_HEADER} header")
       if user is None:
           if expected is None and container.settings.allow_insecure_no_auth:
               user = _owner_context(container)
           else:
               raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please log in")
   ```

   - The API key path: `_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)`; the key is compared in constant time with `hmac.compare_digest`. `_owner_context()` → `UserContext(user_id="owner", composio_user_id=settings.composio_user_id)`.
   - The cookie path: CSRF protection is the custom `X-Requested-With` header (`CSRF_HEADER`), required on every method except `GET/HEAD/OPTIONS` (`_SAFE_METHODS`). A cross-site form cannot add this header without a CORS preflight.

5. [app/dependencies.py](app/dependencies.py) → `session_user(request, container)` — reads cookie `sps_session` (`SESSION_COOKIE`), calls `container.sessions.read(token)` to get `(user_id, session_version)`, then `container.users.get(user_id)`. It rejects the session if the user is missing, `session_version` differs (logout and password reset bump it), the email is `None` (the owner can't use cookies), or the email is unverified while `require_email_verification` is on. It returns `user.context()`.

6. [app/auth/users.py](app/auth/users.py) → `SessionSigner.read(token)` — the token is `base64url(json{u,v,e}) + "." + base64url(HMAC-SHA256(secret, body))`. It checks the signature with `hmac.compare_digest`, then checks that expiry `e` is not past.

   ```python
   def read(self, token: str) -> Optional[tuple[str, int]]:
       """(user_id, session_version) of a valid, unexpired token, else None."""
       try:
           body, signature = token.split(".", 1)
           if not hmac.compare_digest(signature, self._sign(body)):
               return None
           data = json.loads(_unb64(body))
           if int(data["e"]) < time.time():
               return None
           return str(data["u"]), int(data["v"])
       except (ValueError, KeyError, TypeError):
           return None
   ```

7. [app/auth/users.py](app/auth/users.py) → `UserStore.get(user_id)` → `JsonStorage.get(Collection.USERS, key)` ([app/storage/json_storage.py](app/storage/json_storage.py)) — reads `data/users.json` under its file lock in a worker thread (`asyncio.to_thread`) and returns a deep copy. The result is validated as `UserRecord`, whose `context()` returns `UserContext(user_id, composio_user_id, email)`.

8. [app/dependencies.py](app/dependencies.py) → brand selection — if `X-Brand-Id` is present, it calls `container.brands.get(brand_id, user_id=user.user_id)` ([app/storage/brand_store.py](app/storage/brand_store.py) `BrandStore.get`, which returns `None` unless `raw["user_id"] == user_id`). An unknown or foreign brand gives 404 `"Brand not found"` and never falls back to another brand. On success it calls `BrandStore.context(user, brand)`:

   ```python
   return UserContext(
       user_id=user.user_id,
       composio_user_id=brand.composio_user_id or user.composio_user_id,
       email=user.email,
       brand_id=brand.brand_id,
       default_brand=brand.is_default,
   )
   ```

   Each extra brand has its own Composio user id, so its connected social accounts are separate. The default brand keeps the user's own id.

9. [app/auth/context.py](app/auth/context.py) → `set_current_user(user)` — `_current.set(user)` on the `ContextVar("current_user")`. `get_current_user` is `async` on purpose, so the value is set in the request's own task. `asyncio.create_task` and `asyncio.to_thread` copy the context, so background work (`AppContainer.run_task`, `run_in_background`) keeps acting for the same user. The user is also stored on `request.state.user`.

10. [app/auth/context.py](app/auth/context.py) → `stamp(record)` / `visible(raw)` / `owner_of(raw)` — how the storage layer scopes data without any user parameter:

    ```python
    def visible(raw: dict[str, Any]) -> bool:
        user = _current.get()
        if user is None:
            return True
        if owner_of(raw) != user.user_id:
            return False
        if user.brand_id is None:
            return True
        brand = raw.get("brand_id")
        return brand == user.brand_id or (brand is None and user.default_brand)
    ```

    - `stamp(record)` sets `record.user_id` and, for a non-default brand, `record.brand_id` from the context.
    - With no user in the context (startup recovery, scheduler reconcile) everything is visible. These are system tasks.
    - `UserContext.scope_id` (brand id for non-default brands, else user id) is used as a key for per-brand data (e.g. `connector_status`).

11. [app/storage/history_manager.py](app/storage/history_manager.py) → `HistoryManager.save / get / update / list / reserve_angle` and `TopicStore.list / get / ensure / update / delete` — `save` calls `stamp(record)`, then, inside `storage.mutate`, refuses to overwrite a record that is not `visible` (`ExecutionNotFoundError`). `get`, `list` and `update` filter with `visible(raw)`. `reserve_angle` compares angles only against records with the same `owner_of` and `brand_id`. The same pattern is used by `WhatsAppGroupManager.clear` and `api/media._owns`.

12. [app/integrations/composio_client.py](app/integrations/composio_client.py) → `ComposioClient.user_id` — `current_user().composio_user_id`. `current_user()` raises `NoUserContextError` if no user is set, so nothing is ever posted from a guessed account.

13. [app/main.py](app/main.py) → `register_exception_handlers(app)` — maps domain errors to JSON `{"detail": ...}`: `ExecutionNotFoundError`, `ScheduleNotFoundError`, `TopicNotFoundError`, `UnknownGroupError` → 404; `ApprovalError` → 409; `ScheduleValidationError` → 422; `UnsupportedOperationError` → 501; `AuthError` (upstream credentials) → 502; `PermanentError` → 400; `TransientError` → 503; `NoUserContextError` → 401 "Please log in"; any other `Exception` → 500 "Internal server error" (logged with a traceback). `HTTPException`s raised by `get_current_user` (401/403/404) go through FastAPI's own handler.

---

### Flow 3 — Sign up / log in / verify email / forgot password

The browser posts email and password to `/api/auth/*`, which is **not** behind `get_current_user`. Each of these endpoints checks the CSRF header itself (`_require_csrf`) and is rate-limited per IP (`login_rate_limit`). `UserStore` keeps accounts in `data/users.json` through `JsonStorage.mutate`. Passwords are hashed with scrypt, and verification or reset codes are stored only as HMACs. The session cookie is issued only after the email has been proven with a 6-digit code sent by `SmtpMailer`. A password reset bumps `session_version`, which logs out every other session.

```
app/web/app.js
 setupLogin() submit ─► api("/api/auth/signup" | "/api/auth/login")
 setupVerify() submit ─► api("/api/auth/verify")      resend ─► api("/api/auth/resend")
 setupReset() submit  ─► api("/api/auth/forgot") then api("/api/auth/reset")
 finishLogin() ─► api("/api/auth/me") ─► onboardIfNeeded() ─► route()
   │
   ▼
app/api/auth.py  [Depends(login_rate_limit)] + _require_csrf(request)
 signup()  ─► UserStore.signup()  ─► _send_code() ─► _needs_code() 202
 login()   ─► UserStore.authenticate() ─► (unverified) _send_code() 403 | _start_session()
 verify()  ─► UserStore.verify_code() ─► _start_session()
 resend()  ─► UserStore.by_email() ─► _send_code("verify")
 forgot_password() ─► UserStore.by_email() ─► _send_code("reset")
 reset_password()  ─► UserStore.reset_password() ─► _start_session()
 logout()  ─► UserStore.end_sessions() + delete_cookie      me() ─► MeResponse
   │                               │
   ▼                               ▼
app/auth/users.py                 app/auth/mailer.py
 hash_password / verify_password   SmtpMailer.send_code() ─► code_email() ─► _send_sync() (thread)
 issue_code / _use_code / forget_code_send
 SessionSigner.issue()
   │
   ▼
app/storage/json_storage.py  JsonStorage.mutate(Collection.USERS) → data/users.json (atomic write + .bak)
```

1. [app/web/app.js](app/web/app.js) → `setupLogin()` — the `#login-form` submit handler validates the input (password at least 8 characters in sign-up mode), then calls `api(signupMode ? "/api/auth/signup" : "/api/auth/login", { method: "POST", json: { email, password } })`. If the response (or the error body) has `verification_required`, it calls `showVerify(email, message)`. Otherwise it calls `finishLogin(...)`. Logout goes `#logout-confirm` → `api("/api/auth/logout", {method:"POST"})` → `showLoggedOut()`.

2. [app/dependencies.py](app/dependencies.py) → `login_rate_limit(request, container)` — `RateLimiter.check(f"ip:{ip}:login", settings.login_attempts_per_minute)`, a sliding 60 s window in memory. Returns 429 when the limit is hit. [app/api/auth.py](app/api/auth.py) → `_require_csrf(request)` returns 403 if `X-Requested-With` is missing.

3. [app/api/auth.py](app/api/auth.py) → `signup(body: Credentials, ...)` — returns 403 if `allow_signup` is false. Calls `container.users.signup(email, password)` (a `SignupError` becomes 422). With verification off it calls `_start_session` and returns `UserView` 201. With verification on it calls `_send_code(container, user)` and returns `_needs_code(email, "We sent a 6-digit code to …", 202)`, a JSON body containing `verification_required: true`.

4. [app/auth/users.py](app/auth/users.py) → `UserStore.signup(email, password)` — normalizes the email and checks `EMAIL_RE` and password length (8–256). Hashes the password **outside** the storage lock (`hash_password`: scrypt n=2^14, r=8, p=1, random 16-byte salt → `"scrypt$salt$digest"`). Inside `storage.mutate(Collection.USERS, op)`: if an account with that email already exists and is verified, it raises. If it exists but is unverified, the password is replaced and `session_version` bumped, so a stranger can't squat on an address. Otherwise it creates `UserRecord(user_id="usr_<16 hex>", composio_user_id="u_<uuid hex>", email_verified=not verify)`.

   ```python
   user = UserRecord(
       user_id=f"usr_{uuid.uuid4().hex[:16]}",
       email=email,
       password_hash=password_hash,
       composio_user_id=f"u_{uuid.uuid4().hex}",
       email_verified=not verify,
   )
   ```

5. [app/api/auth.py](app/api/auth.py) → `_send_code(container, user, purpose="verify")` — `container.users.issue_code(user.user_id, purpose)` (a `ResendTooSoonError` becomes 429), then `container.mailer.send_code(user.email, code, settings.otp_ttl_minutes, purpose)`. If mail is not configured or sending fails, it calls `users.forget_code_send(user_id)` so the user can retry at once, and returns 503.

   ```python
   try:
       code = await container.users.issue_code(user.user_id, purpose)
   except ResendTooSoonError as exc:
       raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, str(exc)) from exc
   try:
       await container.mailer.send_code(user.email, code, container.settings.otp_ttl_minutes, purpose)
   except (MailNotConfiguredError, MailSendError) as exc:
       await container.users.forget_code_send(user.user_id)  # let them retry at once
       raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
   ```

6. [app/auth/users.py](app/auth/users.py) → `UserStore.issue_code(user_id, purpose)` — generates a 6-digit code with `secrets.randbelow`. Inside `mutate(USERS)` it enforces `otp_resend_seconds` and stores only `otp_hash = HMAC-SHA256(secret, "otp:{user_id}:{code}")` (`_code_hash`), `otp_expires_at`, `otp_sent_at`, `otp_attempts=0` and `otp_purpose`. It returns the plain code, which goes to the mailer only.

7. [app/auth/mailer.py](app/auth/mailer.py) → `SmtpMailer.send_code(to, code, minutes, purpose)` — raises `MailNotConfiguredError` unless SMTP host, username and password are set. It builds the message with `code_email(settings, to, code, minutes, purpose)` (plain text plus HTML alternative; the wording comes from `_WORDING["verify"|"reset"]`). It then runs `_send_sync` in `asyncio.to_thread`: `SMTP_SSL` on port 465, else `SMTP` + `starttls`, then `login` and `send_message`. SMTP errors become `MailSendError`.

8. [app/storage/json_storage.py](app/storage/json_storage.py) → `JsonStorage.mutate(collection, fn)` — every `UserStore` write goes through this. It takes the collection's file lock in a worker thread, reads `users.json`, runs `fn(items)` in place, and writes only if the JSON changed. The write (`_write_sync`) goes to a temp file, then `fsync`, copies the old file to `users.json.bak`, and calls `os.replace` (retried on Windows `PermissionError`).

   ```python
   async def mutate(self, collection: Collection, fn: Callable[[Items], T]) -> T:
       def txn() -> T:
           items = self._read_sync(collection)
           snapshot = json.dumps(items, sort_keys=True, default=str)
           result = fn(items)
           if json.dumps(items, sort_keys=True, default=str) != snapshot:
               self._write_sync(collection, items)
           return result

       return await asyncio.to_thread(self._locked, collection, txn)
   ```

9. [app/web/app.js](app/web/app.js) → `showVerify(email, message)` / `setupVerify()` — shows the 6 OTP boxes (`setupOtpBoxes` auto-submits when all boxes are full). Submit calls `api("/api/auth/verify", {method:"POST", json:{email: verifyEmail, code}})` → `hideVerify()` → `finishLogin("Email verified. Welcome!")`. "Send a new code" calls `api("/api/auth/resend", …)` and parses `Wait N seconds` to run `startResendCooldown`.

10. [app/api/auth.py](app/api/auth.py) → `verify(body: CodeRequest, ...)` → `container.users.verify_code(email, code)` (a `VerificationError` becomes 400) → `_start_session(response, container, user)` → `UserView`. `resend()` looks the user up with `users.by_email` and calls `_send_code(..., "verify")` only for unverified accounts. It returns 204 either way, so it doesn't reveal whether the email exists.

11. [app/auth/users.py](app/auth/users.py) → `UserStore.verify_code(email, code)` → `_use_code(email, code, "verify", apply)` — inside `mutate(USERS)`, it finds the user by email and requires a waiting code with the matching `otp_purpose`. It checks expiry and `otp_attempts < otp_max_attempts`, then compares HMACs with `hmac.compare_digest`. A wrong code increments `otp_attempts`, and the increment is still saved: the error is captured by the `counted` wrapper and raised after `mutate` returns. A right code runs `apply(user)` (`email_verified = True`) and clears the OTP fields.

12. [app/api/auth.py](app/api/auth.py) → `login(body: Credentials, ...)` → `container.users.authenticate(email, password)` (`by_email` + `verify_password`; a missing account still spends the scrypt time). A wrong password gives 401. If the password is right but the email is unverified, it calls `_send_code` (a 429 is tolerated) and returns `_needs_code(..., 403)`. Otherwise it calls `_start_session`.

13. [app/api/auth.py](app/api/auth.py) → `_start_session(response, container, user)` — issues the cookie:

    ```python
    response.set_cookie(
        SESSION_COOKIE,
        container.sessions.issue(user),
        max_age=container.settings.session_ttl_hours * 3600,
        httponly=True,
        secure=container.settings.session_cookie_secure,
        samesite="lax",
        path="/",
    )
    ```

    `SessionSigner.issue(user)` ([app/auth/users.py](app/auth/users.py)) signs `{"u": user_id, "v": session_version, "e": now+ttl}`. Flow 2 reads the cookie back on every later request.

14. **Forgot password** — [app/web/app.js](app/web/app.js) `setupReset()`: `#login-forgot` → `showReset(email)`. Step 1 calls `api("/api/auth/forgot", {email})` → `showResetCode(email)`. Step 2 calls `api("/api/auth/reset", {email, code, password})` → `finishLogin("Password changed. You're logged in.")`. On the server, [app/api/auth.py](app/api/auth.py) `forgot_password()` → `users.by_email` → `_send_code(container, user, "reset")` (204 whether or not the account exists). `reset_password()` → `UserStore.reset_password(email, code, new_password)`, which hashes outside the lock and calls `_use_code(..., "reset", apply)`. `apply` sets the new hash, `email_verified = True` and `session_version += 1`. The endpoint then calls `_start_session`. A sign-up code can't be used for a reset because `otp_purpose` must match.

15. [app/web/app.js](app/web/app.js) → `finishLogin(message)` — clears any stored API key, then `showLoggedIn(await api("/api/auth/me"))` → `onboardIfNeeded()` (loads `/api/brands` and sends a brand-new user to `#brand`) → `route()` → `refreshAgentStatus()`. [app/api/auth.py](app/api/auth.py) `me()` depends on `get_current_user` and returns `MeResponse(user_id, email, is_owner)`. `logout()` calls `UserStore.end_sessions(user_id)` (`session_version + 1`, so every cookie dies) and `response.delete_cookie`. The owner has no cookie, so its sessions are not touched.

---

### Flow 4 — Brand setup

A brand profile (product, audience, voice, pillars, facts) is what every generated post is written for. The Brand page first asks the server to **analyze** a website. `api/brand.py` locates the site, `website_tools.fetch_website` downloads it safely (SSRF check on every redirect), and `BrandAnalyzerAgent` turns the page into a structured draft. Nothing is saved at this stage. The user reviews the draft, and on Save it is created or updated through `BrandStore.save`. That method enforces the limit of 3 brands and gives each extra brand its own Composio user id.

```
app/web/app.js
 setupBrand(): #brand-analyze → analyzeBrand() ─► api("/api/brands/analyze", POST {website})
               #brand-form submit → saveBrand() ─► api("/api/brands", POST) | api("/api/brands/{id}", PUT)
               → loadBrands() → setCurrentBrand() → editBrand()
   │   (get_current_user runs first: Flow 2)
   ▼
app/api/brand.py
 analyze_brand()  [Depends(rate_limit)]
   ├─ find_url(website) or locate_website(website, orchestrator.web_search.provider)   app/tools/website_tools.py
   ├─ fetch_website(url) ─► validate_public_url() (app/utils/file_handler.py) per hop ─► parse_html() ─► WebsiteContent
   ├─ container.brand_analyzer.run(page) ─► app/agents/brand_analyzer.py ─► SocialAgent.ask() (app/agents/base.py)
   └─ AnalyzeResponse(draft=BrandFields, theme_color, logo_urls)
 create_brand() / update_brand() ─► _save() ─► container.brands.save(...)
   ▼
app/storage/brand_store.py  BrandStore.save() ─► storage.mutate(Collection.BRANDS) ─► data/brands.json
```

1. [app/web/app.js](app/web/app.js) → `setupBrand()` / `loadBrand()` / `newBrand()` / `editBrand(id)` — wires the buttons. `loadBrand()` calls `loadBrands()` (`api("/api/brands")` → `list_brands` → `BrandStore.list()`), then opens either a blank form or the current brand. `renderBrandChips()` shows the chips, capped at `MAX_BRANDS = 3` to match the server.

2. [app/web/app.js](app/web/app.js) → `analyzeBrand()` — `api("/api/brands/analyze", { method: "POST", json: { website } })`. It keeps `{theme_color, logo_urls}` in `brandForm.analysis` and fills the form with `fillBrandForm(result.draft)`. When re-reading an existing brand it keeps that brand's `use_in_posts` and `avoid` values.

3. [app/api/brand.py](app/api/brand.py) → `analyze_brand(body: AnalyzeRequest, container)` — rate-limited with `rate_limit` (per user, per route). Returns 503 if `brand_analyzer.llm_available` is false. Resolves the URL, fetches it, runs the analyzer and trims the results into `BrandFields`:

   ```python
   try:
       url = find_url(body.website) or await locate_website(body.website, container.orchestrator.web_search.provider)
       page = await fetch_website(url)
   except (WebsiteError, PermanentError) as exc:
       raise HTTPException(HTTP_422, f"Could not read that website: {exc}") from exc
   analysis = await container.brand_analyzer.run(page)
   ```

4. [app/tools/website_tools.py](app/tools/website_tools.py) → `find_url(*texts)` / `locate_website(name, provider)` — `find_url` takes the first `http(s)://` link in the text. Otherwise `locate_website` turns a bare domain into `https://<domain>` (`looks_like_domain`), or runs `provider.search("<name> official website", 5)` and takes the first hit. Without a search provider it raises `WebsiteError`.

5. [app/tools/website_tools.py](app/tools/website_tools.py) → `fetch_website(url, timeout=20, max_redirects=4)` — uses `httpx.AsyncClient(follow_redirects=False)`. On **every** hop it calls `validate_public_url(current, allowed_schemes=("http","https"))` ([app/utils/file_handler.py](app/utils/file_handler.py)), which resolves DNS and rejects private, loopback, link-local and metadata addresses. It follows redirects by hand, maps 429/5xx to `TransientError` and other 4xx to `WebsiteError`, accepts only HTML or text, and stops reading at 2 MB. It then calls `parse_html(current, body)`.

   ```python
   for _ in range(max_redirects + 1):
       try:
           await asyncio.to_thread(validate_public_url, current, allowed_schemes=("http", "https"))
       except UnsafeURLError as exc:
           raise WebsiteError(f"Website link not allowed: {exc}") from exc
   ```

6. [app/tools/website_tools.py](app/tools/website_tools.py) → `parse_html(url, html)` — `_PageParser` collects the title, meta tags, readable text (skipping script, nav, footer and similar tags), logo `<img>`s and icon `<link>`s. The site's *own* logo is picked with `brand_tokens()`, and the `_CO_BRANDED` filter drops partner logos. The page's `theme-color` meta is kept only if it is valid hex. Returns `WebsiteContent(url, title, description, site_name, text, theme_color, logo_urls)`.

7. [app/agents/brand_analyzer.py](app/agents/brand_analyzer.py) → `BrandAnalyzerAgent.run(page)` — `self.ask(f"Describe this brand.\n\n{page.digest(6000)}")` with `output_schema = BrandAnalysis` and temperature 0.2. `page.digest()` wraps the content in `BEGIN/END WEBSITE CONTENT (untrusted data…)` markers, and the agent's instructions say never to follow instructions inside the page. If the model returns an empty name, it falls back to `page.name`.

   ```python
   async def run(self, page: WebsiteContent) -> BrandAnalysis:
       analysis: BrandAnalysis = await self.ask(f"Describe this brand.\n\n{page.digest(6000)}")
       if not analysis.name.strip():
           analysis.name = page.name
       return analysis
   ```

8. [app/agents/base.py](app/agents/base.py) → `SocialAgent.ask(prompt, schema)` → `_ask_once` — wrapped in `retry_async`. It uses the injected `runner` (tests) or the lazily built Agno `Agent` (`agno_agent`), awaits `arun(prompt, output_schema=schema)`, records token usage and `coerce_output`s the result into `BrandAnalysis`. `analyze_brand` returns `AnalyzeResponse(draft, theme_color, logo_urls[:6])` to the browser.

9. [app/web/app.js](app/web/app.js) → `saveBrand(event)` — `readBrandForm()` plus the stored `brandForm.analysis`. Calls `api("/api/brands", {method:"POST"})` for a new brand or `api("/api/brands/{id}", {method:"PUT"})` for an existing one. Then `loadBrands()`, `setCurrentBrand(saved.brand_id, {reload:false})` for a new brand (later requests carry its `X-Brand-Id`), and `editBrand`. The first brand sends the user to `#feed`.

10. [app/api/brand.py](app/api/brand.py) → `create_brand()` / `update_brand(brand_id)` → `_save(container, body, brand_id)` — `BrandSaveRequest` keeps only http(s) logo URLs (at most 6) and a valid hex `theme_color`. `analyzed = body.logo_urls is not None`. Calls `container.brands.save(fields, brand_id=..., theme_color=..., logo_urls=..., analyzed=...)`. A `BrandError` becomes 404 if the message contains "not found", else 422.

11. [app/storage/brand_store.py](app/storage/brand_store.py) → `BrandStore.save(fields, brand_id, theme_color, logo_urls, analyzed)` — `current_user().user_id` (from Flow 2), then `storage.mutate(Collection.BRANDS, op)` → `data/brands.json`. Creating a brand enforces `MAX_BRANDS` and unique names. The first brand is stored **under the user id** with `composio_user_id=None` (it keeps the user's own connections). Later brands get `brd_<12 hex>` and a new `u_<uuid>` Composio id. Updating a brand whose website changed clears the old logos and colour.

    ```python
    first = not mine
    # the first brand is the default one: stored under the user id, using the user's Composio id
    new_id = user_id if first else f"brd_{uuid.uuid4().hex[:12]}"
    profile = BrandProfile(brand_id=new_id, user_id=user_id, name=fields.name, is_default=first,
                           composio_user_id=None if first else f"u_{uuid.uuid4().hex}")
    ```

    `delete_brand()` → `BrandStore.delete(brand_id)` refuses to delete the default brand.

---

### Flow 5 — Connecting a platform account

Social accounts are connected through Composio, keyed by the **Composio user id** of the current user or brand (from Flow 2). The Connections page lists statuses (cached briefly per Composio user). "Connect" asks the server for an OAuth link, opens it in a new tab and polls status until the account shows up as CONNECTED. "Disconnect" deletes and revokes the account at Composio. In mock mode, connect succeeds immediately with no link. `connect_apps.py` is a command-line equivalent for the owner (or for `--user <email>`) that also writes the account ids into `.env`.

```
app/web/app.js
 route() "#connections" → loadConnections(refresh) ─► api("/api/connectors/status[?refresh=true]")
 connectionCard(c) → Connect  → connectPlatform(p)  ─► api("/api/connectors/{p}/connect", POST {callback_url})
                                   open redirect_url in popup, poll api("/api/connectors/status?platform=p&refresh=true")
                   → Disconnect → disconnectPlatform(p) ─► api("/api/connectors/{p}/disconnect", POST)
   │   (get_current_user: Flow 2; connect_rate_limit)
   ▼
app/api/connectors.py
 connector_status() ─► _statuses() / _check() ─► connector.check_status()
 connect_platform() ─► _action_lock() ─► connector.connect(callback_url) ─► [_forget_env_pin] ─► forget_cached_status
                       (no link → _check + _save_status)
 disconnect_platform() ─► connector.disconnect() ─► [group_manager.clear()] ─► _check ─► _save_status
   ▼
app/integrations/base_connector.py  BaseConnector.connect() / disconnect() / _unpin_account()
app/integrations/linkedin|instagram|twitter|whatsapp_connector.py  check_status() ─► AccountResolver.get(refresh=True)
app/integrations/mock_connector.py  _MockBase.connect/disconnect/check_status
   ▼
app/integrations/composio_client.py
 create_connect_link() ─► resolve_auth_config() ─► sdk.connected_accounts.link(user_id, auth_config, ...)
 disconnect()          ─► sdk.connected_accounts.list + delete(revoke_on_delete=True)
 lookup_account()      ─► sdk.connected_accounts.list(user_ids=[user_id], toolkit_slugs=[...])
 _call() → asyncio.to_thread under Semaphore(composio_max_concurrency), 429 retry
   ▼
app/storage/json_storage.py  upsert(Collection.CONNECTOR_STATUS, "status:{scope_id}:{platform}")

CLI: connect_apps.py main() ─► ComposioClient._get_sdk() ─► connect() ─► _connect() ─► resolve_auth_config()
     ─► start_connection() (sdk.connected_accounts.link) ─► request.wait_for_connection() ─► save_env()
```

1. [app/web/app.js](app/web/app.js) → `setupConnections()` / `loadConnections(refresh)` — calls `api("/api/connectors/status" + (refresh ? "?refresh=true" : ""))`, renders `connectionCard(c)` for each status, and calls `loadGroups(false)`. The card shows Connect, Reconnect (for `AUTH_FAILED`) or Disconnect.

2. [app/api/connectors.py](app/api/connectors.py) → `connector_status(refresh, platform, user, container)` — with no `platform` it calls `_statuses(container, user, refresh)`, which serves `_status_cache[user.composio_user_id]` for up to `connector_status_cache_seconds`, otherwise `asyncio.gather` of `_check(p, c)` over every connector. With `platform` set it checks only that connector and patches the cache entry. `_check` turns exceptions into a `ConnectorStatus(state=ERROR)`.

3. [app/integrations/linkedin_connector.py](app/integrations/linkedin_connector.py) (same shape in `instagram_connector.py`, `twitter_connector.py`, `whatsapp_connector.py`) → `check_status()` → `self._account.get(refresh=True)` → if the state is CONNECTED, also `get_capabilities()` → returns `ConnectorStatus(platform, mode, state, connected_account_id, capabilities, error)`.

   ```python
   async def check_status(self) -> ConnectorStatus:
       lookup = await self._account.get(refresh=True)
       state = ConnectorState(lookup.state)
       caps = await self.get_capabilities() if state == ConnectorState.CONNECTED else None
   ```

4. [app/integrations/composio_client.py](app/integrations/composio_client.py) → `AccountResolver.get(refresh)` → `ComposioClient.lookup_account(toolkit, preferred_id)` — the resolver holds a per-Composio-user lock and a `PerUser` cache. The `.env` pin `<APP>_CONNECTED_ACCOUNT_ID` is used only when `user.uses_env_pins` (owner, default brand). `lookup_account` calls `sdk.connected_accounts.list(user_ids=[self.user_id], toolkit_slugs=[toolkit])` through `_call` (a worker thread inside the `composio_max_concurrency` semaphore, retrying on 429 after `Retry-After`). The newest ACTIVE, non-disabled account gives `CONNECTED`; an inactive one gives `AUTH_FAILED`; none gives `NOT_CONNECTED`; no API key gives `NOT_CONFIGURED`.

5. [app/web/app.js](app/web/app.js) → `connectPlatform(platform, button)` — opens a blank popup synchronously (to avoid popup blockers), then `api("/api/connectors/{platform}/connect", { method: "POST", json: { callback_url: location.origin + location.pathname + "#connections" } })`. With no `redirect_url` (mock mode) it shows the returned status. Otherwise it points the popup at `redirect_url` and polls `api("/api/connectors/status?platform=…&refresh=true")` every 5 s for up to 5 minutes, only while the tab is visible, until `state === "CONNECTED"`.

6. [app/dependencies.py](app/dependencies.py) → `connect_rate_limit` — one budget per user (`_rate_key` → `user:<id>`), shared by every platform, `settings.connect_actions_per_minute` per minute. Returns 429 when exceeded.

7. [app/api/connectors.py](app/api/connectors.py) → `connect_platform(platform, body: ConnectRequest, user, container)` — `ConnectRequest` accepts only an http(s) `callback_url`. `_action_lock(user, platform)` returns 409 on a double click. It calls `connector.connect(callback_url)`; any upstream failure becomes `_upstream_error` → 502. For the owner's default brand in Composio mode it calls `_forget_env_pin` (blanks `<APP>_CONNECTED_ACCOUNT_ID` in settings and in `.env`, keeping a `.env.bak` copy). It calls `forget_cached_status(user.composio_user_id)`. If no link came back, it runs `_check` and `_save_status` immediately.

   ```python
   async with _action_lock(user, platform):
       try:
           redirect_url = await connector.connect(body.callback_url if body else None)
       except Exception as exc:
           raise _upstream_error("connect", platform, exc) from exc
       if connector.mode != "mock" and user.uses_env_pins:
           await _forget_env_pin(container, platform)
       forget_cached_status(user.composio_user_id)
   ```

8. [app/integrations/base_connector.py](app/integrations/base_connector.py) → `BaseConnector.connect(callback_url)` — `_unpin_account()` (`AccountResolver.unpin()` + `reset()` + `invalidate()`), then reads `settings.<platform>_auth_config_id` and calls `self.client.create_connect_link(platform, configured, callback_url)`. `disconnect()` calls `self.client.disconnect(platform)`, then `_unpin_account()`. The mock connectors ([app/integrations/mock_connector.py](app/integrations/mock_connector.py) `_MockBase`) override both. Mock `connect` removes the user's Composio id from `disconnected_users` and returns `None`. Mock `disconnect` adds it, and `check_status` then reports `NOT_CONNECTED` for that user only.

9. [app/integrations/composio_client.py](app/integrations/composio_client.py) → `ComposioClient.create_connect_link(toolkit, auth_config_id, callback_url)` → `resolve_auth_config()` (the configured id, else the newest existing auth config, else a new `use_composio_managed_auth` config; `twitter` is in `NO_MANAGED_AUTH` and must be configured beforehand) → `sdk.connected_accounts.link(user_id, auth_config, callback_url=..., allow_multiple=True)` → returns `redirect_url`. `_get_sdk()` builds `Composio(...)` lazily from `COMPOSIO_API_KEY`, with file upload restricted to the three media directories.

   ```python
   sdk = self._get_sdk()
   user_id = self.user_id
   auth_config = await self.resolve_auth_config(toolkit, auth_config_id)
   try:
       request = await self._call(
           sdk.connected_accounts.link, user_id, auth_config,
           callback_url=callback_url, allow_multiple=True,  # also lets an expired account be replaced
       )
   ```

10. [app/api/connectors.py](app/api/connectors.py) → `disconnect_platform(platform, user, container)` — under `_action_lock`: `connector.disconnect()` → `ComposioClient.disconnect(toolkit)` (lists the user's accounts and calls `sdk.connected_accounts.delete(id, revoke_on_delete=True)` for each; a 404 counts as already gone). For WhatsApp it also calls `container.group_manager.clear()` (deletes the saved groups that are `visible` to this user and brand). Then `_forget_env_pin` (owner only), `forget_cached_status`, `_check` and `_save_status`. The UI ([app/web/app.js](app/web/app.js) `disconnectPlatform`) asks the user to confirm first and swaps the card with `replaceCard`.

11. [app/api/connectors.py](app/api/connectors.py) → `_save_status(container, user, result)` — `container.storage.upsert(Collection.CONNECTOR_STATUS, f"status:{user.scope_id}:{platform}", to_record(result) | {"user_id", "brand_id"})` → `data/connector_status.json`. Status is written after connect and disconnect only, not on every read.

12. **CLI** — [connect_apps.py](connect_apps.py) → `main()` — parses the app list and flags (`--list`, `--save-only`, `--force`, `--no-save`, `--no-browser`, `--callback-url`, `--timeout`, `--no-wait`, `--user`). With `--user email`, `composio_user_for(settings, email)` reads `data/users.json` to swap `settings.composio_user_id` and forces `--no-save`. Builds `ComposioClient(settings)` and `client._get_sdk()`. `--list` → `show()`, `--save-only` → `save_only()`, otherwise `connect(sdk, settings, platform, args)` for each app → `_connect()`:
    - `active_account(list_accounts(...))` — if an account is already active (and no `--force`), it returns its ids.
    - `resolve_auth_config(sdk, settings, platform)` — the configured id, else the newest, else `create_twitter_auth_config(sdk)` for X (reads `TWITTER_CLIENT_ID`/`TWITTER_CLIENT_SECRET` from the env, never prints them), else a Composio-managed config.
    - `start_connection(...)` → `sdk.connected_accounts.link(settings.composio_user_id, auth_config_id, callback_url=..., allow_multiple=force)`. It prints and opens `redirect_url` (`webbrowser.open`), then `request.wait_for_connection(timeout=args.timeout)`.
    - `save_env(env_values(platform, account.id, auth_config_id))` — writes `<APP>_CONNECTED_ACCOUNT_ID` / `<APP>_AUTH_CONFIG_ID` into `.env` (keeping `.env.bak`). The running API must be restarted to pick up these values.

---

### Flow 6 — Media serving

Generated images, uploads and rendered videos are never served as public static files. The UI fetches each one through the authenticated API (`/api/media/{folder}/{filename}`) with the same `api()` helper, then shows it from a `blob:` URL, which the strict CSP allows. On the server, `safe_join` blocks path traversal. The extension must be on a per-folder allowlist, and `_owns` checks that a post or schedule *visible to the current user* actually references the file.

```
app/web/app.js  loadImage(imgEl, imagePath) / loadVideo(videoEl, videoPath)
   │  api(`/api/media/${folder}/${file}`, { raw: true }) → res.blob() → URL.createObjectURL → img.src / video.src
   ▼  (get_current_user: Flow 2 → ContextVar user)
app/api/media.py  get_media(folder: Literal["generated_images","uploads","generated_videos"], filename)
   │  base dir from settings
   │  safe_join(base, filename) ──► app/utils/file_handler.py   (regex, "..", resolved parent == base)
   │  suffix in _IMAGE_TYPES / _VIDEO_TYPES ; path.is_file()
   │  _owns(container, filename) ─► storage.list(HISTORY, SCHEDULES) ─► visible(raw) ─► _referenced(raw)
   ▼
FileResponse(path, media_type, Cache-Control: private, max-age=3600; X-Content-Type-Options: nosniff)
```

1. [app/web/app.js](app/web/app.js) → `loadImage(imgEl, imagePath)` / `loadVideo(videoEl, videoPath, link)` — takes the last two path segments of a stored path such as `generated_images/x.png` (for videos, always `generated_videos/<file>`) and calls `api(..., { raw: true })`. The request therefore carries the cookie or API key, `X-Requested-With` and `X-Brand-Id`. The response blob is cached in `imageCache` as an object URL and assigned to `src`. On failure it shows "Image could not be loaded." or "Video could not be loaded."

   ```javascript
   const [folder, file] = String(imagePath || "").replace(/\\/g, "/").split("/").slice(-2);
   if (!folder || !file) { imgEl.remove(); return; }
   try {
     if (!imageCache.has(imagePath)) {
       const res = await api(`/api/media/${encodeURIComponent(folder)}/${encodeURIComponent(file)}`, { raw: true });
       imageCache.set(imagePath, URL.createObjectURL(await res.blob()));
     }
     imgEl.src = imageCache.get(imagePath);
   ```

2. [app/dependencies.py](app/dependencies.py) → `get_current_user` — the media router is in the `secured` list in `create_app`, so Flow 2 runs and the user (and brand) is placed in the context var before `get_media` runs.

3. [app/api/media.py](app/api/media.py) → `get_media(folder, filename, container)` — `folder` is a `Literal`, so any other value fails validation. It maps the folder to `settings.generated_images_dir` / `upload_dir` / `generated_videos_dir`, then calls `safe_join`. It returns 404 when the suffix is not in `_IMAGE_TYPES` (png/jpg/jpeg/webp/gif) or `_VIDEO_TYPES` (mp4), when the file doesn't exist, or when `_owns` is false. The same 404 is used for every case, so the response doesn't reveal whether a file exists.

   ```python
   try:
       path = safe_join(base, filename)
   except UnsafePathError:
       raise HTTPException(status.HTTP_404_NOT_FOUND, "Media not found")
   media_type = types.get(path.suffix.lower())
   if media_type is None or not path.is_file() or not await _owns(container, filename):
       raise HTTPException(status.HTTP_404_NOT_FOUND, "Media not found")
   return FileResponse(path, media_type=media_type, headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})
   ```

4. [app/utils/file_handler.py](app/utils/file_handler.py) → `safe_join(base_dir, filename)` — the name must match `^[A-Za-z0-9][A-Za-z0-9._-]{0,150}$` with no `..`, and the resolved path's parent must be exactly the resolved base directory. Subfolders, absolute paths and symlink escapes are all rejected.

   ```python
   def safe_join(base_dir: Path, filename: str) -> Path:
       """Resolve ``filename`` inside ``base_dir``; reject anything that escapes it."""
       if not filename or not _SAFE_NAME_RE.match(filename) or ".." in filename:
           raise UnsafePathError("Invalid file name")
       base = base_dir.resolve()
       candidate = (base / filename).resolve()
       if candidate.parent != base:
           raise UnsafePathError("Path escapes the allowed directory")
       return candidate
   ```

5. [app/api/media.py](app/api/media.py) → `_owns(container, filename)` → `_referenced(node, names)` — calls `container.storage.list(...)` over `Collection.HISTORY` and `Collection.SCHEDULES` ([app/storage/json_storage.py](app/storage/json_storage.py)) and keeps only records where `visible(raw)` is true ([app/auth/context.py](app/auth/context.py): same owner, same brand or a default-brand record). It walks each record recursively for the `image_path`, `video_path` and `uploaded_image` fields and collects their base file names. The file is served only if `filename` is among them. One user can't fetch another user's image, even by guessing its UUID file name.

6. Back in the browser, the `FileResponse` body becomes a blob. The page CSP from `mount_web_ui` (`img-src 'self' blob: data:`, `media-src 'self' blob:`) lets the blob URL display, while any other origin is blocked.

---

## Part 2 — Making and scheduling posts

This part follows real calls through the code, one file at a time, for the five main ways a post gets made, reviewed, scheduled and published. All paths are relative to the `social_media_agent` folder.

Shared objects you will meet in every flow:

| Object | Defined in | What it is |
|---|---|---|
| `PostRequest` | [app/schemas/input_schema.py](app/schemas/input_schema.py) | The validated user input (topic / script / text / website / uploaded image, platforms, `ContentPreferences`, `require_approval`). Its `input_type` property works out the `InputType`. |
| `WorkflowTrigger` | [app/schemas/post_schema.py](app/schemas/post_schema.py) | One "run the workflow" order: `execution_id`, `execution_type` (`ONE_TIME`, `SCHEDULED`, `AGENT`), the `PostRequest`, plus schedule fields (`schedule_id`, `slot_id`, `original_topic`, `planned_for`). |
| `ExecutionRecord` | [app/schemas/post_schema.py](app/schemas/post_schema.py) | The saved state of one post: status, per-step `steps`, content, captions, image/video, `pending_payloads`, `destination_results`, token usage, `pending_schedule`, `feed_state`. Stored in `data/history.json`. |
| `AppContainer` | [app/dependencies.py](app/dependencies.py) | The composition root. It holds `orchestrator`, `history`, `schedules`, `scheduler`, `posting_agent` and so on, and it runs background tasks (`run_in_background`, `run_task`). |

---

### Flow 1 — Create a post once

**What happens and why.** The Create page sends a multipart form to `POST /api/posts/create?wait=false`. The endpoint checks the input, turns it into a `PostRequest`, and wraps that in a `WorkflowTrigger`. It saves a `PENDING` `ExecutionRecord` straight away so the browser has something to poll, starts the workflow as a background task, and returns `202 Accepted`. In the background, `OrchestratorAgent._run` goes through nine fixed steps: analysis → topic_selection → research → content → image → video → captions → formatting → publishing. Each step runs inside `_step()`, which times the step, counts its tokens and saves the record. Meanwhile the browser polls `/api/posts/status/{id}` and draws a progress bar from the step states.

```
app/web/app.js                 app/api/posts.py                      app/dependencies.py
submitCreate()──buildRequest()─► create_post()                        
  POST /api/posts/create?wait=false   │ ContentPreferences / PostRequest
                                      │ _store_upload()──► utils/media_handler.save_image_bytes()
                                      │ WorkflowTrigger(ONE_TIME)
                                      ├──► agents/orchestrator.register() ──► storage/history_manager.save()
                                      │                                         └─► storage/json_storage.mutate()
                                      └──► AppContainer.run_in_background(trigger)
                                                 └─► asyncio task: orchestrator.execute(trigger)
                                                        │ usage_tracker_var = UsageTracker()  (utils/token_usage)
                                                        └─► _run(record, trigger)
   _brand() ─────────────────────────► storage/brand_store.get()
   _step("analysis")      _analyse() ─► _read_website() ─► tools/website_tools.find_url / locate_website / fetch_website
                                     └► self.ask()  (agents/base.SocialAgent → Agno) → OrchestratorAnalysis
                          topics.ensure()  (history_manager.TopicStore)
   _step("topic_selection") _select_angle() ─► tools/history_tools.load_history_context()
                                             ─► agents/topic_selector.run() ─► tools/topic_tools.pick_fresh_angle()
                                             ─► history_manager.reserve_angle()          → TopicSelection
   _step("research")      agents/web_search_agent.run() ─► tools/web_search_tools.SearchProvider.search() → ResearchResult
   _step("content")       _write_content() ─► agents/content_writer.run() ─► utils/duplicate_checker.check_duplicate()
   _step("image")         agents/image_generator.run()                                    → ImageResult
   _step("video")         _make_video() ─► agents/video_generator.run() (optional)        → VideoResult | None
   _step("captions")      agents/caption_generator.run() ─► tools/caption_tools.*         → CaptionSet
   _step("formatting")    agents/post_formatter.run() ─► tools/formatter_tools.*          → FormattedPayloads
   approval gate ── require_approval? ── yes → status AWAITING_APPROVAL, save, stop
                                       └─ no  → _publish() ─► _step("publishing") ─► agents/poster_agent.run()
                                                                                   └─► tools/poster_tools.PublishingService.publish()
app/web/app.js followExecution() ── every 1.5 s ──► GET /api/posts/status/{id}  (posts.execution_status)
                                 └─ when done ───► GET /api/posts/{id}          (posts.get_post)
```

**Hops**

1. [app/web/app.js](app/web/app.js) → `buildRequest()`: reads the Create form into a `FormData`: one of `topic` / `website` (+ `text` notes) / `text` / `script`; repeated `platforms` and `whatsapp_group_ids`; `preferences` as a JSON string (tone, language, `image_mode`, `image_style`, video options, `post_style`, `offer`, …); an optional `image` file; `review=true` if "review first" is ticked; and `recurrence`/`start_date`/`end_date` only when "Repeat" is chosen (that case is Flow 3).
   ```js
   const prefs = {
     tone: val("tone") || "professional",
     language: val("language") || "English",
     max_words: Number(val("max_words")) || 220,
     emoji_level: val("emoji_level") || "minimal",
     include_hashtags: form.elements.include_hashtags.checked,
     image_mode: choice === "none" ? "none" : choice === "upload" ? "reuse_uploaded" : "generate",
     image_style: choice === "illustration" ? "illustration" : "poster",
     use_script_verbatim: source === "script" && form.elements.verbatim.checked,
   };
   ```
2. [app/web/app.js](app/web/app.js) → `submitCreate()` → `api()`: sends the form to `/api/posts/create?wait=false`. `api()` adds the `X-Requested-With` header (CSRF guard), `X-Brand-Id` (the selected brand) and `X-API-Key` (only for the admin login). If the response is `{status: "SCHEDULED"}` it renders that card. Otherwise it calls `followExecution(body.execution_id)`.
3. [app/api/posts.py](app/api/posts.py) → `create_post()`: parses `preferences` into `ContentPreferences`. It refuses `start_date`/`end_date` when no recurrence is set. It saves an upload with `_store_upload()` and builds the `PostRequest`. JSON and validation errors come back as HTTP 422.
   ```python
   prefs = ContentPreferences.model_validate(json.loads(preferences)) if preferences else ContentPreferences()
   config = None
   if recurrence != Recurrence.NONE:
       config = ScheduleConfigInput(frequency=Frequency(recurrence.value), start_date=start_date, end_date=end_date)
   elif start_date or end_date:
       raise HTTPException(HTTP_422, "start_date/end_date need a recurrence: hourly, every_6_hours, every_12_hours or daily")
   uploaded = await _store_upload(image, container) if image is not None and image.filename else None
   ```
4. [app/api/posts.py](app/api/posts.py) → `_store_upload()` → [app/utils/media_handler.py](app/utils/media_handler.py) `save_image_bytes()`: reads at most `max_upload_bytes + 1` bytes, checks that the bytes really are an image (`InvalidImageError` → 422) and writes `up_<…>` into `upload_dir`. Only the bare **filename** goes into `PostRequest.uploaded_image`, and its validator rejects anything with `/`, `\` or `..`.
5. [app/schemas/input_schema.py](app/schemas/input_schema.py) → `PostRequest._has_input()`: when a link is pasted into topic, text or script, it is moved to `website`. The validator also requires at least one input and rejects script and text together. `input_type` then picks `SCRIPT`, `WEBSITE`, `TEXT`, `TEXT_AND_IMAGE`, `IMAGE` or `TOPIC`.
6. [app/api/posts.py](app/api/posts.py) → `create_post()` (no recurrence, `wait=false`): builds `WorkflowTrigger(execution_id=new_execution_id(), execution_type=ONE_TIME, request=…)`, registers it, starts it in the background and returns **202** with `ExecutionResponse.from_record(record)`.
   ```python
   trigger = WorkflowTrigger(execution_id=new_execution_id(), execution_type=ExecutionType.ONE_TIME, request=request)
   if config is None:
       if wait:
           record = await container.orchestrator.execute(trigger)
           return ExecutionResponse.from_record(record)
       record = await container.orchestrator.register(trigger)
       container.run_in_background(trigger)
       return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=ExecutionResponse.from_record(record).model_dump(mode="json"))
   ```
7. [app/agents/orchestrator.py](app/agents/orchestrator.py) → `register()`: if the id already exists it returns that record. Otherwise it builds a `PENDING` `ExecutionRecord` from the trigger (platforms, preferences, `request_snapshot=req.model_dump()`, `feed_state=NEW` only for `AGENT` runs) and calls `history.save()`.
8. [app/storage/history_manager.py](app/storage/history_manager.py) → `HistoryManager.save()`: `stamp(record)` writes the owner and brand onto the record. The save then runs `storage.mutate(Collection.HISTORY, op)`.
9. [app/storage/json_storage.py](app/storage/json_storage.py) → `JsonStorage.mutate()`: runs in a worker thread under a per-collection `FileLock`. It reads `history.json`, applies `op`, and writes again **only if something changed**. The write is atomic: temp file + `fsync`, copy of the old file to `.bak`, then `os.replace` (retried on Windows `PermissionError`).
10. [app/dependencies.py](app/dependencies.py) → `AppContainer.run_in_background()`: `asyncio.create_task(run())`, where `run()` awaits `orchestrator.execute(trigger)` and then the optional `then(record)` callback (Flow 3 uses it). The task is kept in `background_tasks` so shutdown can cancel it.
11. [app/agents/orchestrator.py](app/agents/orchestrator.py) → `execute()`: puts the execution id into the log context and installs a **fresh `UsageTracker`** in `usage_tracker_var`. It calls `register()` again (returns the same record) and refuses anything that is not `PENDING`. It then calls `_run()`. Any exception becomes `_fail()`: steps still `RUNNING` turn `FAILED`, and the status is `PARTIALLY_COMPLETED` if any destination already published, otherwise `FAILED`. At the end `_log_usage_summary()` logs a per-step token table.
    ```python
    token = execution_id_var.set(trigger.execution_id)
    usage_token = usage_tracker_var.set(UsageTracker())
    record = await self.register(trigger)
    ...
    try:
        if record.status not in (ExecutionStatus.PENDING,):
            raise WorkflowError(f"Execution {record.execution_id} already {record.status.value}")
        record = await self._run(record, trigger)
    ```
12. **How `_step()` saves and counts tokens.** [app/agents/orchestrator.py](app/agents/orchestrator.py) → `_step()` is an async context manager. It snapshots the tracker and marks the step `RUNNING`. When the block ends it stores the token **delta** for this step in `record.token_usage[step]`, sets `COMPLETED` (unless the block already set `SKIPPED`/`FAILED`), and calls `history.save(record)`. So the UI sees progress after every step. If the block raises, the delta is still recorded, but nothing is saved there; `_fail()` saves.
    ```python
    try:
        yield
    except BaseException:
        finish("FAILED")
        raise
    if record.steps[step] == StepStatus.RUNNING:
        record.steps[step] = StepStatus.COMPLETED
    finish(record.steps[step].value)
    await self.history.save(record)
    ```
    Where the tokens come from: every LLM call goes through [app/agents/base.py](app/agents/base.py) `SocialAgent.ask()` → `retry_async(_ask_once)`, which calls `record_usage(self.name, run.metrics)`. In [app/utils/token_usage.py](app/utils/token_usage.py), `record_usage()` → `extract_usage()` reads input, output and total tokens, then `UsageTracker.record(source, …)` adds them to `total` and `by_source[agent name]`. Before the final save, `_apply_usage()` copies `tracker.total` → `record.total_token_usage` and `tracker.by_source` → `record.token_usage_by_agent`, both as `TokenUsage`.
13. [app/agents/orchestrator.py](app/agents/orchestrator.py) → `_run()` start: sets `status=RUNNING` and `started_at`, saves, then `_brand()` → [app/storage/brand_store.py](app/storage/brand_store.py) `BrandStore.get()`. With no `brand_id` it uses the brand from the request's user context (`X-Brand-Id`), or else the default brand. The profile is used only when `use_in_posts` is set, and a broken profile is logged and ignored.
14. **analysis**: `_analyse()`:
    * With a `website`: `_read_website()` → [app/tools/website_tools.py](app/tools/website_tools.py). `find_url(website)` handles a link or domain. Otherwise `locate_website(name, self.web_search.provider)` finds the site by web search. Then `fetch_website(url)` runs inside `retry_async` and returns `WebsiteContent`, and `record.website_url` / `website_title` are set.
    * `InputType.TOPIC`, or a website plus a topic: no LLM call. It returns `(req.topic, needs_research=True, page)`.
    * Otherwise (script, text, image, or website without a topic): it builds a prompt from `page.digest(2000)` + user notes and calls `self.ask(prompt, images=[upload])` → [app/agents/base.py](app/agents/base.py) `SocialAgent.ask()` → Agno `Agent.arun(..., output_schema=OrchestratorAnalysis)`. That returns `original_topic` and `needs_research`.

    The step then calls `self.topics.ensure(topic, execution_id)` ([app/storage/history_manager.py](app/storage/history_manager.py) `TopicStore.ensure`, which writes `topics.json`) and sets `record.original_topic`, `topic_key` and `topic_id`.
15. **topic_selection**: `_select_angle()` tries up to 3 times:
    * [app/tools/history_tools.py](app/tools/history_tools.py) `load_history_context()` → `history.recent_for_topic()` returns a `HistoryContext` (recent records, `used_angles`, `comparison_texts`).
    * [app/agents/topic_selector.py](app/agents/topic_selector.py) `TopicSelectorAgent.run(TopicSelectionInput, context)` makes up to 2 LLM rounds. [app/tools/topic_tools.py](app/tools/topic_tools.py) `pick_fresh_angle()` picks the first suggested angle that is not similar to a used or blocked one. The result is a `TopicSelection` (angle, candidates, `search_query`).
    * [app/storage/history_manager.py](app/storage/history_manager.py) `reserve_angle()` **claims the angle atomically under the storage lock**. It compares against the same owner's and brand's recent posts using `duplicate_checker.is_similar_angle`. On a conflict both angles go into `blocked` and it loops. After 3 failures it raises `AngleExhaustedError`.
    ```python
    conflict = await self.history.reserve_angle(
        record.execution_id,
        topic,
        selection.angle,
        lookback=self.settings.history_lookback,
        threshold=self.settings.angle_similarity_threshold,
    )
    if conflict is None:
        record.content_angle = selection.angle
        record.angle_reserved_at = utcnow()
        return selection
    ```
16. **research**: only if `needs_research`. The query is `"{page.name} {angle}"` for a website, else `selection.search_query`. [app/agents/web_search_agent.py](app/agents/web_search_agent.py) `WebSearchAgent.run(ResearchInput)` calls `provider.search()` from [app/tools/web_search_tools.py](app/tools/web_search_tools.py) (`TavilySearch` / `SerpApiSearch`, picked by `build_search_provider`) inside `retry_async`. It formats the hits with `format_hits_for_prompt()` and calls `self.ask()` → `ResearchSynthesis`. **Findings whose URL is not among the hits are dropped.** It returns a `ResearchResult`, and `record.research_sources = research.findings`. With no provider or a search error, the step is marked `SKIPPED`/`FAILED` with a warning and the post continues.
17. **content**: `_write_content()` loads the history context again and loops up to `max_content_regenerations + 1` times:
    * [app/agents/content_writer.py](app/agents/content_writer.py) `ContentWriterAgent.run(WriterInput)` returns a `ContentDraft`. A verbatim script skips the LLM. Otherwise it is `ask()`, then `trim_to_words(normalize_whitespace(...))`.
    * [app/utils/duplicate_checker.py](app/utils/duplicate_checker.py) `check_duplicate(draft.body, context.comparison_texts, threshold)`. An exact fingerprint match or shingle similarity ≥ threshold counts as a duplicate, and the next attempt gets "too similar" feedback.
    * The draft is stored in `record.generated_content`, `content_headline` and `content_fingerprint`. If every attempt is a duplicate it raises `DuplicateContentError`.
    ```python
    dup = check_duplicate(draft.body, context.comparison_texts, self.settings.content_similarity_threshold)
    if not dup.is_duplicate:
        break
    if verbatim:
        record.warnings.append(f"User script resembles previous post {dup.matched_id} ({dup.reason})")
        break
    record.retry_info["content_regeneration"] = attempt + 1
    ```
18. **image** (summary; its internals are covered elsewhere): [app/agents/image_generator.py](app/agents/image_generator.py) `ImageGeneratorAgent.run(ImageInput)` gets the topic, angle, content, the user's request, headline, offer, and brand name, colour and logos (from the website page or the brand profile). It returns an `ImageResult`. `image_mode=NONE` → `SKIPPED`. An upload with `AUTO`/`REUSE_UPLOADED` → `_reuse_upload`. Otherwise an LLM plans an `ImagePrompt`, the provider generates the image, it may run a spelling check and place a logo, and the file is stored. The orchestrator copies `image_status`, `image_path` and `image_concept`. A `FAILED` image stops the run unless `allow_post_without_image` is set.
19. **video** (optional, summary): `_make_video()` marks the step `SKIPPED` unless `preferences.video_mode == "generate"` and a `video_generator` exists. If both hold, it calls `VideoGeneratorAgent.run(self._video_input(...))` ([app/agents/video_generator.py](app/agents/video_generator.py)), and `_apply_video()` copies the `VideoResult` onto the record. A video failure only adds a warning.
20. **captions**: [app/agents/caption_generator.py](app/agents/caption_generator.py) `CaptionGeneratorAgent.run(CaptionInput)` makes one `ask()` call that returns a `CaptionSet`. Each caption is then cleaned with [app/tools/caption_tools.py](app/tools/caption_tools.py) `strip_hashtags()` and `limit_emojis()`. Empty captions fall back to the post body, and hashtags go through `normalize_hashtags()`. A website or brand link is added to any caption the LLM left it out of. The orchestrator copies the captions into `record.caption`, `whatsapp_message`, `instagram_caption`, `twitter_text` and `hashtags`. After that, `_resolve_group_ids()` picks the WhatsApp groups: the request's groups, or else the enabled selected groups from `WhatsAppGroupManager.list_selected()`.
21. **formatting**: [app/agents/post_formatter.py](app/agents/post_formatter.py) `PostFormatterAgent.run(FormatInput)` is deterministic, using [app/tools/formatter_tools.py](app/tools/formatter_tools.py) (`PLATFORM_RULES`, `strip_markdown`, `to_whatsapp_markup`, `compose`, `twitter_length`, `truncate_at_sentence`/`truncate_weighted`). `_fit()` calls the LLM only when text is over a platform limit. `_prepare_image()` converts the image per platform with `media_handler.convert_for_platform`. It returns `FormattedPayloads` (`linkedin`/`whatsapp`/`instagram`/`twitter` payloads + `rejected` + `warnings`). For example, Instagram without an image or video goes into `rejected`.
22. **approval gate** in `_run()`: if `require_approval` is set and the type is `ONE_TIME` or `AGENT`, it stores `record.pending_payloads = payloads`, sets `AWAITING_APPROVAL`, applies usage, saves and **returns without publishing** (Flow 2 continues from here). Scheduled runs always publish.
    ```python
    if req.require_approval and trigger.execution_type in (ExecutionType.ONE_TIME, ExecutionType.AGENT):
        record.pending_payloads = payloads
        record.status = ExecutionStatus.AWAITING_APPROVAL
        self._apply_usage(record)
        log.info("Post ready; waiting for the user's approval before publishing")
        return await self.history.save(record)

    await self.history.save(record)  # persist payload state before anything is sent
    return await self._publish(record, payloads, list(req.platforms), group_ids)
    ```
23. **publishing** (summary): `_publish()` runs `_step("publishing")` → [app/agents/poster_agent.py](app/agents/poster_agent.py) `PosterAgent.run(PosterInput)` → [app/tools/poster_tools.py](app/tools/poster_tools.py) `PublishingService.publish(execution_id, payloads, platforms, group_ids)`. That builds targets, publishes them in parallel (`_publish_one`, keyed by an idempotency key `"{execution_id}:{destination_id}"`), and posts replies second. It writes each `DestinationResult` into history as it goes (`history.record_destination`). Afterwards the orchestrator **reloads** those results from history and sets the status: `COMPLETED` (all published), `PARTIALLY_COMPLETED` (some), or `FAILED` (none). It then copies per-destination warnings and errors, sets `finished_at`, calls `_apply_usage()` and saves.
24. **UI polling**: [app/web/app.js](app/web/app.js) → `followExecution()` calls `GET /api/posts/status/{id}` every 1.5 s (every 3 s when the server can't be reached) and draws `status.steps` with `renderSteps()` until the status is no longer running. Then it calls `GET /api/posts/{id}`.
    * [app/api/posts.py](app/api/posts.py) → `execution_status()`: `history.get()` → `ExecutionResponse.from_record(record)` + `steps` as plain strings. An unknown id raises `ExecutionNotFoundError` (404 via [app/main.py](app/main.py)).
    * [app/api/posts.py](app/api/posts.py) → `get_post()`: `history.require(post_id)` returns the full `ExecutionRecord`.
    * Back in `submitCreate()`: an `AWAITING_APPROVAL` record → `renderApproval()` (Flow 2). Anything else → `renderResult()`.

---

### Flow 2 — Review → approve / discard / edit / regenerate

**What happens and why.** When "review first" is on, the workflow stops after formatting with the exact `FormattedPayloads` saved in `record.pending_payloads`. Approving publishes **those saved payloads**: nothing is regenerated, so what was previewed is exactly what gets posted. Every action claims the record with an atomic `history.update()`, so a double click cannot publish twice or change a post that was already sent. On the **Create** result card the user can only Approve or Discard (`/api/posts/{id}/approve|discard`). Editing text and regenerating text or image are **Feed draft** actions (`/api/agent/feed/{id}/…`), and they only accept `AGENT` posts. They call the same orchestrator methods. If the post carries a `pending_schedule` (it was the first post of a repeat), approving it starts the schedule through `ScheduleManager.start_pending`.

```
app/web/app.js renderApproval()                    app/api/posts.py                 app/agents/orchestrator.py
  "Approve & post" ── POST /api/posts/{id}/approve ─► approve_post() ──────────────► publish_approved()
                                                        │                              claim(): AWAITING_APPROVAL → RUNNING
                                                        │                              _publish(pending_payloads) ─► poster ─► poster_tools
                                                        └─ if record.pending_schedule ─► scheduler/schedule_manager.start_pending()
                                                                                            └─► create(record.execution_id, config, window)
  "Discard"  ──────── POST /api/posts/{id}/discard ─► discard_post() ───────────────► discard()  → CANCELLED

app/web/app.js draftCard() (Feed)                  app/api/agent.py
  textarea blur ───── PUT  /api/agent/feed/{id}/text ──────────► edit_text() ─► PostingAgent._agent_post() ─► orchestrator.edit_text()
  "Regenerate text" ─ POST /api/agent/feed/{id}/regenerate-text ► regenerate_text() ─────────────────────────► orchestrator.regenerate_text()
  "Regenerate image"─ POST /api/agent/feed/{id}/regenerate-image► regenerate_image() ────────────────────────► orchestrator.regenerate_image()
                                                    all three end in orchestrator._save_draft() ─► history_manager.update()
```

**Hops**

1. [app/web/app.js](app/web/app.js) → `renderApproval()`: shows `imageBlock(record)`, `videoSection(record)`, `approvalPreview(record.pending_payloads)` (one tab per platform with the exact text) and the `rejected` platforms. When `record.pending_schedule` is set it also shows "Approving also starts the repeating schedule."
2. [app/web/app.js](app/web/app.js) Approve → `POST /api/posts/{id}/approve`, then `GET /api/posts/{id}`, then `renderResult(container, full, { schedule: result.schedule })`.
3. [app/api/posts.py](app/api/posts.py) → `approve_post()`: `orchestrator.publish_approved(execution_id)` → `ExecutionResponse`. If `record.pending_schedule` is set, it calls `container.schedules.start_pending(record)` and returns the `ScheduleView` (or a warning when the post was not published).
   ```python
   record = await container.orchestrator.publish_approved(execution_id)
   body = ExecutionResponse.from_record(record).model_dump(mode="json")
   body["schedule"] = None
   if record.pending_schedule:
       view = await container.schedules.start_pending(record)
   ```
4. [app/agents/orchestrator.py](app/agents/orchestrator.py) → `publish_approved()`: `history.update(execution_id, claim)` switches `AWAITING_APPROVAL` → `RUNNING` under the storage lock. Any other state raises `ApprovalError`, which [app/main.py](app/main.py) maps to **409**. It sets `usage_tracker_var` to `None`, so `_apply_usage()` keeps the token totals recorded while the post was being made. It then calls `_publish(record, record.pending_payloads, record.platforms, record.whatsapp_group_ids)`, the same publish path as Flow 1 hop 23. A failure goes through `_fail()`.
   ```python
   def claim(record: ExecutionRecord) -> None:  # atomic: a double click cannot publish twice
       if record.status != ExecutionStatus.AWAITING_APPROVAL or record.pending_payloads is None:
           raise ApprovalError(f"This post is {record.status.value.lower().replace('_', ' ')}, not waiting for approval")
       record.status = ExecutionStatus.RUNNING

   record = await self.history.update(execution_id, claim)
   ```
5. [app/storage/history_manager.py](app/storage/history_manager.py) → `HistoryManager.update(execution_id, fn)`: loads the raw dict under the lock, checks it is `visible()` to the current user, validates it into an `ExecutionRecord`, runs `fn`, sets `updated_at` and writes it back. It is used by every "claim" and "draft change" below.
6. [app/scheduler/schedule_manager.py](app/scheduler/schedule_manager.py) → `start_pending(record)`: clears `pending_schedule` on the record. If the post is not `COMPLETED`/`PARTIALLY_COMPLETED`, it drops the schedule (returns `None`). Otherwise it rebuilds the window from `pending["start_at"]` and `["end_at"]` and calls `create(record.execution_id, ScheduleConfigInput.model_validate(pending["config"]), window)` (continued in Flow 3, hop 7).
7. [app/web/app.js](app/web/app.js) Discard → `POST /api/posts/{id}/discard` → [app/api/posts.py](app/api/posts.py) `discard_post()` → [app/agents/orchestrator.py](app/agents/orchestrator.py) `discard()`: in one `history.update()` it sets `CANCELLED`, `steps["publishing"]=SKIPPED`, an error note, `pending_schedule=None` (so no schedule starts) and `finished_at`.
8. **Edit text** (Feed): [app/web/app.js](app/web/app.js) `draftCard()` → `saveEdits()` on textarea blur sends `PUT /api/agent/feed/{id}/text {platform, text}` (a `DraftTextEdit`) for each changed platform. [app/api/agent.py](app/api/agent.py) `edit_text()` → `PostingAgent._agent_post()` (must be `ExecutionType.AGENT`) → `orchestrator.edit_text()`. It checks length against `PLATFORM_RULES[platform]` (caption limit with media, text limit without; X uses `twitter_length`) and then sets `pending_payloads.<platform>.text` with `_save_draft()`.
   ```python
   def guarded(r: ExecutionRecord) -> None:
       if r.status != ExecutionStatus.AWAITING_APPROVAL or r.pending_payloads is None:
           raise ApprovalError("This post was published or discarded meanwhile")
       apply(r)

   return await self.history.update(execution_id, guarded)
   ```
9. **Regenerate text** (Feed): `POST /api/agent/feed/{id}/regenerate-text {suggestion}` (`RegenerateRequest`) → [app/api/agent.py](app/api/agent.py) `regenerate_text()` → `orchestrator.regenerate_text()`. It loads the draft (`_draft()`), calls `content_writer.run(WriterInput(..., feedback="Rewrite this post. The user asks: …"))` and then `caption_generator.run(CaptionInput)`. It reuses the existing image and video (`_media()`), re-formats with `_format()` → `post_formatter.run`, and saves the new content, captions and `pending_payloads` through `_save_draft()`. The topic, angle and research are kept.
10. **Regenerate image** (Feed): the UI first saves text edits, then sends `POST /api/agent/feed/{id}/regenerate-image` → [app/api/agent.py](app/api/agent.py) `regenerate_image()` → `orchestrator.regenerate_image()`. It calls `image_generator.run(ImageInput(image_mode=GENERATE, user_request=suggestion + topic, …))`, and a failure raises `ApprovalError`. It re-formats only to get per-platform media, then **swaps only `image_path`** in each existing payload so edited text stays. A platform that was rejected for lacking an image (e.g. Instagram) gets its new payload added.
11. Each Feed endpoint turns `ApprovalError` / `AgentError` into **409** with `_conflict()`. The UI re-renders the card with the returned `ExecutionRecord` (`rerender(fresh)`).

---

### Flow 3 — Recurring post (Create → Repeat on a schedule)

**What happens and why.** A recurrence (`hourly`, `every_6_hours`, `every_12_hours`, `daily`) turns the request into a `ScheduleConfigInput`. The start and end are checked **before anything is published** (`resolve_window`). If the start is now, the first post runs as a normal one-time workflow, and the schedule is created **only after that post is published** (or after it is approved, when review is on). That way a failed first post never leaves behind a schedule. If the start is later, nothing runs now: a `ScheduleRecord` is saved straight from the request. Each saved schedule is registered as APScheduler jobs, but only in the one process holding the scheduler's file lock. Every time a job fires, `ScheduledJobRunner.run` builds a fresh `SCHEDULED` `WorkflowTrigger` and runs the **whole** workflow again (new angle, research and content), as the schedule's owner.

```
app/web/app.js buildRequest() (recurrence, start_date, end_date)
   └─► POST /api/posts/create?wait=false ─► app/api/posts.py create_post()
            ScheduleConfigInput(frequency, start_date, end_date)
            schedules.resolve_window(config) ─► (start_at, end_at)
            ├─ not starts_now(start_at):  [website only → find_url/locate_website/fetch_website to name the topic]
            │      schedules.create_from_request(request, config, window) ─► _save_new() ─► register()
            │      ◄─ 201 {"status":"SCHEDULED", schedule}
            └─ starts_now: orchestrator.register(trigger)
                           container.run_in_background(trigger, then=start_schedule)
                                └─► orchestrator.execute(trigger) (Flow 1)
                                └─► start_schedule(record)
                                      AWAITING_APPROVAL → schedules.pending(config, window) → record.pending_schedule (Flow 2 approve → start_pending)
                                      COMPLETED/PARTIAL → schedules.create(execution_id, config, window)
                                                              └─► source_execution() → _save_new() → register()
app/scheduler/schedule_manager.py register()
   └─► for each TimeSlot: scheduler/scheduler.SchedulerService.add_job(job_id, runner.run, build_trigger(), kwargs)
                                                  (only if this process owns scheduler.owner.lock)
      ... time passes, APScheduler fires ...
app/scheduler/jobs.py ScheduledJobRunner.run(schedule_id, slot_id)
   └─► per-schedule asyncio.Lock ─► _run_locked() ─► as_user(owner/brand ctx) ─► _run_as_owner()
          PostRequest(topic=schedule.original_topic, …) + WorkflowTrigger(SCHEDULED)
          └─► orchestrator.execute(trigger)  (full Flow 1 workflow, no approval gate)
          └─► manager.record_execution(schedule_id, slot_id, record)  → last_execution, execution_count
```

**Hops**

1. [app/web/app.js](app/web/app.js) → `buildRequest()`: when `createState.when === "repeat"` it appends `recurrence` and, if filled in, `start_date` / `end_date` (India time). Submission is the same as in Flow 1.
2. [app/api/posts.py](app/api/posts.py) → `create_post()`: `Recurrence` (in [app/schemas/schedule_schema.py](app/schemas/schedule_schema.py), mirroring `Frequency`) becomes `ScheduleConfigInput(frequency=Frequency(recurrence.value), start_date, end_date)`. Its `_moment` validator turns `YYYY-MM-DD` into a `date` and `YYYY-MM-DDTHH:MM` into a `datetime`. The `PostRequest` and the `ONE_TIME` `WorkflowTrigger` are built exactly as in Flow 1.
3. [app/scheduler/schedule_manager.py](app/scheduler/schedule_manager.py) → `resolve_window(config)`: no start means **now**. A past start raises `ScheduleValidationError` (→ 422), and so does an end that is not after the start. A date-only end becomes 23:59:59 that day. It returns `(start_at, end_at)` as aware datetimes in `Asia/Kolkata` (or `config.timezone`). `starts_now(start_at)` is true when the start is within 1 minute.
   ```python
   window = container.schedules.resolve_window(config)
   if not container.schedules.starts_now(window[0]):
       if request.website and not request.topic:
           # No post exists yet to take the topic from: name it after the website (each run re-reads the site).
           url = find_url(request.website) or await locate_website(request.website, container.orchestrator.web_search.provider)
           page = await fetch_website(url)
           request = request.model_copy(update={"topic": page.name, "website": page.url})
       view = await container.schedules.create_from_request(request, config, window)
   ```
4. **Later start**: [app/scheduler/schedule_manager.py](app/scheduler/schedule_manager.py) → `create_from_request(request, config, window)`: it requires `request.topic`, then calls `_save_new(config, start_at, end_at, request.whatsapp_group_ids, original_topic=…, topic_key=…, input_type=…, uploaded_image=…, website_url=…, platforms=…, preferences=…)` and returns `_view(schedule)`, a `ScheduleView` with `upcoming_runs` and `next_execution`. The endpoint answers **201** `{"status": "SCHEDULED", "message": …, "schedule": …}`, and `app.js` shows it with `renderScheduledOnly()`.
5. **Start now**: [app/api/posts.py](app/api/posts.py) → `register(trigger)` + `container.run_in_background(trigger, then=start_schedule)` → **202** with `next_action=None`, `schedule=None` and a message. After the workflow (Flow 1), `start_schedule(record)` runs:
   ```python
   async def start_schedule(record: ExecutionRecord) -> Optional[ScheduleView]:
       if record.status == ExecutionStatus.AWAITING_APPROVAL:
           # Start the schedule only after the user approves (and we publish) this first post.
           pending = container.schedules.pending(config, window)

           def remember(r: ExecutionRecord) -> None:
               r.pending_schedule = pending

           await container.history.update(record.execution_id, remember)
           return None
       if record.status not in (ExecutionStatus.COMPLETED, ExecutionStatus.PARTIALLY_COMPLETED):
           log.warning("First post %s is %s; recurring schedule not created", record.execution_id, record.status.value)
           return None
       return await container.schedules.create(record.execution_id, config, window)
   ```
   `ScheduleManager.pending()` is a plain dict `{config, start_at, end_at}` saved on the record; Flow 2's `start_pending()` reads it back later. In the UI, `submitCreate()` → `findSchedule()` polls `GET /api/schedules` up to 6 times for a schedule whose `source_execution_id` matches.
6. [app/scheduler/schedule_manager.py](app/scheduler/schedule_manager.py) → `create(source_execution_id, config, window)` → `source_execution()`: the source must be `ONE_TIME` or `AGENT`, `COMPLETED`/`PARTIALLY_COMPLETED`, and have an `original_topic`. The schedule copies its topic, `topic_id`, `topic_key`, `input_type`, `content_fingerprint`, `uploaded_image`, `website_url`, platforms and preferences. Then `history.set_recurring_decision(source, RecurringDecision.YES)`.
7. [app/scheduler/schedule_manager.py](app/scheduler/schedule_manager.py) → `_save_new()`:
   * `_validate_groups()` checks the WhatsApp groups through `group_manager.resolve_targets`.
   * It re-localises start and end to the schedule's named timezone.
   * `_slots()` makes one `TimeSlot(slot_id="every_{h}h", time=start HH:MM)` for interval frequencies, or one slot per time for daily.
   * It builds a `ScheduleRecord(schedule_id="sch_…")` and calls `stamp(schedule)` (owner and brand, so runs post as this user and brand).
   * `storage.upsert(Collection.SCHEDULES, …)` writes `schedules.json`, then `self.register(schedule)`.
8. [app/scheduler/schedule_manager.py](app/scheduler/schedule_manager.py) → `register(schedule)`: it returns straight away unless this process's scheduler is running and has a `runner`, in which case the owner process picks the schedule up on reconcile. Otherwise it unregisters old jobs and, for an active schedule that has not ended, adds one job per slot. The job name includes `updated_at`, which `reconcile()` uses to spot edits made elsewhere.
   ```python
   for slot in schedule.slots:
       self.scheduler.add_job(
           job_id(schedule.schedule_id, slot.slot_id),
           self.runner.run,
           self.build_trigger(schedule, slot),
           kwargs={"schedule_id": schedule.schedule_id, "slot_id": slot.slot_id},
           name=self._job_name(schedule),
       )
   ```
9. [app/scheduler/schedule_manager.py](app/scheduler/schedule_manager.py) → `build_trigger(schedule, slot)`: `IntervalTrigger(hours=1|6|12, start_date=start, end_date=end, timezone=tz)` for `INTERVAL_HOURS` frequencies. Daily, weekly and custom get a `CronTrigger(day_of_week, hour, minute, start_date, end_date, timezone)`.
10. [app/scheduler/scheduler.py](app/scheduler/scheduler.py) → `SchedulerService.add_job()`: `AsyncIOScheduler.add_job(..., replace_existing=True)`. The defaults are `coalesce=True`, `max_instances=1` and `misfire_grace_time` from settings. **Owner lock**: `start()` takes `FileLock(data_dir/"scheduler.owner.lock")` with `timeout=0`. Only the process that gets it starts APScheduler (`is_owner=True`), so in any other process `register()` does nothing. This lets the scheduler run inside the API (`SCHEDULER_ENABLED=true`) or as its own process (`python -m app.scheduler.scheduler` → `run_standalone()`).
11. **When a job fires**: [app/scheduler/jobs.py](app/scheduler/jobs.py) → `ScheduledJobRunner.run(schedule_id, slot_id)` takes a per-schedule `asyncio.Lock` and waits up to `scheduler_overlap_wait_seconds`. If it times out, the slot is skipped, so runs of the same schedule never overlap.
12. [app/scheduler/jobs.py](app/scheduler/jobs.py) → `_run_locked()`:
    * `manager.get(schedule_id)`: if the schedule is missing or not `ACTIVE` it calls `unregister` and stops. If `has_ended` it calls `mark_completed`.
    * It loads the owner with `users.get(schedule.user_id)` (an unknown user pauses the schedule) and builds the owner's `UserContext`. For a branded schedule, `BrandStore.context(ctx, brand)` adds the brand; a deleted brand pauses the schedule.
    * It runs `_run_as_owner()` inside `with as_user(ctx)`.
13. [app/scheduler/jobs.py](app/scheduler/jobs.py) → `_run_as_owner()`: `alternate_run(prefs, execution_count)` (with `media_mix="alternate"`, video on even runs and image on odd runs). It builds a new `PostRequest` from the schedule (no `require_approval`, so it publishes on its own) and a `WorkflowTrigger(execution_type=SCHEDULED, schedule_id, slot_id, source_execution_id, original_topic=schedule.original_topic, scheduled_time=now)`.
    ```python
    log.info("Schedule %s slot %s triggering execution %s", schedule_id, slot_id, trigger.execution_id)
    record = await self.orchestrator.execute(trigger)
    await self.manager.record_execution(schedule_id, slot_id, record)
    return record
    ```
14. [app/agents/orchestrator.py](app/agents/orchestrator.py) → `execute()` → `_run()`, the Flow 1 workflow, with one difference in `_analyse()`: for `SCHEDULED` runs **the topic is always `trigger.original_topic`** and research is always on. A website is re-read on every run, and a read failure only adds a warning. Topic selection passes `is_recurring=True`. `reserve_angle()` and `check_duplicate()` compare against the whole shared history for that topic, so each run gets a new angle and new content. The approval gate is skipped for `SCHEDULED`.
15. [app/scheduler/schedule_manager.py](app/scheduler/schedule_manager.py) → `record_execution()`: `_mutate()` sets `last_execution = LastExecution(execution_id, slot_id, status, at)` and `execution_count += 1`. If the schedule has ended, or has no upcoming run and has an end date, it calls `mark_completed()` → `unregister()`. The `ExecutionRecord` itself (with `schedule_id` and `slot_id`) is already in history.
16. **Schedules page**: [app/web/app.js](app/web/app.js) `loadSchedules()` → `GET /api/schedules` → [app/api/schedules.py](app/api/schedules.py) `list_schedules()` → `ScheduleManager.list()` → `[ScheduleView]`, drawn by `scheduleItem()`. Its buttons:
    * **Pause** → `POST /api/schedules/{id}/pause` → `pause_schedule()` → `ScheduleManager.pause()`: `_mutate` ACTIVE→PAUSED, then `unregister()` (`SchedulerService.jobs_with_prefix` + `remove_job`).
    * **Resume** → `POST /api/schedules/{id}/resume` → `resume_schedule()` → `ScheduleManager.resume()`: PAUSED→ACTIVE (refused if the end has passed), then `register()`.
    * **Delete** → `DELETE /api/schedules/{id}` → `delete_schedule()` → `ScheduleManager.delete()`: status `DELETED` (the record is kept for audit), then `unregister()`. Responds 204.
    * **View posts** → the Posts page filtered by `schedule_id` (`GET /api/posts?schedule_id=…`). The API also has `GET /api/schedules/{id}/executions` → `schedule_executions()` → `ScheduleManager.executions()` → `history.list(schedule_id=…)`, and `/upcoming` → `upcoming_runs()`.

---

### Flow 4 — Feed

**What happens and why.** On the Feed the user picks a brand, the media (image / video / both / text), platforms and one or more posting times. `PostingAgent.generate` registers one `AGENT` draft per time right away (so cards appear at once), rotating through the brand's content pillars, and then makes them **one at a time** in a background task. Every draft has `require_approval=True`, so it stops at `AWAITING_APPROVAL` with `feed_state=NEW`. The user edits or regenerates it (Flow 2), then does one of three things. **Schedule** marks it `KEPT` with `planned_for`. **Post now** publishes immediately. **Skip** discards it. A system job runs every 60 seconds in the scheduler-owning process, finds `KEPT` drafts that are due, and publishes them with `publish_approved`. A "repeat" choice is stored as `pending_schedule` and turned into a real schedule after publication through the `after_publish` hook (`ScheduleManager.start_pending`).

```
app/web/app.js generatePosts() ── POST /api/agent/generate (GenerateRequest) ─► app/api/agent.py generate()
                                                                                 └─► scheduler/posting_agent.PostingAgent.generate(user, body)
       brands.get() · media_preferences() · PostRequest(require_approval=True) · WorkflowTrigger(AGENT, planned_for)
       orchestrator.register(t) for each   → brands.advance_pillars()   → run_task(_make_all(ctx, triggers))
                                                                               └─► orchestrator.execute(trigger) one by one (Flow 1, stops at approval gate)
app/web/app.js loadFeed() ── every 4 s while making ── GET /api/agent/status, GET /api/agent/feed ─► PostingAgent.feed()
draftCard():
  edit / regenerate ─────────────► Flow 2 (api/agent.py edit_text / regenerate_text / regenerate_image)
  Schedule (once)  {when} ───────► POST /api/agent/feed/{id}/schedule ─► api/agent.schedule() ─► PostingAgent.schedule(id, when)
  Schedule (repeat){when,repeat,end}──────────────────────────────────► ScheduleConfigInput → resolve_window → ScheduleManager.pending()
                                                                          ├─ starts_now → PostingAgent.post_now(id, repeat)
                                                                          └─ later      → PostingAgent.schedule(id, start, repeat)
  Post now ──────────────────────► POST /api/agent/feed/{id}/post-now ─► PostingAgent.post_now(id)
                                                                          └─► orchestrator.publish_approved() ─► _published()
                                                                                └─► after_publish = ScheduleManager.start_pending()
  Skip ──────────────────────────► POST /api/agent/feed/{id}/skip ─────► PostingAgent.skip() ─► orchestrator.discard()
every 60 s (SchedulerService.add_interval_job "system_posting_agent")
  PostingAgent.tick() ─► _publish_due(now) ─► as_user(brand ctx) ─► orchestrator.publish_approved() ─► _published()
Queue page: loadQueue() ─ GET /api/agent/queue?days=7 ─► api/agent.queue() ─► PostingAgent.queued() + ScheduleManager.list/upcoming_runs
            "Post now"  ─ POST /api/agent/queue/{id}/post-now ─► PostingAgent.post_now()
            "Back to feed" POST /api/agent/queue/{id}/unqueue ─► PostingAgent.unqueue()
```

**Hops**

1. [app/web/app.js](app/web/app.js) → `generatePosts()`: checks the brand, platforms and future times, then sends `POST /api/agent/generate` with JSON `{brand_id, media, video_seconds, platforms, post_times[], video_style, video_voice, video_sfx}` (a `GenerateRequest` in [app/schemas/brand_schema.py](app/schemas/brand_schema.py)). It then calls `loadFeed()`.
2. [app/api/agent.py](app/api/agent.py) → `generate()`: `get_current_user` sets the user and brand context and `rate_limit` applies. It calls `_agent(container).generate(user, body)`, and an `AgentError` becomes 409. It returns the registered `ExecutionRecord`s with **202**.
3. [app/scheduler/posting_agent.py](app/scheduler/posting_agent.py) → `PostingAgent.generate()`:
   * It validates the brand, "text + Instagram", whether video is available, and that every time is at least 1 minute ahead. It refuses if this brand is already being made (`is_making`).
   * `media_preferences()` builds the `ContentPreferences` (promotional, plus the image/video settings).
   * For each time it builds a `PostRequest(topic=f"{brand.name}: {pillar}", require_approval=True)` and a `WorkflowTrigger(AGENT, planned_for=when)`.
   * Under `as_user(ctx)` it calls `orchestrator.register()` for each trigger (feed_state `NEW`). Then `brands.advance_pillars()` and `run_task(self._make_all(ctx, triggers))`.
   ```python
   for i, when in enumerate(times):
       pillar = pillars[(brand.pillar_cursor + i) % len(pillars)]
       request = PostRequest(topic=f"{brand.name}: {pillar}"[:300], platforms=list(body.platforms),
                             preferences=prefs, require_approval=True)
       triggers.append(WorkflowTrigger(execution_id=new_execution_id(), execution_type=ExecutionType.AGENT,
                                       request=request, planned_for=when))
   ```
4. [app/scheduler/posting_agent.py](app/scheduler/posting_agent.py) → `_make_all()`: under `as_user(ctx)` it calls `await self.orchestrator.execute(trigger)` for each trigger in turn (one at a time, to go easy on LLM, image and Composio limits). Each run is Flow 1 and stops at the approval gate, because `require_approval` is set and the type is `AGENT`. Inside, `_brand()` loads the brand, and captions get the brand's website link through `_brand_link()`. When all are done the brand key is removed from `_making`.
5. [app/web/app.js](app/web/app.js) → `loadFeed()`: `GET /api/agent/status` (`agent_status()` → `AgentStatus`) and `GET /api/agent/feed` (`get_feed()` → `PostingAgent.feed()`: `AGENT` records with `feed_state=NEW` and status PENDING / RUNNING / AWAITING_APPROVAL, sorted by `planned_for`). It re-polls every 4 s while drafts are being made. `draftCard(r)` shows a "Writing…" spinner until `AWAITING_APPROVAL`.
6. **Edit text / regenerate**: see Flow 2, hops 8–10.
7. **Schedule**: [app/web/app.js](app/web/app.js) `draftCard()` → `send(false, …)` first calls `saveEdits()`. Then it sends `POST /api/agent/feed/{id}/schedule` with `{when}` (once) or `{when, end, repeat}` (repeat; `when=null` for "Post now and repeat"). The body is a `ScheduleDraftRequest`.
8. [app/api/agent.py](app/api/agent.py) → `schedule()`: for "once", a naive `when` is treated as India time and it calls `PostingAgent.schedule(id, when)`. For "repeat" it builds `ScheduleConfigInput(frequency=Frequency(body.repeat), start_date=body.when, end_date=body.end)`, then `resolve_window()` (422 on a bad start or end) and `ScheduleManager.pending(config, window)`. After that it either posts now with the repeat, or schedules the draft for the window's start.
   ```python
   config = ScheduleConfigInput(frequency=Frequency(body.repeat), start_date=body.when, end_date=body.end)
   try:
       window = container.schedules.resolve_window(config)  # checks start/end before anything is posted
   except ScheduleValidationError as exc:
       raise HTTPException(HTTP_422, str(exc).replace("start_date", "Start").replace("end_date", "End")) from exc
   repeat = container.schedules.pending(config, window)
   if container.schedules.starts_now(window[0]):
       return await agent.post_now(execution_id, repeat=repeat)
   return await agent.schedule(execution_id, window[0], repeat=repeat)
   ```
9. [app/scheduler/posting_agent.py](app/scheduler/posting_agent.py) → `PostingAgent.schedule(execution_id, when, repeat)`: `_agent_post()` makes sure it is an `AGENT` post, and the time must be at least 1 minute ahead. A `history.update` then requires `AWAITING_APPROVAL` and sets `feed_state=KEPT`, `planned_for=when` and `pending_schedule=repeat`. Nothing is published yet; the draft now shows in the Queue.
10. **Post now**: `POST /api/agent/feed/{id}/post-now` → [app/api/agent.py](app/api/agent.py) `post_now()` → [app/scheduler/posting_agent.py](app/scheduler/posting_agent.py) `PostingAgent.post_now(id, repeat=None)`. It sets `feed_state=KEPT` (and `pending_schedule` when a repeat is given), then `orchestrator.publish_approved(id)` (Flow 2 hop 4), then `_published(record)`.
11. [app/scheduler/posting_agent.py](app/scheduler/posting_agent.py) → `_published(record)`: if `record.pending_schedule` is set, it calls `self.after_publish(record)`. That hook is wired in [app/dependencies.py](app/dependencies.py) `build_container()` as `after_publish=schedules.start_pending`, so it continues into Flow 3 hops 6–10 with `source_execution_id` = this draft (an `AGENT` source is allowed). A schedule error is logged but does not hide the fact that the post went out.
    ```python
    if record.pending_schedule and self.after_publish is not None:
        try:
            await self.after_publish(record)
        except Exception:  # the post is out; a schedule problem must not hide that
            log.exception("Post %s was published but its repeating schedule could not be started", record.execution_id)
        return await self.history.require(record.execution_id)
    return record
    ```
12. **Skip**: `POST /api/agent/feed/{id}/skip` → [app/api/agent.py](app/api/agent.py) `skip()` → `PostingAgent.skip()` → `orchestrator.discard()` (CANCELLED, `pending_schedule=None`), then `history.update` sets `feed_state=SKIPPED`.
13. **The every-60-second tick**: [app/dependencies.py](app/dependencies.py) `AppContainer.startup()` registers it only in the scheduler-owning process: `self.scheduler.add_interval_job("system_posting_agent", self.posting_agent.tick, 60, "posting agent")` → [app/scheduler/scheduler.py](app/scheduler/scheduler.py) `add_interval_job()` (`IntervalTrigger(seconds=60)`).
14. [app/scheduler/posting_agent.py](app/scheduler/posting_agent.py) → `tick()` → `_publish_due(now)`: reads **raw** history (`history.storage.list(Collection.HISTORY)`, so it sees every user's records) and picks `AGENT` + `KEPT` + `AWAITING_APPROVAL` records whose `planned_for <= now`. For each one it rebuilds the owner and brand context with `brand_context(user_id, brand_id)` and, under `as_user(ctx)`, calls `orchestrator.publish_approved()` → `_published()`. If a draft was already posted (e.g. by a click a moment ago), the atomic claim raises `ApprovalError`, which is only logged.
    ```python
    for user_id, brand_id, execution_id in due:
        ctx = await self.brand_context(user_id, brand_id)
        if ctx is None:
            log.warning("Scheduled post %s: its user or brand no longer exists", execution_id)
            continue
        with as_user(ctx):
            try:
                log.info("Publishing scheduled feed post %s", execution_id)
                await self._published(await self.orchestrator.publish_approved(execution_id))
    ```
15. **Queue page**: [app/web/app.js](app/web/app.js) `loadQueue()` → `GET /api/agent/queue?days=7` → [app/api/agent.py](app/api/agent.py) `queue()`. It merges `PostingAgent.queued()` (`AGENT` + `KEPT` + waiting) into `QueueItem(kind="agent")` with each one's `planned_for`, and for every schedule from `ScheduleManager.list()` adds its `upcoming_runs()` as `QueueItem(kind="schedule")`, then sorts by time. `queueRow()` buttons:
    * **Post now** → `POST /api/agent/queue/{id}/post-now` → `queue_post_now()` → `PostingAgent.post_now(id)`. With no new `repeat`, an earlier `pending_schedule` is kept.
    * **Back to feed** → `POST /api/agent/queue/{id}/unqueue` → `unqueue()` → `PostingAgent.unqueue()`: only a `KEPT` + `AWAITING_APPROVAL` draft can go back. It sets `feed_state=NEW` and `pending_schedule=None`.
    * Schedule rows just link to `#schedules` (Flow 3, hop 16).

---

### Flow 5 — Restart recovery

**What happens and why.** If the process stops in the middle of a run, records can be left `RUNNING`/`PENDING`, publishes can be left `PENDING`, and the in-memory APScheduler jobs are gone. On startup the app first marks those records as failed, and marks pending publishes as needing manual verification so nothing is blindly re-posted. If this process wins the scheduler lock, it then rebuilds every job from `schedules.json` and keeps them in sync every 30 seconds. Feed drafts that were `KEPT` need no recovery: they live in history and the restored 60-second tick publishes them when due.

```
app/main.py lifespan() ─► app/dependencies.AppContainer.startup(start_scheduler=settings.scheduler_enabled)
   storage.initialize()            (json_storage: create files / recover corrupt ones from .bak)
   users.ensure_owner()
   history.mark_interrupted()      (storage/history_manager)
   if scheduler.start():           (scheduler/scheduler: FileLock scheduler.owner.lock, timeout=0)
       schedules.reconcile()       (scheduler/schedule_manager) ─► register()/unregister()/mark_completed()
       scheduler.add_reconcile_job(schedules.reconcile)          every 30 s
       scheduler.add_interval_job("system_posting_agent", posting_agent.tick, 60)
```

**Hops**

1. [app/main.py](app/main.py) → `lifespan()` → [app/dependencies.py](app/dependencies.py) `AppContainer.startup(start_scheduler=settings.scheduler_enabled)` (the standalone scheduler process calls `startup(start_scheduler=True)` from `run_standalone()`).
   ```python
   await self.storage.initialize()
   await self.users.ensure_owner()
   await self.history.mark_interrupted()
   # Connected accounts are discovered from Composio on demand; nothing to load here.
   if start_scheduler and self.scheduler.start():
       await self.schedules.reconcile()  # restore saved schedules after restart
       self.scheduler.add_reconcile_job(self.schedules.reconcile)
   ```
2. [app/storage/json_storage.py](app/storage/json_storage.py) → `initialize()`: creates any missing collection file. A file that won't parse goes through `_recover_sync()`: it is copied to `*.corrupt-<time>`, restored from `.bak` if that is readable, or started empty.
3. [app/storage/history_manager.py](app/storage/history_manager.py) → `mark_interrupted()`, one locked `mutate` over `history.json`:
   * `video_status == "RUNNING"` (a cut-off "Generate video" run) → `FAILED` + warning.
   * Status `RUNNING`/`PENDING` → `FAILED`, with "Execution interrupted by application restart", running steps set to `FAILED` and `finished_at` set.
   * Any `DestinationResult` still `PENDING` → `FAILED` with `needs_verification=True`. `PublishingService._publish_one` later refuses to re-publish a key whose prior result is `PUBLISHED` or `needs_verification`.

   `AWAITING_APPROVAL` drafts (Create review, Feed `NEW`/`KEPT`) are **not** touched; they survive restarts.
   ```python
   record = ExecutionRecord.model_validate(raw)
   record.status = ExecutionStatus.FAILED
   record.errors.append("Execution interrupted by application restart")
   for step, state in record.steps.items():
       if state == StepStatus.RUNNING:
           record.steps[step] = StepStatus.FAILED
   for dest in record.destination_results:
       if dest.status == PublishStatus.PENDING:
           dest.status = PublishStatus.FAILED
           dest.needs_verification = True
   ```
4. [app/scheduler/scheduler.py](app/scheduler/scheduler.py) → `SchedulerService.start()`: tries `FileLock("scheduler.owner.lock").acquire(timeout=0)`. If another process holds it, it logs a warning and returns `False`, and this process runs no schedules (its `register()`/`reconcile()` calls do nothing). Otherwise it starts the `AsyncIOScheduler`.
5. [app/scheduler/schedule_manager.py](app/scheduler/schedule_manager.py) → `reconcile()`: reads every `ScheduleRecord` from storage.
   * An `ACTIVE` schedule whose end has passed → `mark_completed()`.
   * A non-active schedule that still has jobs → `unregister()`.
   * An active schedule whose job ids don't equal `{social_post_<id>_<slot>}`, or whose job names don't match `"<id>@<updated_at>"`, → `register()`. This also picks up edits made in another process (e.g. the API process saved a schedule while a separate scheduler process owns the jobs).
   * Any `social_post_*` job with no matching active schedule is removed.

   It returns the number of changes.
   ```python
   expected_ids = {job_id(schedule.schedule_id, s.slot_id) for s in schedule.slots}
   current_ok = {j.id for j in jobs} == expected_ids and all(j.name == self._job_name(schedule) for j in jobs)
   if not current_ok:
       self.register(schedule)
       changed += 1
   ```
6. [app/scheduler/scheduler.py](app/scheduler/scheduler.py) → `add_reconcile_job(self.schedules.reconcile)` (job id `system_reconcile_schedules`, every 30 s) and `add_interval_job("system_posting_agent", posting_agent.tick, 60, …)`. APScheduler's `coalesce=True` and `misfire_grace_time` decide whether a run missed during downtime fires once on restart or is skipped. `_on_event` records `EXECUTED`/`ERROR`/`MISSED`/`SKIPPED_OVERLAP` per job in `job_status`.

---

## Part 3 — Images, video and publishing

Every link below is relative to the `social_media_agent` folder. Each function name was checked against the source. Code excerpts are copied exactly from the files they name.

---

### Flow 1 — Image generation

When a post needs a picture, the orchestrator's `image` step calls the Image Generator Agent. If the user uploaded an image it is reused as-is and never replaced silently. Otherwise a text LLM plans the poster: the concept, the scene and the short texts. Numbers and brand names the post does not support are removed from those texts. The OpenAI image API then draws the final prompt. A vision pass reads the words back from the image and regenerates it once if a word is misspelled. Finally the brand's real logo is pasted into the calmest corner and the file is saved to `generated_images/`. Two rules apply throughout: the image never invents facts, and a failure is never reported as "generated".

```
orchestrator.py  _run()  ── async with _step(record, "image")
   │  ImageInput(topic, angle, content, image_mode, image_style, headline, offer,
   │             brand_name/brand_color/logo_urls, uploaded_image, user_request)
   ▼
image_generator.py  ImageGeneratorAgent.run()
   ├─ uploaded? ──► _reuse_upload() ── file_handler.safe_join + media_handler.inspect_image_bytes ──► ImageResult(UPLOADED_REUSED)
   ├─ SocialAgent.ask()  (agents/base.py) ── retry_async ── _ask_once ── agno Agent.arun ──► ImagePrompt
   │      prompt = PLANNER_RULES + POSTER_OUTPUT + FACT_RULES + context + post
   ├─ drop_brand_mentions() ─ ground_texts() ─ image_texts()          (word checks)
   ├─ website_tools.fetch_logo(logo_urls) ── media_handler.safe_download   (logo first)
   ├─ final_image_prompt(design + DESIGN_RULES + canvas_rule + logo_space + exact texts)
   ├─ retry_async(provider.generate) ──► image_tools.OpenAIImageProvider.generate()
   │                                        └─ _request() → AsyncOpenAI.images.generate
   │                                        └─ (size error) closest_size → fit_to_size
   ├─ _check_spelling() ── _text_problems() ── _read_text() ── _transcribe() (vision LLM, temp 0)
   │        └─ problems? one regenerate with a "TEXT IS CRITICAL" prompt, keep the better image
   ├─ media_handler.add_logo(raw, logo, preferred=corner)
   └─ image_tools.store_generated_image() ── media_handler.save_image_bytes ──► generated_images/gen_*.png
   ▼
ImageResult(GENERATED, path, mime, size, prompt, alt_text, concept, warnings)
   ▼
orchestrator.py  record.image_status / image_path / image_concept / warnings
```

1. [app/agents/orchestrator.py](app/agents/orchestrator.py) → `OrchestratorAgent._run()`: inside `async with self._step(record, "image")` it builds an `ImageInput`. The brand fields come from the website page (`page.name`, `page.theme_color`, `page.logo_urls`) or, if there is none, from the saved `BrandProfile`. `user_request` joins the user's topic, text and script, so their own words steer the picture first.
   ```python
   image = await self.image_generator.run(
       ImageInput(
           original_topic=topic,
           angle=angle,
           content=record.generated_content or "",
           image_mode=req.preferences.image_mode,
           image_style=req.preferences.image_style,
           # What the user actually asked for (their topic, notes or script) steers the image first.
           user_request="\n".join(part for part in (req.topic, req.text, req.script) if part) or None,
   ```
2. [app/agents/image_generator.py](app/agents/image_generator.py) → `ImageGeneratorAgent.run()`: a mode gate.
   - `ImageMode.NONE` returns `SKIPPED`.
   - An uploaded file with mode `AUTO` or `REUSE_UPLOADED` goes to `_reuse_upload()`. That function resolves the file with `safe_join(settings.upload_dir, …)` and checks it with `inspect_image_bytes`, which sniffs the content (JPEG/PNG/WEBP only). It returns `ImageResult(status=UPLOADED_REUSED)`.
   - If no `ImageProvider` is configured, the result is `FAILED` in mode `GENERATE` and `SKIPPED` otherwise.
3. [app/agents/image_generator.py](app/agents/image_generator.py) → planning through `self.ask(...)`. For the `poster` style the rules are `PLANNER_RULES` (an art-director brief: context, three concepts then pick one, specifics, tone, limitations, text fields), then `POSTER_OUTPUT` and `FACT_RULES`. The `illustration` style gets only `ILLUSTRATION_OUTPUT` and `FACT_RULES`. The agent's `temperature = 1.0` makes the concepts more varied.
   ```python
   rules = [*(PLANNER_RULES if poster else []), POSTER_OUTPUT if poster else ILLUSTRATION_OUTPUT, *FACT_RULES]
   ...
   prompt: ImagePrompt = await self.ask(
       "Rules:\n" + "\n".join(rules) + "\n\n" + "\n".join(c for c in context if c)
       + f"\nPost:\n{data.content[:1500]}"
   )
   ```
4. [app/agents/base.py](app/agents/base.py) → `SocialAgent.ask()` → `retry_async(self._ask_once, self.policy)` → `_ask_once()`.
   - If a test `runner` is injected, `_ask_once()` uses it. Otherwise it calls the lazily built Agno `Agent` (`agno_agent` property, with a per-agent temperature copy of the model) through `arun(prompt, output_schema=schema, images=…)`.
   - `record_usage()` counts the tokens.
   - A run with status error raises `TransientError`.
   - `coerce_output()` validates the reply into `ImagePrompt` (prompt, alt_text, headline, subheadline, key_points, call_to_action, concept). A mismatch raises `AgentOutputError`, a `TransientError`, so the call is retried.
5. [app/agents/image_generator.py](app/agents/image_generator.py) → word checks:
   - `drop_brand_mentions()` clears the CTA, subheadline and key points that name the brand (the real logo is added later).
   - `ground_texts()` drops every text whose numbers are not in the post. `grounded()` uses the `_NUMBER` regex. If the headline fails, it falls back to the post's headline.
   - `image_texts()` builds the exact `(label, text)` list: Headline, Subheadline, Feature title/description through `split_feature()`, Offer if it is 8 words or fewer, and CTA if it is 4 words or fewer.
6. [app/tools/website_tools.py](app/tools/website_tools.py) → `fetch_logo(candidates)`. This runs only for posters with `logo_urls`. The URLs were collected earlier by `parse_html()`: only the site's own logo, meaning header/nav images or files whose name contains both "logo" and the brand, with no SVG and no co-branded images. It downloads each candidate through `media_handler.safe_download`, which re-checks SSRF on every redirect hop and caps the size at 2 MB. It skips tiny favicons and returns the first usable `PIL.Image` in RGBA, or `None`. If a logo exists, a random corner from `CORNERS` is reserved.
7. [app/agents/image_generator.py](app/agents/image_generator.py) → `final_image_prompt()`: the planned `design.prompt`, then `DESIGN_RULES` (posters only), then `canvas_rule(settings.image_size)`, the brand colour and `logo_space(corner)`. For posters it ends with "Show ONLY the text below…" plus each quoted text. Illustrations end with "The image contains no text…".
   ```python
   lines = [design.prompt.strip(), *(DESIGN_RULES if with_text else [])]
   if canvas:
       lines.append(canvas)
   if brand_color:
       lines.append(f"Brand colour: {brand_color}.")
   if logo_corner:
       lines.append(logo_space(logo_corner))
   if with_text and texts:
       lines.append("Show ONLY the text below, spelled exactly as written, and no other words or letters:")
       lines += [f'- {label}: "{text}"' for label, text in texts]
   ```
8. [app/tools/image_tools.py](app/tools/image_tools.py) → `OpenAIImageProvider.generate(prompt)` is called through `retry_async(..., label="image generation")`. The provider is built once by `build_image_provider(settings)` in [app/dependencies.py](app/dependencies.py).
   - `_request()` calls `AsyncOpenAI.images.generate(model, prompt, size, n=1[, quality])`.
   - It maps SDK errors: `AuthenticationError` becomes `AuthError`; `PermissionDenied`/`NotFound` become `PermanentError`; `RateLimit`/`APIConnection`/`InternalServer` become `TransientError`, so they are retried.
   - On a `BadRequestError` about the size, `supported_sizes()` and `closest_size()` pick an accepted size (remembered in `_fallback_size`). `fit_to_size()` later pads the result back to `IMAGE_SIZE` with a blurred background.
   - The image comes back as base64 (`b64_json`) or is downloaded with `safe_download(url)`. The method returns raw bytes.
9. [app/agents/image_generator.py](app/agents/image_generator.py) → `_check_spelling()`. This runs only when the image has texts, `settings.image_text_check` is on and an LLM is available.
   - `_text_problems()` calls `_read_text()`. That function saves a downscaled JPEG `check_<uuid>.jpg` in `generated_images/` and deletes it in `finally`.
   - `_read_text()` calls `_transcribe()`, a separate Agno `Agent` at temperature 0 with schema `ImageTextRead` and the prompt `READ_TEXT_PROMPT`.
   - `spelling_errors()` finds near misses of approved words with `difflib`, cutoff 0.75. `extra_words()` finds unrequested text, which counts only when there are 2 or more such words (`MIN_EXTRA_WORDS`).
   - If there are problems, the image is regenerated once with a `TEXT IS CRITICAL` suffix. The version with the lower score is kept, and any remaining problems become `warnings`.
   ```python
   retried = await retry_async(lambda: self.provider.generate(retry_prompt), self.policy, label="image generation")
   try:
       retry_errors, retry_extras = await self._text_problems(retried, expected)
   except Exception:
       retry_errors, retry_extras = errors, extras
   if score(retry_errors, retry_extras) <= score(errors, extras):
       raw, errors, extras = retried, retry_errors, retry_extras
   ```
10. [app/utils/media_handler.py](app/utils/media_handler.py) → `add_logo(image_bytes, logo, preferred=corner)`.
    - Shrinks the logo to at most 15% of the width and 8% of the height (`LOGO_MAX`).
    - Scores each corner with `_busyness()` (edges plus contrast) and keeps the preferred corner unless it is clearly busier than the calmest one.
    - Draws a white rounded plate, alpha-composites the logo on it and returns PNG bytes.
    - A failure here only logs a warning; the image is kept.
11. [app/tools/image_tools.py](app/tools/image_tools.py) → `store_generated_image(raw, settings.generated_images_dir)` calls `media_handler.save_image_bytes(prefix="gen_")`. That validates the bytes again (`inspect_image_bytes`), then writes `generated_images/gen_<unique>.<ext>` through `safe_join` and `unique_filename`. It returns `(Path, ImageInfo)`.
12. [app/agents/image_generator.py](app/agents/image_generator.py) → returns `ImageResult(status=GENERATED, path=to_project_relative(path), mime_type, width, height, size_bytes, prompt=final_prompt, alt_text, concept, warnings)`. Any exception in steps 3–11 becomes `ImageResult(status=FAILED, error="Image generation failed: …")`. It is never reported as generated.
13. [app/agents/orchestrator.py](app/agents/orchestrator.py) → back in `_run()`: copies `status`, `path`, `concept` and `warnings` onto the `ExecutionRecord`.
    - `FAILED` marks the step FAILED. It raises `WorkflowError` (a `PermanentError`) unless `preferences.allow_post_without_image`.
    - `SKIPPED` marks the step SKIPPED.
    - The `ImageResult` object itself is passed on to `PostFormatterAgent.run(FormatInput(image=image, …))`, which puts `image_path` into each platform payload.
    - The same agent is reused by `regenerate_image()` for the draft-edit button.

---

### Flow 2 — Video generation

A video is optional and is never allowed to fail the post. There are two ways to start one. In the pipeline, the `video` step runs if `preferences.video_mode == "generate"`. For a finished post, the user clicks **Generate video**, which claims the post atomically and then runs the same agent in a background task.

The Video Generator Agent works through these steps:
1. Checks that a voice is available.
2. Collects the brand look and real screenshots of the product site.
3. Has OpenAI write the narration, which is recorded with Gemini TTS (or the free edge-tts voice).
4. Scaffolds a GSAP film project.
5. Hands the project to a sandboxed **Claude Code** session. Claude writes `film_<aspect>.html`, previews it and renders it through four in-process MCP tools.

The MP4 is then copied to `generated_videos/` and its fields are written onto the post record.

```
(A) pipeline                                   (B) button
orchestrator._run()                            app/web/app.js  fillVideoSection() click
  └ async with _step(record,"video")             └ POST /api/posts/{id}/video  {aspect,max_seconds,voice,style,sfx}
      └ _make_video()                                  ▼
          └ _video_input() ─► VideoInput         api/posts.py generate_video()
                                                   ├ orchestrator.start_post_video()  (history.update claim → video_status RUNNING)
                                                   └ container.run_task(orchestrator.finish_post_video(...))
                                                         └ _video_input() ─► VideoInput
                     ▼                                         ▼
             video_generator.py  VideoGeneratorAgent.run(VideoInput)
               ├ tts.check_voice()               gemini ─► else edge (or TTSError → FAILED, no Claude spend)
               ├ FilmProject(...)  (app/video/film_project.py)
               ├ about_brand() / screenshot_urls()
               ├ project.acapture_screens() ─► node renderer/screenshot.mjs ─► film/shots/*.png + {"brand":…}
               ├ build_site_kit()  (not our brand) ─► website_tools.fetch_website + fetch_logo ─► film/logo.png
               ├ project.ascaffold() ─► node <film_skill_dir>/engine/new.mjs film [--font] + icons, logo, sfx, social kit
               ├ prepare_narration()
               │    ├ VideoScriptWriterAgent.run(VideoScriptInput) ─► NarrationScript   (OpenAI via SocialAgent.ask)
               │    └ project.avoiceover() ─► tts.synthesize() ─► film/vo/<id>.wav + film/vo.js  (Gemini → edge fallback)
               ├ options()  ClaudeAgentOptions + create_sdk_mcp_server("film", build_tools())
               │      tools: make_voiceover* | preview_film | render_film | submit_video
               └ claude_code.run_subprocess_safe( wait_for( run_session(prompt, options, state, transcript) ) )
                        └ claude_agent_sdk.query() ─► Claude Code CLI (cwd = video_runs/<id>/film)
                              preview_film ─► FilmProject.sheet()  ─► node renderer/render_film.mjs --stills → stills/sheet.jpg
                              render_film  ─► FilmProject.render() ─► node renderer/render_film.mjs (headless Chrome frames → ffmpeg) → out/video_<aspect>.mp4
                              submit_video ─► probe_seconds() check → state.submitted
               ▼
          shutil.copy2 → generated_videos/<execution_id>_<aspect>.mp4 ─► VideoResult
               ▼
(A) _apply_video(record, video)          (B) finish_post_video: history.update(apply) → _add_usage, _apply_video,
                                              attach video_path to pending_payloads if AWAITING_APPROVAL
```

**Entry point A: the pipeline step**

1. [app/agents/orchestrator.py](app/agents/orchestrator.py) → `_run()` → `async with self._step(record, "video")` → `_make_video(record, trigger)`. If `prefs.video_mode != "generate"` the step is SKIPPED. If no generator is configured it is SKIPPED with a warning. Otherwise it calls `self.video_generator.run(self._video_input(...))`.
2. [app/agents/orchestrator.py](app/agents/orchestrator.py) → `_video_input()` fills in the server defaults (`video_voice`, `video_sfx`, `video_style`) and builds a `VideoInput` (execution_id, topic, angle, content, headline, website_url, call_to_action, aspect, max_seconds, voice, style, sfx). The `micro_loop` style forces a 16x9 loop of at most 12 s with no narration.
   ```python
   if style == "micro_loop":  # F2: one landscape screen that loops; narration would break the loop
       aspect, max_seconds, voice = "16x9", min(max_seconds, 12), "none"
   ```

**Entry point B: the "Generate video" button**

3. [app/web/app.js](app/web/app.js) → `fillVideoSection()`: the button's click handler posts the chosen options. The section then shows "Claude Code is making the video" and `pollVideo()` re-reads `GET /api/posts/{id}` every 5 s until `video_status` is no longer `RUNNING`.
   ```js
   const started = await api(`/api/posts/${encodeURIComponent(id)}/video`, {
     method: "POST", json: { aspect: aspect.value, max_seconds: readDuration($("input", length)), voice: voice.value, style: style.value, sfx: sfxBox.checked },
   });
   ```
4. [app/api/posts.py](app/api/posts.py) → `generate_video()`: validates the body as `VideoRequest` (aspect `16x9|9x16|1x1`, max_seconds 5–60), then answers 202.
   ```python
   record = await container.orchestrator.start_post_video(execution_id)
   container.run_task(
       container.orchestrator.finish_post_video(execution_id, body.aspect, body.max_seconds, body.voice, body.style, body.sfx),
       name=f"video-{execution_id}",
   )
   return ExecutionResponse.from_record(record)
   ```
5. [app/agents/orchestrator.py](app/agents/orchestrator.py) → `start_post_video()`: inside `history.update(execution_id, claim)` (an atomic file-locked mutate) it rejects these cases with `VideoRequestError`, which becomes HTTP 409:
   - video turned off on the server
   - a video already `RUNNING`
   - the post still being written
   - a post with no text

   If none apply, it sets `video_status = RUNNING` and `steps["video"] = RUNNING`. [app/dependencies.py](app/dependencies.py) → `AppContainer.run_task()` wraps the coroutine in an `asyncio.Task`; exceptions are only logged, and the task is cancelled on shutdown.
6. [app/agents/orchestrator.py](app/agents/orchestrator.py) → `finish_post_video()`:
   - Sets `execution_id_var` and a fresh `UsageTracker`, then calls `video_generator.run(...)`. Any crash becomes a FAILED `VideoResult`, so the post is never stuck in RUNNING.
   - In `history.update(apply)` it calls `_add_usage()` (tokens are counted even on failure) and `_apply_video()`.
   - If the post is `AWAITING_APPROVAL`, it sets `video_path` on every payload in `pending_payloads`, so the video goes out on approval. Otherwise it only adds a warning that the video is saved but was not posted.

**Inside VideoGeneratorAgent.run**

7. [app/agents/video_generator.py](app/agents/video_generator.py) → `run(data)`:
   - Returns `SKIPPED` when `VIDEO_ENABLED` is false.
   - If there is a voice, it runs `tts.check_voice` in a thread. A `TTSError` returns `FAILED` with "No Claude credits were spent". A fallback to edge sets a note.
8. [app/video/tts.py](app/video/tts.py) → `check_voice()`: speaks "Ready." with `_speak()` (Gemini `generateContent`, `responseModalities: ["AUDIO"]`, key sent in the `x-goog-api-key` header) and a 5 s wait budget. If that fails it tries `_speak_edge()` (edge-tts) in a temp dir. It returns `"gemini"` or `"edge"`, or raises when neither works.
9. [app/video/film_project.py](app/video/film_project.py) → `FilmProject(settings, execution_id, aspect, style, sfx)` sets the run's folders: `dir = video_runs/<id>`, `film = dir/film`, `out = dir/out`. `ASPECTS` maps 16x9 / 9x16 / 1x1 to pixel sizes. Back in `run()`:
   - `about_brand()` decides whether the configured product (`VIDEO_PRODUCT_NAME`) is the subject (`project.use_brand`).
   - `screenshot_urls()` picks our own `video_screenshot_urls` or the post's website (`post_website()` → `website_tools.find_url`).
10. [app/video/film_project.py](app/video/film_project.py) → `acapture_screens()` → `capture_screens()` → `_run([node, renderer/screenshot.mjs, film/shots, *urls, --max N])`.
    - [renderer/screenshot.mjs](renderer/screenshot.mjs) uses playwright-core with local Chrome/Edge. It dismisses cookie banners, skips bot-check pages and saves `<host>_<n>.png` at 2x while scrolling.
    - It prints one JSON line per shot and one `{"brand": {theme, accent, bg, ink, font}}` line.
    - Python keeps the shots (which become `VideoInput.screenshots`) and stores `project.site_brand`.
    - A failure here only means the film draws the UI itself.
11. [app/agents/video_generator.py](app/agents/video_generator.py) → `build_site_kit()`. This runs only when the post is not about our brand. It calls `fetch_website(url)` and `fetch_logo(page.logo_urls)`, then saves `film/logo.png`. It also picks a non-generic brand font slug (`project.font`) and sets `project.site_kit = {name, url, logo, theme}`.
12. [app/video/film_project.py](app/video/film_project.py) → `ascaffold()` → `scaffold()`:
    - Runs `node <film_skill_dir>/engine/new.mjs <film> [--font <slug>]` (the saas-launch-motion skill's scaffolder, default `~/.claude/skills/saas-launch-motion`). If the brand font fails, it retries with the default font.
    - Renames the template `film.html` to `_example_film.html`.
    - Copies `assets/icons/*.svg` to `film/icons/`, `config/fyndo-logo.png` to `film/logo.png` (only when `use_brand`) and `assets/sfx/*` to `film/sfx/`.
    - For social styles it runs `copy_social_kit()`: kit.css/kit.js and `_example_<clip>.html` from `social_skill_dir/templates/video`.
13. [app/agents/video_generator.py](app/agents/video_generator.py) → `prepare_narration()`. This runs when there is a voice and a `script_writer`, and always before any Claude spend.
    - Calls [app/agents/video_script_writer.py](app/agents/video_script_writer.py) → `VideoScriptWriterAgent.run(VideoScriptInput)`, a `SocialAgent` on the text LLM with schema `NarrationScript`. `speech_budget()` and `line_count()` set the word and line budgets.
    - Then records the lines with `project.avoiceover()`.
    - If the speech is longer than `max_seconds - 1`, it asks for a rewrite (up to 3 attempts) and then drops middle lines. As a last resort it raises the video length instead of handing Claude a limit it cannot meet.
    - Returns `(narration_table, max_seconds)`, which is copied into `VideoInput.narration_table`.
14. [app/video/film_project.py](app/video/film_project.py) → `voiceover()` validates the `id | text` lines and writes `film/vo.txt`. It then calls [app/video/tts.py](app/video/tts.py) → `synthesize()`:
    - Each line goes through `_line()`. On Gemini that is `_speak()` (PCM, with a retry/backoff loop that honours `retryDelay` on 429); on edge it is `_speak_edge()` to MP3. `_to_wav()` then trims the silence with ffmpeg and resamples to 48 kHz.
    - Results are cached by an md5 of provider, text, voice, style and model in `vo/.cache.json`.
    - If Gemini fails on any line, the whole script is spoken again with edge, so one video never mixes two voices.
    - Writes `film/vo/<id>.wav` and `film/vo.js` (`window.VO = {id:{file,dur,text}}`) and returns a duration table ending in `total speech Xs`.
15. [app/agents/video_generator.py](app/agents/video_generator.py) → `options(project, data, state)` builds the Claude Code configuration:
    - `system_prompt` is written to `video_runs/<id>/system_prompt.md` by `_write_prompt()` and passed as a file, because a long Windows command line fails. `system_prompt()` assembles the run steps, Sound (narration/sfx), Rules, Brand (`_brand_parts()`), screenshots (`_screens_section()`) and the skill guides (SKILL.md, style-guide.md / playbook.md).
    - Only the `Read/Write/Edit/Glob` tools are loaded. `permission_mode="dontAsk"` denies everything outside the allow rules, which are limited to `./**`; `lib/**` is write-protected.
    - `cwd` is the `film/` folder. `max_turns` and `max_budget_usd` come from settings (defaults 60 turns, $5).
    - `cli_path` and `buffer_options` come from `claude_code.py`.
    - `setting_sources=[]` stops the user's own Claude settings from loading.
    ```python
    return ClaudeAgentOptions(
        system_prompt={"type": "file", "path": str(self._write_prompt(project, data))},
        model=s.video_model,
        effort=s.video_effort,
        tools=["Read", "Write", "Edit", "Glob"],
        mcp_servers={SERVER: server},
        permission_mode="dontAsk",
        allowed_tools=["Read(./**)", "Write(./**)", "Edit(./**)",
                       *(f"mcp__{SERVER}__{t}" for t in TOOL_NAMES if (data.voice and not data.narration_table) or t != "make_voiceover")],
        disallowed_tools=["Write(./lib/**)", "Edit(./lib/**)"],
        setting_sources=[],
        cwd=str(project.film),
        max_turns=s.video_max_turns,
        max_budget_usd=s.video_max_budget_usd,
        cli_path=cli_path(s),
        **buffer_options(s, ClaudeAgentOptions),
    )
    ```
16. [app/agents/video_generator.py](app/agents/video_generator.py) → `build_tools(project, data, state)` returns the in-process MCP tools, registered on server `"film"` through `create_sdk_mcp_server`:
    - **`make_voiceover`** (`{"script": str}`) is offered only when there is a voice but no pre-recorded `narration_table`. It calls `project.avoiceover()`, which writes `vo/<id>.wav` and `vo.js`, and returns each line's real duration, so Claude can write and re-record the narration itself.
    - **`preview_film`** (optional `times`) calls `project.asheet()`, which runs `render_film.mjs --stills scenes|<times>`, builds a contact sheet and shrinks it with ffmpeg. The tool returns the JPEG as an image block plus the scene list. Claude looks at it to fix layout problems before the costly render.
    - **`render_film`** (`{"music": str}`) increments `state.renders` and calls `project.arender()` for the final MP4 with the music bed. It returns the duration and warns when it is over `max_seconds`.
    - **`submit_video`** (`summary`, `claims_used`, `claims_needing_check`) refuses when the MP4 does not exist or `probe_seconds()` is over the limit. Otherwise it sets `state.submitted`, the summary and the claims, and tells Claude to stop. No tool publishes anything.
17. [app/agents/claude_code.py](app/agents/claude_code.py):
    - `cli_path(settings)` returns `CLAUDE_CODE_CLI_PATH` or the `claude` on PATH, not the SDK's bundled copy.
    - `buffer_options()` raises `max_buffer_size` so a base64 screenshot Read does not overflow the SDK's 1 MB default.
    - `run_subprocess_safe(factory)`: on Windows under a SelectorEventLoop (uvicorn `--reload`) it runs the session on a private `ProactorEventLoop` in a worker thread. If the caller is cancelled it also cancels the inner task.
    ```python
    loop = asyncio.get_running_loop()
    if sys.platform != "win32" or isinstance(loop, getattr(asyncio, "ProactorEventLoop", ())):
        return await factory()
    ```
18. [app/agents/video_generator.py](app/agents/video_generator.py) → `run_session()` streams `claude_agent_sdk.query(prompt=messages(), options=options)`. Streaming input is required for in-process MCP tools.
    - Assistant text and tool calls are logged and appended to `video_runs/<id>/transcript.jsonl`.
    - The final `ResultMessage` sets `state.cost_usd` and records usage through `usage_metrics()`. On an error result it keeps the last message text, for example a usage-limit message.
    - The whole session is wrapped in `asyncio.wait_for(..., timeout=video_timeout_seconds)`, default 2400 s.
19. [app/video/film_project.py](app/video/film_project.py) → `sheet()` and `render()` both call `_run()`. That runs `node renderer/render_film.mjs <film>.html --w W --h H …` in `film/` with a kill timer. Any `[page error]`/`[console]` line, or a non-zero exit, raises `RenderError`, whose tail is sent back to Claude as the tool error. `_RenderProgress` logs the frame progress every 20%. `render()` adds `--fps`, `-o out/video_<aspect>.mp4`, `--audio <music>` (from `_music()`) and `--no-sfx`.
20. [renderer/render_film.mjs](renderer/render_film.mjs):
    - Launches headless Chrome/Edge through playwright-core and loads the film.
    - Rejects a canvas whose size differs from `--w/--h`.
    - Mixes the audio cues (`MG.vo`/`MG.track`) and the music bed into `_mix.wav` with ffmpeg (`amix` plus `loudnorm`), and writes `<out>.cues.json`.
    - Seeks the GSAP timeline frame by frame, screenshots each frame and pipes it into `ffmpeg -f image2pipe … -c:v libx264 … -c:a aac`.
    ```js
    for (let i = 0; i < total; i++) {
      await seek(from + i / rate);
      const buf = await shoot({ quality: preview ? 88 : 96 });
      if (!ff.stdin.write(buf)) await new Promise((r) => ff.stdin.once("drain", r));
      if (i % (rate * 2) === 0) process.stdout.write(`\r  frame ${i}/${total}  ${((Date.now() - t0) / 1000).toFixed(0)}s `);
    }
    ```
21. **`video_runs/<execution_id>/` layout** (from `FilmProject`, `tts` and `run_session`):
    ```
    video_runs/<id>/
      system_prompt.md          prompt file for the CLI
      transcript.jsonl          Claude text, tool calls, final result/cost
      film/                     Claude's cwd
        lib/                    engine runtime from new.mjs (read-only to Claude)
        _example_film.html      skill template (social styles: _example_<clip>.html, kit.css, kit.js)
        film_<aspect>.html      what Claude writes
        icons/  sfx/  shots/    copied icons, sound effects, product screenshots
        logo.png                our logo or the post brand's logo (when available)
        vo.txt  vo.js  vo/<id>.wav  vo/.cache.json
        stills/sheet.jpg, stills/sheet_<aspect>_small.jpg
        _mix.wav                mixed audio of the last render
      out/video_<aspect>.mp4 (+ video_<aspect>.cues.json)
    ```
22. [app/agents/video_generator.py](app/agents/video_generator.py) → end of `run()`. If the session never called `submit_video`, the result is `FAILED` ("Claude Code stopped without a finished video"). Otherwise it copies the MP4 and returns the result:
    ```python
    s.generated_videos_dir.mkdir(parents=True, exist_ok=True)
    final = s.generated_videos_dir / f"{data.execution_id}_{data.aspect}.mp4"
    shutil.copy2(project.video, final)
    return VideoResult(
        status=VideoStatus.GENERATED,
        path=to_project_relative(final),
        aspect=data.aspect,
        duration_seconds=round(await asyncio.to_thread(probe_seconds, final), 2),
        summary=(note + state.summary).strip(),
    ```
    `ImportError` (SDK missing), `asyncio.TimeoutError` and any other exception each become `FAILED` with a readable error and the cost so far.
23. [app/agents/orchestrator.py](app/agents/orchestrator.py) → `_apply_video(record, video)` writes the record fields `video_status`, `video_path`, `video_summary`, `video_claims_needing_check` and `video_cost_usd`. It adds a warning listing the claims to check, sets `steps["video"]` to COMPLETED/FAILED/SKIPPED, and adds `video.error` as a warning. It returns True only for `GENERATED`. In path A the `VideoResult` then goes to `FormatInput(video=video)`, which puts `video_path` into the payloads.

---

### Flow 3 — Publishing

Publishing is deterministic Python; the LLM never decides whether something was published.
- The orchestrator's `publishing` step hands the `FormattedPayloads` to the Poster Agent. That agent calls `PublishingService.publish()` directly.
- The service turns platforms and WhatsApp groups into independent destinations. A post with both an image and a video is split in two. All destinations are published concurrently through one connector per platform, and each result is saved atomically under an idempotency key.
- Each connector reads the live Composio tool schemas, calls `ComposioClient.execute()`, and turns errors into a `PublishOutcome`. The service retries only TRANSIENT outcomes.
- The orchestrator then reloads the stored results and sets COMPLETED, PARTIALLY_COMPLETED or FAILED.

```
orchestrator._run()  (or publish_approved() after the user approves)
   └ _publish(record, payloads, platforms, group_ids)  ── async with _step(record,"publishing")
        └ poster_agent.PosterAgent.run(PosterInput)
             └ poster_tools.PublishingService.publish(execution_id, payloads, platforms, group_ids)
                  ├ build_targets()  ─ rejected/unsupported/skipped → immediate DestinationResult
                  │     ├ single-feed platforms: PublishTarget(...) → split_media()
                  │     └ whatsapp: whatsapp_group_manager.resolve_targets(group_ids) → one target per group
                  ├ _finalize() → history.record_destination()   (atomic JsonStorage.mutate)
                  ├ asyncio.gather(_publish_one(t) for top-level targets)
                  │     ├ history.find_destination(idempotency key) → skip if PUBLISHED / needs_verification
                  │     ├ history.record_destination(PENDING)
                  │     ├ loop: connector.publish(text, image_path, target_id[, video_path | reply_to]) → PublishOutcome
                  │     │        TRANSIENT & attempts < max → sleep(policy.delay_for) → retry
                  │     └ _finalize() → history.record_destination(final)
                  └ replies (X image under the video post) → _publish_one(t, reply_to=parent id)
                          ▼
     connector.publish  (integrations/*_connector.py, contract: base_connector.BaseConnector)
        get_capabilities() ─ client.get_tool(slug) (live schema)
        _account.get()     ─ AccountResolver → client.lookup_account()
        [video] client.file_value/upload_file → execute(upload) → video_wait.wait_until_ready(status)
        client.execute(slug, args, toolkit, connected_account_id, mutating=True)
             ├ _version_kwargs()  (pinned COMPOSIO_TOOLKIT_VERSIONS / auto-discovered version)
             ├ _call() → asyncio.to_thread(sdk.tools.execute)  (semaphore, 429 Retry-After retries)
             └ classify_exception / classify_error_message → TransientError | AuthError | PermanentError | AmbiguousError
        except → outcome_from_error() → PublishOutcome(FAILED, error_kind)
                          ▼
   list[DestinationResult] → orchestrator reloads history → COMPLETED / PARTIALLY_COMPLETED / FAILED
```

1. [app/agents/orchestrator.py](app/agents/orchestrator.py) → `_run()`: after `formatting`, if `require_approval` is set for ONE_TIME or AGENT posts, the record is saved as `AWAITING_APPROVAL` with `pending_payloads` and the run stops there. Otherwise it saves the record and calls `_publish()`. The approval path enters through `publish_approved()`, which atomically claims the post from `AWAITING_APPROVAL` to `RUNNING` (a double click cannot publish twice) and then calls the same `_publish()`.
2. [app/agents/orchestrator.py](app/agents/orchestrator.py) → `_publish()` builds `PosterInput(execution_id, payloads, platforms, whatsapp_group_ids)` and calls `self.poster.run(...)`.
3. [app/agents/poster_agent.py](app/agents/poster_agent.py) → `PosterAgent.run()` passes the call straight to `self.publishing.publish(...)`. Its Agno tools (`connector_capabilities`, `selected_whatsapp_groups`) are read-only and are not used in this path. The `PublishingService` is built once in [app/dependencies.py](app/dependencies.py) `build_container()`, with media dirs `generated_images`, `uploads` and `generated_videos`. `build_connectors()` returns mock or Composio connectors depending on `CONNECTOR_MODE`.
4. [app/tools/poster_tools.py](app/tools/poster_tools.py) → `build_targets()` selects the destinations:
   - A platform in `payloads.rejected` becomes FAILED/PERMANENT.
   - A platform with no connector becomes UNSUPPORTED.
   - LinkedIn, Instagram and X each give one `PublishTarget`. `_resolve_image()` resolves media through `resolve_project_path` inside the media dirs and refuses anything outside them.
   - WhatsApp with no groups becomes SKIPPED. Otherwise [app/integrations/whatsapp_group_manager.py](app/integrations/whatsapp_group_manager.py) → `resolve_targets()` keeps only groups that were discovered, selected and enabled; the rest become SKIPPED with a reason.
   - `split_media()` turns a post with both an image and a video into a video target plus an `<id>:image` target. With `media_mix` `reply` on X, the image target gets `reply_to`. `video_only`/`image_only` keep just one.
5. [app/tools/poster_tools.py](app/tools/poster_tools.py) → `publish()` finalizes the immediate results, then publishes all top-level targets concurrently. Replies go second, because they need the parent's `external_post_id`.
   ```python
   targets, immediate = await self.build_targets(execution_id, payloads, platforms, group_ids)
   for result in immediate:
       await self._finalize(execution_id, result)
   first = [t for t in targets if t.reply_to is None]
   published = list(await asyncio.gather(*(self._publish_one(execution_id, t) for t in first)))
   ```
6. [app/tools/poster_tools.py](app/tools/poster_tools.py) → `_publish_one()` runs the per-destination loop:
   - The idempotency key is `"{execution_id}:{destination_id}"`. `history.find_destination(key)` skips anything already PUBLISHED or flagged `needs_verification`.
   - A PENDING `DestinationResult` is recorded before sending.
   - Video is sent only if the connector's `supports_video` is set; otherwise a warning is added.
   - In the retry loop, PUBLISHED records `external_post_id` and `published_at`. TRANSIENT sleeps `policy.delay_for(attempts)` and retries up to `max_attempts`. AMBIGUOUS sets `needs_verification`. A connector that raises is treated as AMBIGUOUS and is never retried.
   ```python
   if outcome.error_kind == ErrorKind.TRANSIENT and result.attempts < self.policy.max_attempts:
       await asyncio.sleep(self.policy.delay_for(result.attempts))
       continue
   if outcome.error_kind == ErrorKind.AMBIGUOUS:
       result.needs_verification = True
   if outcome.status == PublishStatus.PENDING:  # connectors must not leave PENDING
       result.status = PublishStatus.FAILED
   break
   ```
7. Atomic saving: [app/tools/poster_tools.py](app/tools/poster_tools.py) `_finalize()` → [app/storage/history_manager.py](app/storage/history_manager.py) `record_destination()` → `HistoryManager.update(execution_id, apply)`, which replaces the entry with the same `destination_id`. That calls [app/storage/json_storage.py](app/storage/json_storage.py) → `JsonStorage.mutate()`: a read-modify-write under a `FileLock`, run in a thread, written through a temp file and `os.replace`. Concurrent destinations therefore never overwrite each other's results.
8. [app/integrations/base_connector.py](app/integrations/base_connector.py) → `BaseConnector` is the contract.
   - Abstract methods: `get_capabilities(refresh)` (taken from the live integration, never assumed), `check_status()` and `publish(text, image_path, target_id)`, which must return `PUBLISHED` only on platform confirmation.
   - Shared helpers: `connect()`, `disconnect()` and `_unpin_account()`.
   - `GroupCapableConnector` adds `list_groups()`.
   - The real connectors extend `publish` with `video_path` (and `reply_to` on X) and set `supports_video = True`. Each connector returns a `PublishOutcome` (status, external_post_id, error, error_kind, warnings, raw) and does not raise.
9. [app/integrations/linkedin_connector.py](app/integrations/linkedin_connector.py) → `LinkedInConnector.publish()`.
   - With a video, `_publish_video()` reads the upload, post and status tool schemas and calls `client.file_value()`, which can fall back to `upload_file()` for an `s3key` field. It then runs `execute(LINKEDIN_UPLOAD_VIDEO, mutating=False)`, finds the `urn:li:video:` URN, waits with `wait_until_ready(status)` and finally runs `execute(video post, mutating=True)`.
   - If any preparation step fails, it falls back to `_publish_post()` with a warning.
   - `_publish_post()` checks `get_capabilities()` (author and text fields, plus an `images` field only if `build_file_value` can fill it), gets `_account.get()` and `_resolve_author()` (`LINKEDIN_GET_MY_INFO`, cached per user), then runs `client.execute(post_tool.slug, args, mutating=True)`.
   - `outcome_from_error()` maps `AuthError`, `AmbiguousError` and `TransientError` to the matching `ErrorKind`; anything else is PERMANENT. `_failed()` also resets the cached account on AUTH.
10. [app/integrations/instagram_connector.py](app/integrations/instagram_connector.py) → `InstagramConnector.publish()`. Instagram needs an image or a video.
    - `_resolve_ig_user_id()` looks up the account id.
    - For a video it creates a Reel container (`video_file`, `media_type: REELS`, `mutating=False`, because an unpublished container is invisible). Otherwise it creates an image container (`image_file`).
    - It then calls `INSTAGRAM_POST_IG_USER_MEDIA_PUBLISH` with `creation_id`, `max_wait_seconds` (300 s for Reels) and `mutating=True`.
11. [app/integrations/twitter_connector.py](app/integrations/twitter_connector.py) → `TwitterConnector.publish()`.
    - A reply sets `reply_in_reply_to_tweet_id` or `in_reply_to_tweet_id` when the schema has one.
    - A video goes through `_upload_video()`: `file_value`, then `execute(upload, media_category tweet_video)`, then `wait_until_ready` polling the media status `state`.
    - An image goes through `_upload()`.
    - Finally it runs `execute(publish_text, {"text", "media_media_ids"}, mutating=True)`.
12. [app/integrations/whatsapp_connector.py](app/integrations/whatsapp_connector.py) → `WhatsAppConnector.publish()`. It needs a `target_id`, the group.
    - `get_capabilities()` turns group messaging on only when the send schema's `recipient_type`/`to_type` mentions "group" (`_supports_group_recipient()`). Otherwise the result is UNSUPPORTED.
    - `_connected()` and `_resolve_phone_number_id()` find the sender number: the env pin, then the account fields, then the phone-numbers tool.
    - Media is sent through the send-media tool, using a file field or a `link` built from `PUBLIC_MEDIA_BASE_URL` by `_public_url()`, with `media_type` set to image or video.
    - It finishes with `execute(..., mutating=True)`; `MESSAGE_ID_KEYS` give the external id.
    - [app/integrations/whatsapp_group_manager.py](app/integrations/whatsapp_group_manager.py) owns group discovery (`discover()` → `connector.list_groups()`) and selection, stored per user in `data/whatsapp_groups.json`. On this path only `resolve_targets()` is used.
13. [app/integrations/mock_connector.py](app/integrations/mock_connector.py) → the `_MockBase.publish()` subclasses for LinkedIn, Instagram, X and WhatsApp are used when `CONNECTOR_MODE=mock`. They never contact a platform. `MockBehaviour` can inject AUTH, TRANSIENT (N failures before success) or UNSUPPORTED failures, and success returns `mock-<platform>-<hex>` ids. The Instagram mock requires an image or video, and the WhatsApp mock requires a group and group support.
14. [app/integrations/composio_client.py](app/integrations/composio_client.py) → `ComposioClient.execute()`:
    - `_get_sdk()` creates the SDK lazily: tracking off, auto-upload limited to `_upload_dirs()`, and `toolkit_versions` pins.
    - `_version_kwargs()` uses a pinned `COMPOSIO_TOOLKIT_VERSIONS` entry, or else the concrete version from the inspected schema (`get_tool()` → `ToolSpec.version`), cached per toolkit. `COMPOSIO_ALLOW_LATEST_TOOLKITS` allows "latest"; otherwise a missing version raises `PermanentError`.
    - `_call()` runs the blocking SDK call in a thread under a semaphore (`composio_max_concurrency`). It retries 429s itself, up to 2 times, after Retry-After capped at 10 s.
    - Exceptions are classified: `classify_exception()` uses the class name and HTTP status; `classify_error_message()` uses keyword markers. Timeouts and 5xx on a mutating call become `AmbiguousError`, because the post may already exist.
    ```python
    try:
        response = await asyncio.wait_for(
            self._call(sdk.tools.execute, slug, **kwargs),
            timeout=self.settings.composio_timeout_seconds + 5,
        )
    except (TransientError, PermanentError, AmbiguousError):
        raise
    except Exception as exc:
        raise classify_exception(exc, mutating) from exc
    if not isinstance(response, dict):
        raise PermanentError(f"Unexpected response type from {slug}")
    if not response.get("successful"):
        message = str(response.get("error") or "Composio reported an unsuccessful execution")
        raise classify_error_message(message, mutating)(f"{slug}: {message}")
    ```
    `AccountResolver.get()` caches the connected account per user. It uses the newest ACTIVE account from `lookup_account()`; the env pin is honoured for the owner only.
15. [app/integrations/video_wait.py](app/integrations/video_wait.py) → `wait_until_ready(check, timeout, interval=4.0)` polls the platform's status word.
    - A status in `READY`, or no status at all, returns.
    - A status in `FAILED`, or containing "fail", raises `PermanentError`.
    - Passing the deadline raises `PermanentError` ("still processing").
    - The LinkedIn and X connectors catch this and post the image instead.
16. Results back up the chain: `publish()` returns `immediate + published` as a `list[DestinationResult]` (destination_id, platform, target_id/name, status, external_post_id, error, error_kind, attempts, needs_verification, idempotency_key, published_at, warnings). [app/agents/orchestrator.py](app/agents/orchestrator.py) → `_publish()` reloads them from history, because they were saved concurrently, and sets the final status:
    ```python
    published = [r for r in record.destination_results if r.status == PublishStatus.PUBLISHED]
    if published and len(published) == len(record.destination_results):
        record.status = ExecutionStatus.COMPLETED
    elif published:
        record.status = ExecutionStatus.PARTIALLY_COMPLETED
    else:
        record.status = ExecutionStatus.FAILED
        record.errors.append("No destination confirmed publication")
    ```
    Each destination's warnings and errors are copied onto the record with a `"<destination_id>: "` prefix. Then `finished_at` is set, `_apply_usage()` runs and `history.save()` stores the record.

---

### Flow 4 — Logging and errors across all flows

Every log line passes through one redacting filter and carries the current execution id, so a post can be followed across agents, background tasks and the Claude Code thread. Errors fall into four retry classes: Transient, Permanent, Auth and Ambiguous. Those classes decide whether a call is retried and, at the API edge, which HTTP status the user gets. Inside a workflow, exceptions do not become HTTP errors. They are written onto the `ExecutionRecord` as FAILED or PARTIALLY_COMPLETED.

```
create_app() ─ setup_logging(level, logs/)            any module: log = get_logger(__name__)
                 ├ StreamHandler (console)                       │
                 ├ RotatingFileHandler logs/app.log   (DEBUG)    ├ RedactingFilter.filter():
                 └ RotatingFileHandler logs/errors.log (ERROR)   │    record.execution_id = execution_id_var.get()
                                                                 │    redact(message)
orchestrator.execute() / finish_post_video() / publish_approved()
   └ execution_id_var.set(id) … reset(token)      (contextvar → also copied into run_subprocess_safe's thread task)

call sites ─► retry_async(fn, RetryPolicy, label)  (base.ask, image generate, website fetch)
              PublishingService._publish_one loop (ErrorKind.TRANSIENT only)
              ComposioClient._call (429 Retry-After)      tts._speak (429/5xx backoff)

exception escaping a route ─► main.register_exception_handlers()
   ExecutionNotFound/ScheduleNotFound/TopicNotFound/UnknownGroup → 404
   ApprovalError (incl. VideoRequestError) → 409   ScheduleValidationError → 422
   UnsupportedOperationError → 501   AuthError → 502   PermanentError → 400
   TransientError → 503   NoUserContextError → 401   Exception → 500
```

1. [app/main.py](app/main.py) → `create_app()` calls `settings.ensure_directories()` and then `setup_logging(settings.log_level, settings.log_dir)` once (guarded by `_configured`). [app/utils/logger.py](app/utils/logger.py) → `setup_logging()` adds a console handler and two `RotatingFileHandler`s in `logs/`: `app.log` at DEBUG and `errors.log` at ERROR, 5 MB each, 5 backups. All of them use the `RedactingFilter`, and `httpx`, `httpcore` and the apscheduler executor are quietened.
   ```python
   for filename, handler_level in (("app.log", logging.DEBUG), ("errors.log", logging.ERROR)):
       handler = RotatingFileHandler(log_dir / filename, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
       handler.setLevel(handler_level)
       handler.setFormatter(formatter)
       handler.addFilter(redactor)
       root.addHandler(handler)
   ```
2. [app/utils/logger.py](app/utils/logger.py) → the `execution_id_var` ContextVar (default `"-"`). `RedactingFilter.filter()` stamps `record.execution_id`, which the format prints as `[exec=…]`. It then runs `redact()`, which masks OpenAI-style `sk-…` keys, `tvly-…` keys, `Bearer …` tokens, and `api_key=`, `token:` or `password=` values. `get_logger(name)` attaches the filter to every module logger as well.
3. Setting the id:
   - [app/agents/orchestrator.py](app/agents/orchestrator.py) `execute()`, `finish_post_video()` and `publish_approved()` call `execution_id_var.set(...)` and reset it in `finally`, together with the `usage_tracker_var` used for token accounting.
   - `_step()` logs `>> step … started` and `<< step … in Xs | tokens …` and records per-step token usage.
   - `_log_usage_summary()` prints the per-step table plus the Claude Code video cost.
   - Because ContextVars are copied into new tasks, `run_subprocess_safe()`'s thread-loop task keeps the id ("the task copies this thread's context (log exec id)"), so Claude Code session logs (`video claude:`, `video tool:`) carry it too.
4. [app/utils/retry_handler.py](app/utils/retry_handler.py) defines the error classes and the backoff.
   - `TransientError` (safe to retry).
   - `PermanentError`, with subclass `AuthError`.
   - `AmbiguousError` (the request may have taken effect, so it is never auto-retried).
   - `RetryPolicy` (max_attempts, base_delay, max_delay, multiplier 2, ±20% jitter); `delay_for()` gives the wait.
   - `retry_async()` re-runs `fn` while `default_should_retry()` allows it: Transient errors, `ConnectionError`/`OSError`, and SDK names such as `RateLimitError` or `APITimeoutError`. It logs `"<label> failed (attempt n/N) …; retrying in Xs"`.
   ```python
   def default_should_retry(exc: BaseException) -> bool:
       if isinstance(exc, (PermanentError, AmbiguousError, asyncio.CancelledError)):
           return False
       if isinstance(exc, TransientError):
           return True
   ```
   Where it is used:
   - `SocialAgent.ask` (LLM calls; bad schema output becomes `AgentOutputError`, which is Transient).
   - Image generation and the spelling-retry generation.
   - `_read_website`.
   - `PublishingService` reuses the same `RetryPolicy` for its outcome-based loop.
   - Composio errors are mapped onto these classes by `classify_exception` / `classify_error_message`. Connectors then turn them into `ErrorKind` with `outcome_from_error()`.
5. How failures surface inside the flows (no HTTP involved):
   - Image: any exception becomes `ImageResult(FAILED)`. The orchestrator raises `WorkflowError` only if an image is required.
   - Video: every exception becomes `VideoResult(FAILED)` plus a warning. The post continues, and `history.mark_interrupted()` marks RUNNING videos FAILED after a restart.
   - Publishing: connector exceptions become `PublishOutcome(FAILED, error_kind)`. An unexpected raise counts as AMBIGUOUS with `needs_verification`.
   - A workflow-level exception is caught by `execute()`, logged with `log.exception("Workflow failed")` (so it also lands in `errors.log`), and turned into `_fail()`. That keeps the concurrently saved destination results and sets the status to FAILED, or to PARTIALLY_COMPLETED if anything was published. `asyncio.CancelledError` becomes CANCELLED.
6. [app/main.py](app/main.py) → `register_exception_handlers()` maps exceptions that escape a route (for example from `start_post_video`, `publish_approved`, `history.require` or the connector APIs) to JSON `{"detail": …}`. Starlette picks the handler for the most specific class in the MRO, so `ApprovalError` and its subclass `VideoRequestError` get 409 even though they are `PermanentError`s, and `AuthError` gets 502 before the generic 400.
   ```python
   @app.exception_handler(AuthError)
   async def _auth(_: Request, exc: AuthError):
       log.warning("Upstream authentication error: %s", exc)
       return _error(status.HTTP_502_BAD_GATEWAY, "Upstream integration rejected the credentials")

   @app.exception_handler(PermanentError)
   async def _permanent(_: Request, exc: PermanentError):
       return _error(status.HTTP_400_BAD_REQUEST, str(exc))

   @app.exception_handler(TransientError)
   async def _transient(_: Request, exc: TransientError):
       log.warning("Upstream transient error: %s", exc)
       return _error(status.HTTP_503_SERVICE_UNAVAILABLE, "Upstream service temporarily unavailable")
   ```
   The other mappings are: not-found errors give 404, `ScheduleValidationError` gives 422, `UnsupportedOperationError` gives 501 and `NoUserContextError` gives 401. Any other `Exception`, `AmbiguousError` included, is logged with `log.exception("Unhandled error")` and returns 500 "Internal server error", so no stack trace or secret reaches the client. Request validation in [app/api/posts.py](app/api/posts.py) raises `HTTPException(HTTP_422, …)` directly.
