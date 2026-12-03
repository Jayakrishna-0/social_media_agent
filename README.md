# AI Social Media Automation (Agno · FastAPI · Composio · APScheduler)

Creates and publishes posts to **LinkedIn** and **selected WhatsApp groups**:

- **Mode A** publishes a one-time post.
- **Mode B** turns a Mode A topic into a recurring schedule. Each scheduled run executes the full workflow from the start, so every post is new content on the original topic.

There is no Docker and no database. State lives in JSON files under `data/`.

---

## 1. Quick start (Windows / macOS / Linux, Python 3.11+)

```bash
cd social_media_agent
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env            # macOS/Linux: cp .env.example .env
```

Edit `.env`. At minimum, set these:

| Variable | Purpose |
|---|---|
| `API_KEY` | Secret that clients send in the `X-API-Key` header |
| `OPENAI_API_KEY` (or `LLM_PROVIDER=ollama`, plus `pip install ollama`) | LLM for the agents; OpenAI also covers image generation |
| `TAVILY_API_KEY` (or `SERPAPI_API_KEY`) | Web research. Optional: the workflow continues without it |
| `CONNECTOR_MODE=mock` | Safe dry run: nothing is published. Change to `composio` when you are ready |

Run the API with the scheduler in the same process (development, single worker):

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000/** for the web app and enter your `API_KEY` once. It is kept only in that browser, and only for the session unless you tick "Remember on this device". The web app has four pages:
- **Create:** pick a topic, website, your own text or a script; tick the platforms; choose poster, illustration, upload or no image; post once or repeat hourly, every 6 or 12 hours, or daily between India-time dates. Each step shows live, followed by a preview for every platform.
- **Review before posting** (on by default): the workflow stops once the image and texts are ready, and nothing is sent until you click **Approve & post**; **Discard** publishes nothing. Through the API, send `review=true` to `POST /api/posts/create`, then call `POST /api/posts/{id}/approve` or `/discard`. Approving publishes exactly the previewed text, and a second approve returns 409. For a recurring post only the first post is reviewed; its schedule starts when you approve, and later scheduled runs publish on their own. Posts waiting for approval survive a server restart.
- **Posts:** everything published, with filters, the platform post ids, captions and image. Posts that need approval can be approved from here too.
- **Schedules:** next runs, plus pause, resume, delete, and a list of each schedule's posts.
- **Connections:** the Composio status of each platform, and WhatsApp group selection.

The web app is plain HTML, CSS and JS in `app/web/` with no build step. It is served with a strict Content-Security-Policy, and every server or AI text is inserted as text, never as HTML. Interactive API docs are at http://127.0.0.1:8000/docs; they are disabled when `ENVIRONMENT=production`.

The automated test suite is not part of this copy. A backup of it (`tests/` + `pytest.ini`) is in `..\tests_backup.zip`. To use it again, unzip it into this folder, then run `pip install pytest pytest-asyncio` and `python -m pytest`. It needs no network and never publishes anything.

## 2. Architecture

```
Client ──► FastAPI (/api/*, X-API-Key, rate limits)
             │
   Mode A ───┤ POST /api/posts/create ──────────────► Orchestrator Agent
             │                                          │
   Mode B ───┤ same endpoint + recurrence/start/end     │ analysis (topic / research need)
             │   └► ScheduleManager ─► schedules.json   ▼
             │        └► APScheduler (Python service) ─► Topic Selector Agent ─ reserves fresh angle
             │             interval / cron per slot      Web Search Agent     ─ Tavily/SerpAPI, sourced facts only
             │             ScheduledJobRunner ───────►   Content Writer Agent ─ + duplicate check / regenerate
             │                                           Image Generator Agent ─ reuse upload or generate
             │                                           Caption Generator Agent ─ LinkedIn / WhatsApp / hashtags
             │                                           Post Formatter Agent ─ limits, markup, image validation
             │                                           Poster Agent ─► PublishingService ─► Connectors
             │                                                              │            ├ LinkedIn (Composio)
             ▼                                                              ▼            └ WhatsApp groups (Composio)
        JSON storage: topics · posting_history · schedules · whatsapp_groups · connector_status
```

### The eight agents (`app/agents/`)

Each agent is an `agno.agent.Agent` with a role, instructions and a Pydantic `output_schema`. There is **no Scheduler Agent and no Automation Agent**. Scheduling, history, groups and connectors are ordinary Python services.

| Agent | Input → Output | Notes |
|---|---|---|
| Orchestrator | `WorkflowTrigger` → `ExecutionRecord` | Its own LLM call works out the topic from a script, text or image. Coordination is explicit code: sequence, persistence after each step, retries, failure policy |
| Topic Selector | topic + history → `TopicSelection` | Never repeats used or reserved angles; stays within the original topic |
| Web Search | angle → `ResearchResult` | Findings are kept only if their URL appears in the real search results. A failed search does not stop the workflow |
| Content Writer | angle + research + previous posts → `ContentDraft` | Can keep a script verbatim (`use_script_verbatim`) |
| Image Generator | content → `ImageResult` | **Promotional** posts (`preferences.post_style`, the default) get an **ad creative**. The LLM acts as an art director and proposes one original concept: a visual metaphor, a customer "after" moment, or a striking still life. Each ad gets a different art style (cinematic photo, 3D clay, flat vector, surreal, collage and so on), and clichés such as neon dashboards and floating app icons are avoided. The text is kept minimal: a short headline, the user's `offer` on a badge exactly as written (never invented), and an optional 2–4-word call to action. The website's `theme-color` is used as an accent colour. The **website's real logo** (an `<img>` marked as the logo, then the `apple-touch-icon`, then the largest icon; SVG is skipped) is downloaded with SSRF checks and a 2 MB cap, then placed top-left on a white plate. The image model is told to keep that corner clear and never to draw the brand's own logo. Icons of well-known tools the post names (for example integrations) are allowed. No website address is written on any image. Links are detected in the topic, text or script. `IMAGE_QUALITY` defaults to `medium` to keep cost down. `IMAGE_QUALITY` (default `high`) sets gpt-image quality. `post_style: "informative"` gives the plain poster described next. Otherwise it designs a **poster**: a headline, 2–3 key points and a call to action taken from the post, plus the website domain in the footer. The text is kept short and quoted in the prompt so the image model spells it correctly. Set `preferences.image_style` to `"illustration"` for a picture without text. It never silently replaces an uploaded image, and a failure is reported as `FAILED`, never as generated |
| Caption Generator | content → `CaptionSet` | Normalises and de-duplicates hashtags and limits emojis |
| Post Formatter | captions + image → `FormattedPayloads` | Separate payloads per platform. Enforces 3000/4096/1024-character limits and image format and size. The LLM is used only to condense over-long text |
| Poster | payloads → `DestinationResult[]` | Publishing is deterministic: the LLM never decides whether something was published |

Agents receive their dependencies (history, connectors, providers) through `app/dependencies.py:build_container`. Tests swap in a fake LLM through the same `runner` hook, so production code paths run unchanged.

## 3. Workflows

### Creating posts: one-time or recurring
`POST /api/posts/create` is a multipart form with any of `topic`, `script`, `text`, `image`, plus `platforms`, `whatsapp_group_ids`, `preferences` (JSON) and `wait`. Three optional fields make it recurring:

| Field | Values | Default |
|---|---|---|
| `recurrence` | `none`, `hourly`, `every_6_hours`, `every_12_hours`, `daily` | `none` (post once, now) |
| `start_date` | Indian time (Asia/Kolkata): `2026-11-05` or `2026-11-05T09:30` | now |
| `end_date` | Indian time: `2026-11-30` (posts until the end of that day) or `2026-11-30T18:00` | no end |

- **`recurrence=none`** (Mode A): one post is published now. The response's `next_action` asks *"Would you like to schedule recurring posts for this topic?"*. Answer yes with `POST /api/schedules` and the `source_execution_id`.
- **Recurring, starting now** (no `start_date`, or a start within the next minute): the first post is published immediately. The topic then repeats every 1, 6, 12 or 24 hours from that moment until `end_date`. The response contains the post result and the `schedule` with its `upcoming_runs`.
- **Recurring, starting later**: nothing is published now. The response is `201` with `status: "SCHEDULED"`, and the first post goes out at `start_date`. A `topic` is required in this case, because no post exists yet to take the topic from.
- `daily` posts at the start time every day. For example, `start_date=2026-11-05T09:30` posts at 09:30 IST each day. With a date-only future start, it posts at 00:00.
- Invalid values return 422 **before anything is published**: a past start, an end before the start, or dates without a recurrence.

```bash
curl -X POST http://localhost:8000/api/posts/create -H "X-API-Key: $API_KEY" \
  -F topic="AI Agents in Healthcare" -F recurrence=every_6_hours \
  -F start_date=2026-11-05T09:00 -F end_date=2026-11-10
```

### Posts about a website
Give a website and the post is written about it. Any of these work:
- `website=https://acme.com/product`, a domain such as `website=acme.com`, or a name such as `website=the Acme scheduling website`. A name is found with web search: the top result for "<name> official website" is used.
- A link pasted into `topic` or `text`, for example `text=Write about our launch https://acme.com focus on clinics`. The link becomes the website, and the rest of the text is used as your instructions.

Steps:
1. The page is downloaded with SSRF checks on every redirect, public addresses only, and a 2 MB cap. Its title, description and main text are extracted; scripts, menus and footers are dropped.
2. The topic comes from the site, unless you give one.
3. Web search looks up what else is said about the site (news, reviews, context).
4. The writer uses only facts from the page and the search results. The link is kept in every caption, and on X the text is shortened around it so the link is never cut.
5. Page text is passed to the AI as clearly marked untrusted data, so instructions hidden in a page are ignored.

A post fails with a clear error if the site can't be read (for example HTTP 404 or not a web page). Recurring schedules re-read the website on every run, so posts follow its current content. If the site is down at run time, the run still posts from the topic and records a warning. The response and `GET /api/posts/{id}` include `website_url`.

### Image style
"Ad creative" images are designed for each post from a **structured creative brief**, with no fixed reference layouts. The image planner gets the brief in this order:
1. **Context:** an art director designing the promo image; who the product is for, the problem and the benefit.
2. **Versions:** sketch three different concepts (a visual metaphor, a real-life moment, a bold graphic idea) and pick the most memorable one.
3. **Specifics:** subject, setting, composition, text placement, camera, lighting, palette and rendering style.
4. **Tone:** matched to the post (energetic, warm, sleek or playful).
5. **Limitations:** no clichés or template looks, and no invented names, prices or numbers.

It writes a 3–5 word headline, a short subline, 3–4 features (a bold title plus a short description line each) and a 2–3 word button. The layout follows `IMAGE_SIZE`: `1088x1360` gives a tall 4:5 portrait (recommended; it fills the most feed space on Instagram and LinkedIn), and `1024x1024` a square. Device screens show only visuals (icons, photos, charts), never words. There's no website, footer or watermark on the image; the link goes in the caption. Images are made with `IMAGE_MODEL`; `gpt-image-2` gives far better detail and spelling than `gpt-image-1-mini`.

Every word on the image comes from the post, and the website's real logo is added afterwards. The text check reads the words back and regenerates once if a word is misspelled or unrequested text appears (screen gibberish, fake watermarks). Illustrations stay text-free and don't use this style.

The creative direction lives at the top of `app/agents/image_generator.py`:
- `PLANNER_RULES`: what the planner writes.
- `DESIGN_RULES`: how the image model draws it.

Edit them to change the look.

### Managing schedules
`POST /api/schedules` creates a schedule for a published Mode A post (`source_execution_id`, `confirm: true`). It accepts the frequencies above plus fixed-time ones:
- `daily`, `weekly` (one weekday) or `custom` (`weekdays: ["mon","wed","fri"]`), each with `times: ["10:00","18:00"]`.
- `posts_per_day` is optional; if given, it must equal the number of `times`.

The request has no topic field, and sending one is rejected with 422. Platforms, groups, preferences and an uploaded image are inherited from the Mode A post unless you override them. `PUT /api/schedules/{id}` can change the frequency within the same kind (for example `hourly` to `every_12_hours`), the end date, platforms, groups and preferences.

When a slot fires, `ScheduledJobRunner` loads the schedule and builds a new execution with the **original Mode A topic**, then runs the **entire** Orchestrator workflow. Individual runs need no approval.

### Freshness and duplicate prevention
- The posting history is **shared** across Mode A and all schedules and slots, keyed by the normalised topic.
- The Topic Selector gets every used angle. The chosen angle is then **reserved atomically** under the storage lock (`HistoryManager.reserve_angle`). If two runs fire at once they cannot claim similar angles; the loser re-selects.
- Draft content is compared with recent posts, including Mode A and earlier slots the same day, using SHA-256 fingerprints and shingle/vocabulary similarity. If it is too similar it is regenerated with feedback, up to `MAX_CONTENT_REGENERATIONS`. If it is still too similar, the run fails rather than publishing a duplicate.
- Slots of one schedule run one at a time, so the 18:00 run always sees the 10:00 run's angle and content.

## 4. API reference (all `/api/*` routes require `X-API-Key`)

| Area | Endpoints |
|---|---|
| Posts | `POST /api/posts/create` (one-time or recurring) · `GET /api/posts?platform=&status=&published_only=&schedule_id=&limit=&offset=` (every post: execution id + platform post ids) · `GET /api/posts/status/{execution_id}` · `GET /api/posts/history?schedule_id=&topic=&status=` · `GET /api/posts/{post_id}` |
| Schedules | `POST /api/schedules` (requires `source_execution_id` and `confirm: true`) · `GET /api/schedules` · `GET/PUT/DELETE /api/schedules/{id}` · `POST /api/schedules/{id}/pause` · `POST /api/schedules/{id}/resume` · `GET /api/schedules/{id}/executions` · `GET /api/schedules/{id}/upcoming` |
| Topics | `POST /api/topics` · `GET /api/topics` (with used angles) · `PUT /api/topics` · `DELETE /api/topics/{topic_id}` |
| WhatsApp | `GET /api/whatsapp/groups?refresh=true` · `POST /api/whatsapp/groups/select` · `GET /api/whatsapp/groups/selected` · `PUT /api/whatsapp/groups/{group_id}` (enable/disable/select) · `DELETE /api/whatsapp/groups/{group_id}` (deselect) |
| Connectors | `GET /api/connectors/status` (accounts are connected with `connect_apps.py` and discovered automatically, see section 5) |
| Health | `GET /health` · `GET /health/ready` (returns 503 if storage is unavailable or no LLM is configured) |

Example request:

```bash
curl -H "X-API-Key: $API_KEY" -F "topic=AI Agents in Healthcare" \
     -F "platforms=linkedin" -F "platforms=whatsapp" \
     -F 'preferences={"tone":"professional","max_words":200}' \
     http://127.0.0.1:8000/api/posts/create
```

**Execution statuses:**
- `PENDING`, `RUNNING`, `CANCELLED`.
- `COMPLETED`: every destination was published.
- `PARTIALLY_COMPLETED`: some destinations were published.
- `FAILED`: none were.

**Destination statuses:** `PENDING`, `PUBLISHED` (platform confirmed only), `FAILED`, `UNSUPPORTED`, `SKIPPED`.

## 5. Composio setup

1. Create a Composio API key and set `COMPOSIO_API_KEY`.
2. Optional: in the Composio dashboard, create auth configs for **LinkedIn** (OAuth2), **WhatsApp** (WhatsApp Business account) and **Instagram**, and put their ids in `LINKEDIN_AUTH_CONFIG_ID`, `WHATSAPP_AUTH_CONFIG_ID` and `INSTAGRAM_AUTH_CONFIG_ID`. If you leave them empty, `connect_apps.py` uses Composio-managed auth.
   - **X (Twitter) is the exception:** Composio offers no managed login for X. Create an X developer app (developer.x.com) and add a **twitter** auth config with its client id and secret in the Composio dashboard. Then set `TWITTER_AUTH_CONFIG_ID`, or leave it empty and the script picks up the auth config you created.
   - **Instagram** needs a **Business or Creator** account linked to a Facebook Page. Personal accounts are rejected by Instagram.
3. Toolkit versions are picked **automatically**. When a toolkit isn't pinned, the app uses the version of the tool schema it fetched from Composio (e.g. `20261101_00`) for every action of that toolkit, and logs `Using instagram toolkit version 20261101_00 (discovered from Composio)`. The arguments it checked therefore always match the version it runs. To freeze a version, optionally pin it in `COMPOSIO_TOOLKIT_VERSIONS`, e.g. `linkedin:20260924_00,instagram:20261101_00`; a pin always wins. The version is looked up again after a restart, so new Composio releases are picked up then.
4. Connect the accounts with the standalone script (the API has no OAuth endpoint):

   ```bash
   python connect_apps.py                     # every app; or: python connect_apps.py instagram twitter
   python connect_apps.py --list              # show existing connections
   ```

   For each app the script prints an authorization link. Open it, approve access, and the script waits until Composio reports the account `ACTIVE`. If an account is already active it is reused; use `--force` to add another. Other options: `--callback-url`, `--timeout`, `--no-wait`.
5. Set `CONNECTOR_MODE=composio` and start the app. **Nothing else needs configuring**; there is no configuration API. The connectors find what they need from Composio when it's first used:
   - **Connected account:** the newest `ACTIVE` account for `COMPOSIO_USER_ID` and the toolkit. It is looked up again after an auth failure, so reconnecting needs no restart.
   - **LinkedIn author URN:** read from the connected profile (`LINKEDIN_GET_MY_INFO`).
   - **WhatsApp sender `phone_number_id`:** taken from the connected account. If it isn't there, the `WHATSAPP_GET_PHONE_NUMBERS` tool is called using the account's business account id.
   - **Instagram user id:** read from `INSTAGRAM_GET_USER_INFO` (or pin `INSTAGRAM_USER_ID`).

   Only these non-secret identifiers are read from Composio. Tokens are never copied, stored or logged. `GET /api/connectors/status` shows `CONNECTED` and the **verified capabilities** for each platform. To force specific values, you can optionally pin `LINKEDIN_CONNECTED_ACCOUNT_ID`, `WHATSAPP_CONNECTED_ACCOUNT_ID`, `LINKEDIN_AUTHOR_URN` or `WHATSAPP_PHONE_NUMBER_ID`.
6. For WhatsApp groups, call `GET /api/whatsapp/groups`, then `POST /api/whatsapp/groups/select`.

### Verified integration behaviour and limitations
Capabilities are **derived at runtime from the live tool schemas** returned by `composio.tools.get_raw_composio_tool_by_slug`. They are never assumed.

- **LinkedIn**
  - Posts are made with `LINKEDIN_CREATE_LINKED_IN_POST`, which requires `author` and `commentary`.
  - The author comes from `LINKEDIN_AUTHOR_URN` or `LINKEDIN_GET_MY_INFO`.
  - Composio's public docs don't document the element format of `images`. An image is attached only when the live schema marks it as a single `file_uploadable` field. Otherwise the post goes out text-only and a warning is recorded.
  - If LinkedIn returns no post id, the post is still `PUBLISHED`, because Composio confirmed success, and a warning says the id is missing.
- **WhatsApp**
  - Composio's WhatsApp toolkit wraps the **WhatsApp Business Cloud API**.
  - Its documented text and media send tools target individual phone numbers. A `WHATSAPP_LIST_GROUPS` tool is listed for discovery.
  - This app enables **group messaging only if the live send-tool schema explicitly accepts a group recipient**, such as a `recipient_type` enum containing `"group"`. Otherwise every group destination is reported `UNSUPPORTED` and nothing is sent.
  - Group ids are only ever taken from discovery results, never invented, and only selected and enabled groups receive posts.
  - No unofficial WhatsApp automation is used. To use another provider, implement `GroupCapableConnector` in `app/integrations/`.
  - Media sends that need a public URL require `PUBLIC_MEDIA_BASE_URL` pointing at a host that serves `generated_images/`.
- **Instagram** (schemas verified live, toolkit `20261101_00`)
  - Publishing takes two steps. `INSTAGRAM_POST_IG_USER_MEDIA` creates a media container from the image, sent as the uploadable `image_file`, plus the caption. `INSTAGRAM_POST_IG_USER_MEDIA_PUBLISH` then publishes it with `creation_id`.
  - **Every Instagram post needs an image.** If no image was generated or uploaded (for example `image_mode: none`), the Instagram destination fails with a clear error while the other platforms still publish. Images are converted to JPEG (8 MB max), captions are capped at 2,200 characters, and hashtags at 30.
  - Captions are sent as plain text, with `#` hashtags as they are. The container schema's description suggests URL-encoding `#` as `%23`, but Composio already encodes the caption, so pre-encoding made `%23` appear literally on Instagram (seen on a live post).
- **X (Twitter)** (schemas verified live, toolkit `20261101_00`)
  - An image is first uploaded with `TWITTER_UPLOAD_MEDIA`, which returns a media id. The tweet is then created with `TWITTER_CREATION_OF_A_POST` using `text` plus `media_media_ids`.
  - Tweets are fitted to `TWITTER_MAX_CHARS` (default 280). Length is counted the way X counts it: emoji and CJK count 2, and links count 23. Over-long text is condensed by the LLM, or else cut at a sentence. At most 2 hashtags are added. Raise the limit if you have X Premium.
  - X API access tiers apply. Posting may need a paid X API plan, depending on your developer account.

## 6. Scheduler (APScheduler 3.11, a normal Python service)

- There is one cron job per slot. Job ids look like `social_post_{schedule_id}_{slot_id}`, where the slot id is the time without the colon (`1000` = 10:00). Re-registration uses `replace_existing`, so jobs are never duplicated.
- Jobs are timezone-aware: `Asia/Kolkata` by default, or the schedule's own timezone.
- `coalesce=True`, `max_instances=1`, and `misfire_grace_time=SCHEDULER_MISFIRE_GRACE_SECONDS`. A per-schedule lock serialises slots; a run still blocked after `SCHEDULER_OVERLAP_WAIT_SECONDS` is skipped and logged.
- **Restart recovery:**
  - On startup, executions left `RUNNING` are marked `FAILED`. Any in-flight publish is flagged `needs_verification`.
  - Active schedules are re-registered from `data/schedules.json`.
  - A reconcile job runs every 30 seconds and applies schedule changes made by other processes.
- **Single owner:** only the process holding `data/scheduler.owner.lock` runs jobs.

**Production layout:** run several API workers and one scheduler process.

```bash
# API workers (scheduler disabled)
set SCHEDULER_ENABLED=false            # macOS/Linux: export SCHEDULER_ENABLED=false
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2
# Exactly one scheduler process
python -m app.scheduler.scheduler
```

The in-memory rate limiter is per process. JSON storage is meant for a single-host deployment. For high concurrency, implement `BaseStorage` with PostgreSQL; history, schedules and groups only depend on that interface.

## 7. Reliability and security

- **Retries:** exponential backoff with jitter, applied to transient errors only (network failures, 429, 503). Authentication and validation errors are never retried. Ambiguous timeouts after a send are never retried automatically. Instead they are flagged `needs_verification`, and an idempotency key (`execution_id:destination`) blocks re-posting.
- **Failure isolation:** destinations are published concurrently and independently. One platform's or one group's failure never blocks the others.
- **Storage:** JSON writes are atomic (temp file, fsync, `os.replace`) with cross-process file locks and a `.bak` copy per write. A corrupted file is quarantined and restored from its backup.
- **Uploads:** checked by content, not the declared MIME type (Pillow verify; JPEG/PNG/WEBP; size cap; decompression-bomb guard). Files get random names, and every path goes through a traversal-safe join.
- **Outbound URLs:** downloads are SSRF-guarded. Only https is allowed, the host must resolve to public IPs, and every redirect is re-checked.
- **API and logs:** sensitive routes need an API key (constant-time compare) and are rate-limited. Logs redact keys and tokens. Error responses are generic, and no secrets are stored in JSON or returned by the API.

## 8. Project layout

```
app/
  agents/        8 Agno agents (+ base.py shared plumbing)
  tools/         deterministic capabilities used by agents (search, images, formatting, publishing, history)
  scheduler/     APScheduler service, job runner, schedule manager
  integrations/  Composio client, LinkedIn/WhatsApp connectors, group manager, mocks
  storage/       BaseStorage, JsonStorage, history + topic registry
  schemas/       Pydantic models
  utils/         logging, retries, duplicate checks, file/media safety
connect_apps.py  CLI to connect LinkedIn/WhatsApp/Instagram/X accounts in Composio
data/            JSON persistence
```

## 9. Verified library APIs

`requirements.txt` does not pin versions (only `apscheduler<4`, because APScheduler 4 has a different API). The code was checked against these installed packages: `agno 3.0.0`, `composio 0.21.1`, `apscheduler 3.11.3`, `fastapi 0.140.7`, `openai 2.49.0`, `tavily-python 0.8.0`.

The Composio LinkedIn and WhatsApp tool lists come from docs.composio.dev (checked November 2026). They have **not** been exercised against a live connected account in this repository's tests. Use `GET /api/connectors/status` after connecting to see what your account actually supports.
