# Architecture

This app writes promotional social-media posts and publishes them to LinkedIn, WhatsApp, Instagram and X (Twitter). A post can come from a topic, text, a script or a website link, and it usually gets a generated ad image. Posts go out once (Mode A) or on a repeating schedule (Mode B).

This document explains how the code is organised, how one post moves through the system, and the rules each layer follows.

![Architecture diagram](docs/architecture.svg)

---

## 1. Layers at a glance

```
                 Browser (frontend/)            Swagger / HTTP clients
                        │                              │
                        ▼                              ▼
┌──────────────────────────────────────────────────────────────────┐
│ API layer            app/api/*            FastAPI routers         │
│   auth (API key), rate limit, request validation, HTTP errors    │
└───────────────┬──────────────────────────────────┬───────────────┘
                │                                  │
                ▼                                  ▼
┌───────────────────────────────┐   ┌──────────────────────────────┐
│ Agent layer   app/agents/*    │◄──│ Scheduler    app/scheduler/* │
│ Orchestrator + 7 specialists  │   │ APScheduler jobs (Mode B)    │
└───────┬───────────────┬───────┘   └──────────────────────────────┘
        │               │
        ▼               ▼
┌────────────────┐ ┌─────────────────────────────────────────────┐
│ Tools          │ │ Integrations  app/integrations/*            │
│ app/tools/*    │ │ Composio client + one connector per platform│
│ search, web,   │ │ (mock connectors for tests / dry runs)      │
│ images, styles │ └─────────────────────────────────────────────┘
└────────────────┘
        │
        ▼
┌──────────────────────────────────────────────────────────────────┐
│ Storage  app/storage/*   JSON files in data/ (atomic, locked)     │
│ Schemas  app/schemas/*   Pydantic contracts shared by all layers  │
│ Utils    app/utils/*     logging, retries, file/URL safety, images│
└──────────────────────────────────────────────────────────────────┘
```

**Dependencies point one way: downward.**
- The API layer calls agents, the scheduler and storage.
- Agents call tools, integrations and storage.
- Nothing lower down imports from the API layer.
- Every service is built once, in `app/dependencies.py` (the composition root).
- The rest of the code receives services through constructors or FastAPI `Depends`. Nothing builds its own copies.

---

## 2. Folder map

```
social_media_agent/
├── app/
│   ├── main.py              FastAPI app factory: routers, error handlers, web UI + CSP, startup/shutdown
│   ├── config.py            All settings from environment / .env (secrets are SecretStr, never logged)
│   ├── dependencies.py      Composition root: builds storage, agents, connectors, scheduler once
│   │
│   ├── api/                 HTTP endpoints (thin: validate → call a service → shape the response)
│   │   ├── posts.py         POST /api/posts/create (once or recurring), list, status, approve, discard
│   │   │                    review changes: GET /image-formats, PUT /{id}/content, POST /{id}/edit-content, /regenerate-content,
│   │   │                    /edit-image, /regenerate-image, /image, and /image-versions|content-versions/{v}/restore
│   │   ├── schedules.py     CRUD, pause/resume, executions, upcoming runs
│   │   ├── topics.py        Topic registry
│   │   ├── whatsapp.py      WhatsApp group discovery and selection
│   │   ├── channels.py      Facebook Page / Slack channel discovery and selection (/api/channels/{platform})
│   │   ├── connectors.py    Which platforms are connected (never returns tokens)
│   │   ├── media.py         Serves generated/uploaded images to the UI (API key required)
│   │   └── health.py        /health and /health/ready
│   │
│   ├── agents/              The 8 Agno agents
│   │   ├── base.py          SocialAgent: shared model setup, temperature, structured output, token usage
│   │   ├── orchestrator.py  Runs the workflow, owns status, approval and failure handling
│   │   ├── topic_selector.py
│   │   ├── web_search_agent.py
│   │   ├── content_writer.py
│   │   ├── image_generator.py
│   │   ├── caption_generator.py
│   │   ├── post_formatter.py
│   │   └── poster_agent.py
│   │
│   ├── tools/               Plain Python helpers the agents call (no LLM inside, except where noted)
│   │   ├── website_tools.py     SSRF-safe page fetch, text digest, logo + brand colour discovery
│   │   ├── web_search_tools.py  Tavily / SerpAPI providers → SearchHit
│   │   ├── image_tools.py       OpenAI image provider + saving generated files
│   │   ├── formatter_tools.py   Per-platform length and format rules
│   │   ├── caption_tools.py     Hashtag and emoji clean-up
│   │   ├── poster_tools.py      Publishing service used by the Poster agent
│   │   ├── content_tools.py, topic_tools.py, history_tools.py   Small context helpers
│   │
│   ├── integrations/        Everything that talks to Composio / social platforms
│   │   ├── composio_client.py   Async wrapper: execute actions, auto toolkit version, error classes
│   │   ├── base_connector.py    The connector contract every platform implements
│   │   ├── linkedin_connector.py, whatsapp_connector.py,
│   │   ├── instagram_connector.py, twitter_connector.py
│   │   ├── facebook_connector.py, slack_connector.py   (on channel_connector.py: picked Pages / channels)
│   │   ├── whatsapp_group_manager.py
│   │   ├── destination_manager.py   Facebook Pages and Slack channels: found, chosen, checked (like WhatsApp groups)
│   │   └── mock_connector.py    In-memory connectors that never publish anything
│   │
│   ├── scheduler/
│   │   ├── scheduler.py         APScheduler service (start/stop, add/remove jobs)
│   │   ├── schedule_manager.py  Schedule CRUD, IST start/end windows, interval/cron triggers
│   │   └── jobs.py              A job run = one full Orchestrator workflow
│   │
│   ├── schemas/             Pydantic models: the contracts between layers
│   │   ├── input_schema.py      PostRequest, Platform, InputType, ContentPreferences
│   │   ├── post_schema.py       Agent inputs/outputs, payloads, ExecutionRecord, statuses
│   │   ├── schedule_schema.py   Frequency, Recurrence, date parsing
│   │   ├── topic_schema.py, connector_schema.py
│   │
│   ├── storage/
│   │   ├── base_storage.py      Storage interface (a database could replace JSON later)
│   │   ├── json_storage.py      Atomic writes, file locks, backups, corruption recovery
│   │   └── history_manager.py   Posting history + topic registry on top of storage
│   │
│   ├── utils/
│   │   ├── logger.py            Logging with secret redaction and execution-id context
│   │   ├── retry_handler.py     Backoff that only retries transient errors
│   │   ├── file_handler.py      Traversal-safe paths, SSRF-safe URL checks
│   │   ├── media_handler.py     Image sniffing/validation, safe downloads, logo placement
│   │   ├── duplicate_checker.py Fingerprints and similarity for duplicate prevention
│   │   └── token_usage.py       Per-execution token accounting
│   │
│   └── web/                 The browser UI (vanilla HTML/CSS/JS, no build step)
│
├── data/                    JSON state: history, schedules, topics, groups, connector status, ad styles
├── generated_images/, uploads/   Image files (served only through /api/media)
├── connect_apps.py          One-time CLI to connect platform accounts to Composio
├── requirements.txt
└── README.md
```

---

## 3. The eight agents

All eight extend `SocialAgent` (`app/agents/base.py`). Each one has:
- a typed input model and a typed output model, defined in `app/schemas/post_schema.py`;
- its own temperature: creative agents run hot, formatting and research agents run at 0.

Agents never call each other directly. Only the Orchestrator passes data between them.

| Agent | Job | Output |
|---|---|---|
| **Orchestrator** | Runs the workflow step by step. Sets the status and records warnings, errors and token usage. Handles approval and partial failure. | `ExecutionRecord` |
| **Topic Selector** | Picks a fresh angle on the topic, avoiding angles used before. | Selected angle |
| **Web Search** | Gets current facts through Tavily or SerpAPI and summarises them with sources. | Research findings |
| **Content Writer** | Writes the post body, in promotional or informative style, including any offer. | Draft post |
| **Image Generator** | Plans the image with the creative rules, then generates it. Adds the brand logo and checks the spelling of the words on the image. | `ImageResult` (path, concept, warnings) |
| **Caption Generator** | Writes a caption and hashtags for each platform. | `CaptionSet` |
| **Post Formatter** | Applies each platform's limits and rules, such as X's 280 weighted characters, and keeps the link. | `FormattedPayloads` |
| **Poster** | Publishes each payload through its connector, only to the destinations the user selected. | Per-platform results |

---

## 4. How one post flows

```
POST /api/posts/create  ──►  validate PostRequest  ──►  Orchestrator.register()  ──►  202 + execution_id
                                                              │ (background task)
                                                              ▼
 1. Analyse input ─── link found? ──► website_tools.fetch_website → digest, logo, theme colour
 2. Topic Selector ─── fresh angle (uses posting history)
 3. Web Search    ─── current facts (skipped if no search key)
 4. Content Writer ── post body (re-written if it duplicates a recent post)
 5. Image Generator ─ style pick → poster → logo in calmest corner → spelling check
 6. Caption Generator ─ per-platform captions + hashtags
 7. Post Formatter ─── publish-ready payloads, validated
        │
        ├── review=true ──► status AWAITING_APPROVAL (payloads saved)
        │                        ├── POST /{id}/approve ──► step 8 (+ creates the schedule if recurring)
        │                        └── POST /{id}/discard ──► CANCELLED
        ▼
 8. Poster ───────── publish to each selected platform
        ▼
 COMPLETED  /  PARTIALLY_COMPLETED (some platforms failed)  /  FAILED
```

- Each step runs inside `Orchestrator._step()`. It logs the step and its timing, and turns exceptions into a failed record. Raw tracebacks never reach the user.
- The record is saved after every step, so `GET /api/posts/status/{id}` shows progress live.
- Approval is claimed atomically: clicking twice cannot publish twice.

### Recurring posts (Mode B)

When `/create` gets a `recurrence` (hourly, every 6 hours, every 12 hours, or daily):
1. `ScheduleManager` resolves the start and end dates in **Asia/Kolkata**.
2. It registers an APScheduler `IntervalTrigger` or `CronTrigger`.

Each time the schedule fires, `jobs.py` runs the same Orchestrator workflow. The Topic Selector and the duplicate checker read history, so every run gets a new angle.

---

## 5. How images are made

Image generation is the most involved step. Here is what `image_generator.py` does, in order:

The creative direction is two lists at the top of the file:
- `PLANNER_RULES` tell the text model what to plan.
- `DESIGN_RULES` tell the image model how to draw it.

There are no fixed reference layouts. `PLANNER_RULES` are a structured creative brief: context, three concepts with the best one chosen, specifics, tone and limitations. Each image is therefore designed for its own post. Device screens hold visuals only, and there's no website, footer or watermark on the image. Illustrations skip all of this and contain no text.

1. **Plan the image.** The LLM follows `PLANNER_RULES` and returns:
   - the scene;
   - the headline and subheadline;
   - 3–4 features, each a bold title plus a short description line;
   - the call to action.
2. **Check the words.** Texts with numbers that don't appear in the post are dropped (no invented stats), and the brand name is removed from the image text.
3. **Generate.** The final prompt is the planned scene, the `DESIGN_RULES`, a canvas rule that follows `IMAGE_SIZE` (portrait at `1088x1360`, square at `1024x1024`), the brand colour, a free corner for the logo, and the exact list of words allowed on the image.
4. **Text check.** One low-cost vision call reads the words on the image. Misspelled approved words, or two or more unrequested words, cause **one** regeneration. Anything still wrong becomes a warning on the review screen.
5. **Add the logo.** `media_handler.add_logo` places the site's real logo, small and on a white plate, in the calmest corner.

---

## 6. Publishing and connectors

- Every platform connector implements `BaseConnector`. `MockConnector` implements the same contract and never contacts a real platform.
- `ComposioClient` wraps the Composio v3 SDK:
  - It finds each toolkit's version automatically, unless the version is pinned in `.env`.
  - It sorts errors into **transient** (retried with backoff), **auth** (reconnect needed) and **permanent** (not retried).
- Platform specifics:
  - **Instagram:** create a media container, then publish it.
  - **X:** upload the media, then create the post.
  - **WhatsApp:** only the groups selected in `data/whatsapp_groups.json` are used.
  - **Facebook and Slack:** the user presses "Find Pages" / "Find channels" in Connections; the connector lists what
    the account can post to (`FACEBOOK_LIST_MANAGED_PAGES`, `SLACK_LIST_CONVERSATIONS`) and `DestinationManager`
    saves it per user and brand (`destinations` table). Ticked, turned-on places receive posts, one post each.
    A post or schedule can pick some of them (`channel_ids`: `"slack:C0123"`, `"facebook:<page id>"`); with no
    pick it goes to all of them. Facebook groups are not offered: Meta does not let apps post into groups.
    Facebook posts use the photo-style caption; Slack posts use the chat-style text as plain text.
- `connect_apps.py` runs once, outside the API, to link accounts. The API never handles OAuth tokens.

---

## 7. Storage

- All state is in `data/*.json`, written by `JsonStorage`:
  - writes go to a temporary file and are then renamed (atomic);
  - a cross-process lock prevents clashing writes;
  - a backup is kept, and a corrupted file is recovered from it.
- `HistoryManager` sits on top of storage and answers questions such as "recent posts for this topic" and "recent image concepts".
- Because everything goes through `BaseStorage`, a database could replace JSON later without changing the agents.

---

## 8. Web UI

`frontend/` is a React (Vite) single-page app; `npm run build` makes `frontend/dist`, which FastAPI serves at `/`. It loads no external scripts.

- **Pages:** Create, Posts, Schedules, Connections.
- **Data:** it calls the same `/api/*` endpoints as Swagger, sending the API key the user enters.
- **Safety:**
  - a strict Content-Security-Policy is set in `main.py`;
  - all text is inserted with `textContent`, never as HTML;
  - images load through the protected `/api/media` route.

---

## 9. Cross-cutting rules

| Concern | How it is handled |
|---|---|
| **Secrets** | Loaded only from `.env` as `SecretStr`. The logger redacts tokens. They are never stored in history or returned by the API. `.env` is never committed. |
| **Untrusted URLs** | Website reading, logo downloads and image downloads all go through SSRF checks (no private or internal addresses). There are also size limits, and image types are detected from the bytes. |
| **File paths** | `safe_join` blocks path traversal for uploads and media. |
| **Retries** | Only transient errors are retried. Auth and permanent errors fail fast with a clear message. |
| **Duplicates** | The text is fingerprinted and compared with recent posts. The writer is asked to rewrite if the post is too similar. |
| **Cost** | Token use is counted per agent and per execution (`token_usage.py`). Website and research text are trimmed before reaching the LLM. The image model is `gpt-image-2` (`IMAGE_MODEL`; `gpt-image-1-mini` is the cheaper option), and `IMAGE_QUALITY` can be lowered. |
| **Time** | All user-facing scheduling is in IST (`Asia/Kolkata`). |
| **Publishing** | Posts go only to the platforms, WhatsApp groups, Facebook Pages and Slack channels the user selected. Mocks are used for tests and dry runs. |

---

## 10. Where to change things

| You want to… | Edit |
|---|---|
| Add a social platform | New connector in `app/integrations/`, an enum value in `Platform`, a payload model in `post_schema.py`, a branch in `post_formatter.py`, wiring in `dependencies.py`. A platform with a list to pick from (like Slack) subclasses `ComposioChannelConnector` and is added to `CHANNEL_PLATFORMS` |
| Change the image look | `PLANNER_RULES` and `DESIGN_RULES` at the top of `app/agents/image_generator.py` |
| Change writing tone or style | `content_writer.py` (`PROMOTIONAL_STYLE` / `INFORMATIVE_STYLE`) |
| Change caption or hashtag rules | `caption_generator.py`, `caption_tools.py` |
| Change platform limits | `formatter_tools.py`, `config.py` |
| Change recurrence options | `schedule_schema.py` (`Frequency`) and `schedule_manager.py` |
| Swap JSON for a database | Implement `BaseStorage` and build it in `dependencies.py` |
| Change a setting | `config.py` (then set it in `.env`) |

## Image providers (model-agnostic image generation)

- `app/utils/image_models.py`: the catalogue (providers, models, who can edit) and `normalize_selection`. Add a model here.
- `app/tools/image_tools.py`: the `ImageProvider` interface (`generate_image`, `edit_image`, `supports_image_editing`,
  `supported_aspect_ratios`, `edit_limitation`) and the OpenAI provider.
- `app/tools/image_providers.py`: the Gemini provider, and `ImageProviderRegistry`
  (builds the provider a post chose; `describe()` feeds `GET /api/posts/image-providers`, never with keys).
- The agent (`ImageGeneratorAgent`) is unchanged in shape: it asks the registry for the post's provider. A post stores its
  choice in `preferences.image_provider/image_model` (empty = server default `IMAGE_PROVIDER`/`IMAGE_MODEL`, openai `gpt-image-2`).
  The choice is saved only after a try succeeds; a failed try or a provider without a key is an error, never a silent switch.
- Edit image calls the provider's own edit endpoint. A model that has none would answer 501 with the reason; the UI
  offers a separately labelled "Redraw as a new picture instead". (OpenAI and Gemini models can all edit.)
- Only OpenAI and Gemini are offered. FLUX (`bfl`) and Stability were removed; a saved post that names them loads normally,
  uses the server default from then on, and keeps its old pictures and their history labels. New requests naming them get 422.
- Image versions record which provider/model drew each picture.

## Idea-first, text-first workflow (Steps 3 and 5)

**Step 3 – AI suggests ideas.** Ideas are not a dropdown source. They appear under the topic, website or text the user gave (not for a finished script). Entering a website link or pasting text starts it automatically with 3 ideas. A topic uses a "Suggest 3 ideas" button. The server reads the website first (or the text) and the ideas are based on it. Ideas are optional: "Create post" still works without one. The UI calls `POST /api/posts/ideas` (`IdeaSuggester`, `app/agents/idea_suggester.py`, schemas in `app/schemas/idea_schema.py`). It returns 3–5 ideas (title, description, angle, audience, format, why it could work) from the saved brand profile plus product, objective, audience and channels. Nothing is saved.
- *Generate more ideas* sends the titles already shown as `avoid`, so a new set does not repeat them, and the campaign context is unchanged.
- The API still accepts `own_topic` (empty is rejected with 422, a real topic becomes one structured idea), but the Create page no longer shows a second input: the note box above is where the user writes. Picking an idea adds it to the website note, where it can be described further, and picking another replaces it.
- *Change idea* reopens the list with the current idea highlighted. Only **Continue** unlocks the next step. The chosen idea and campaign fields are stored in `preferences.idea`, `objective`, `audience` and `product`, and they drive the content writer.

**Step 5A – written content first.** A post made from an idea runs with `preferences.stage_images=true`. No image is generated at that stage. Each channel has Main caption, Headline, Description, Hashtags and Call to action, kept within that platform's limits. All of them can be edited, regenerated (`/regenerate-content`) or revised with AI (`/edit-content`). Unsaved edits survive tab switches. `POST /{id}/approve-content` sets `content_approved`. Any later change to the content clears it again.

**Step 5B – image creative (after approval).** Creative types: ad, illustration, infographic, carousel, upload, no image. `POST /{id}/creative-direction` writes an editable visual direction from the approved text. `POST /{id}/regenerate-image` accepts `creative_type` and `direction`, and uses the platform aspect ratio and the existing provider registry (OpenAI and Gemini only). `POST /{id}/remove-image` is "No image". Uploads are validated by type and size, then previewed.
- Publishing is blocked (409) until the content is approved. Instagram also needs an image or a video.
- Carousel: one design system (`CarouselPlan`), several slides, with preview and navigation in the UI. **Only the cover slide is posted by this version**, and the UI and warnings say so.
- The description is the picture description (LinkedIn alt text) and guides the image. It is not appended to the caption. The AI-written description is shared across channels, and per-channel edits are kept.

**Step 5C – video.** The existing optional video feature is reused. The task text for it was cut off, so no separate video workflow was added.

**Create page layout.** The form and the preview are two panes of the same height that scroll on their own, in the same way (the page itself does not scroll on wide screens; on narrow screens it is one column). The image card keeps AI-made types, the user's own image, ad-creative details (offer) and size/model settings in separate groups, and shows only the settings of the chosen type. The bottom action bar holds the review option, "Clear form" and "Create post".
