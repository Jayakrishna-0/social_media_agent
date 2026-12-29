"""Application configuration loaded from environment variables / .env.

All secrets come from the environment. Nothing here has a hardcoded credential.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal, Optional, get_args
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Application -------------------------------------------------------
    app_name: str = "social-media-agent"
    environment: Literal["development", "production", "test"] = "development"
    log_level: str = "INFO"
    api_key: Optional[SecretStr] = Field(default=None, description="X-API-Key required for /api routes")
    allow_insecure_no_auth: bool = False
    rate_limit_per_minute: int = 30
    cors_origins: list[str] = Field(default_factory=list)

    # --- Accounts / login ----------------------------------------------------
    # Signs the login cookie. Blank = a random secret is generated once into data/.session_secret.
    session_secret: Optional[SecretStr] = None
    session_ttl_hours: int = 24 * 14
    session_cookie_secure: bool = False  # set true when served over HTTPS (required in production)
    allow_signup: bool = True
    login_attempts_per_minute: int = 10
    # Email verification: a 6-digit code (OTP) is emailed at sign-up; the account works only after it
    # is entered. Gmail: SMTP_USERNAME = the Gmail address, SMTP_PASSWORD = a 16-character App Password
    # (Google account > Security > 2-Step Verification > App passwords), not the normal password.
    require_email_verification: bool = True
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587  # STARTTLS (465 = SSL from the start)
    smtp_username: Optional[str] = None
    smtp_password: Optional[SecretStr] = None
    smtp_from: Optional[str] = None  # default: SMTP_USERNAME
    smtp_from_name: str = "Social Post Studio"
    smtp_timeout_seconds: float = 20.0
    otp_ttl_minutes: int = 10
    otp_max_attempts: int = 5  # wrong codes before the code stops working (a new one must be sent)
    otp_resend_seconds: int = 60  # minimum wait between two codes for the same account
    connect_actions_per_minute: int = 10  # connect/disconnect per user
    # Connection status is cached per user for this long (the "Check again" button bypasses it).
    connector_status_cache_seconds: int = 30
    # At most this many Composio requests in flight across all users (stays under Composio's rate limit).
    composio_max_concurrency: int = 16

    # --- Database ----------------------------------------------------------
    # PostgreSQL (with pgvector). Set: every record is stored there; empty: data/*.json files.
    database_url: Optional[SecretStr] = None
    database_pool_size: int = Field(default=5, ge=1, le=50)
    # With DATABASE_URL, images/videos/uploads are stored in the database; tools that need a real
    # file get a copy in this cache folder (empty = the system temp folder, outside the project).
    media_cache_dir: Optional[Path] = None
    # Work files outside the project (video work folders, media copies) unused this long are deleted
    work_files_max_age_hours: float = Field(default=24, ge=1)
    # Warnings and errors kept in the app_logs table this many days (0 = keep all)
    app_logs_retention_days: int = Field(default=30, ge=0, le=3650)
    # Meaning-based similarity and search (needs DATABASE_URL). The model runs in-process with
    # sentence-transformers; Google's EmbeddingGemma is gated: accept its license on Hugging Face once.
    embeddings_enabled: bool = True
    embedding_model: str = "google/embeddinggemma-300m"  # a Hugging Face model id or a local folder
    hf_token: Optional[SecretStr] = None  # Hugging Face read token for gated models (else the saved login)
    # cosine similarity at or above which two texts count as "the same thing". Calibrated for
    # EmbeddingGemma on rewrites vs different texts (2026-12-11): post text 0.73+ vs <=0.60, ideas 0.74+
    # vs <=0.50, angles 0.76+ vs <=0.80 (angles share the topic, so that one is set cautiously high).
    # Another model scores on another scale: calibrate again when EMBEDDING_MODEL changes.
    embedding_angle_threshold: float = Field(default=0.82, ge=0, le=1)
    embedding_content_threshold: float = Field(default=0.70, ge=0, le=1)
    embedding_idea_threshold: float = Field(default=0.65, ge=0, le=1)

    # --- Paths -------------------------------------------------------------
    data_dir: Path = PROJECT_ROOT / "data"
    upload_dir: Path = PROJECT_ROOT / "uploads"
    generated_images_dir: Path = PROJECT_ROOT / "generated_images"
    generated_videos_dir: Path = PROJECT_ROOT / "generated_videos"
    video_runs_dir: Path = PROJECT_ROOT / "video_runs"  # Claude Code's working folder per video
    log_dir: Path = PROJECT_ROOT / "logs"

    # --- LLM ---------------------------------------------------------------
    llm_provider: Literal["openai", "ollama"] = "openai"
    openai_api_key: Optional[SecretStr] = None
    openai_base_url: Optional[str] = None
    openai_model: str = "gpt-4.1-mini"
    ollama_host: str = "http://localhost:11434"
    ollama_model: str = "llama3.1"
    llm_temperature: float = 0.7
    llm_timeout_seconds: float = 90.0

    # --- Claude Code (local CLI, used for videos) ----------------------------
    claude_code_model: str = "claude-sonnet-5-5"
    claude_code_cli_path: Optional[str] = None  # default: `claude` found on PATH, else the CLI bundled with the SDK
    # Used by the Claude Code sessions only when Claude Code is not logged in on this machine (e.g. a server):
    # a logged-in Claude Code keeps using its own login, so a local PC is not billed through this key.
    anthropic_api_key: Optional[SecretStr] = None
    claude_code_timeout_seconds: float = 180.0
    # Largest single message the Claude Code CLI may send back. The SDK default (1 MB) is too small
    # when it reads a screenshot or image (sent base64), which killed the whole video session.
    claude_code_max_buffer_mb: int = 32

    # --- Motion-graphics video (Claude Code writes a GSAP film, Node + ffmpeg render it) ----
    video_enabled: bool = True
    video_model: str = "claude-opus-5-5"
    video_effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"
    video_max_turns: int = 60
    video_max_budget_usd: float = 5.0  # the Claude Code session stops above this
    video_timeout_seconds: float = 2400.0  # whole session, renders included
    video_fps: int = 30
    # The video skills ship with the project (skills/), so a server gets them with the code.
    # FILM_SKILL_DIR / SOCIAL_SKILL_DIR in .env can point elsewhere. Run `npm install` in skills/saas-launch-motion/engine.
    film_skill_dir: Path = PROJECT_ROOT / "skills" / "saas-launch-motion"
    # X / LinkedIn clip formats (capability drop, micro-loop, use-case story) on the same engine
    social_skill_dir: Path = PROJECT_ROOT / "skills" / "saas-social-posts"
    video_style: str = "social"  # default style: social | capability_drop | micro_loop | use_case | launch
    video_brand_font: str = "dm-sans"  # @fontsource-variable/<name>; blank = the template font
    brand_dir: Path = PROJECT_ROOT / "config"  # brand.md + approved_claims.md, added to the video prompt
    music_dir: Path = PROJECT_ROOT / "assets" / "music"  # licensed .mp3/.wav beds; empty = silent videos
    icons_dir: Path = PROJECT_ROOT / "assets" / "icons"  # real app icons (SVG) the films may use
    sfx_dir: Path = PROJECT_ROOT / "assets" / "sfx"  # UI sound effects (renderer/make_sfx.py builds the kit)
    # Optional built-in house brand for videos (config/brand.md, approved claims, logo, these pages), used only when a
    # post names it. Off by default: Feed videos use the brand profile, Create videos the post's own website (or none).
    video_product_name: str = ""
    video_screenshot_urls: Annotated[list[str], NoDecode] = []
    video_screenshots_per_page: int = 4
    video_sfx: bool = False  # add sound effects by default (each video can still switch them on or off)
    # Voice-over through the Gemini API (nothing runs or downloads locally).
    gemini_api_key: Optional[SecretStr] = None
    gemini_tts_model: str = "gemini-3.8-flash-tts"
    video_voice: str = "Charon"  # Gemini prebuilt voice; "none" = no voice-over
    video_tts_style: str = ""  # gemini-3.8 TTS reads any prefix aloud: leave empty unless the model supports "Say ...: text"
    video_tts_timeout_seconds: float = 180.0
    # Used automatically when Gemini fails (quota, network): Microsoft neural voices via edge-tts, free, no download
    video_fallback_voice: str = "en-US-AndrewNeural"
    video_fallback_voice_female: str = "en-US-AvaNeural"
    renderer_script: Path = PROJECT_ROOT / "renderer" / "render_film.mjs"

    # --- Image generation --------------------------------------------------
    # The default image model for new posts (each post can pick another one in the UI).
    # IMAGE_PROVIDER: openai | gemini | none. IMAGE_MODEL empty = the provider's default
    # (openai: gpt-image-2). The catalogue of models is app/utils/image_models.py.
    image_provider: Literal["openai", "gemini", "none"] = "openai"
    image_model: Optional[str] = None
    gemini_image_base_url: str = "https://generativelanguage.googleapis.com"
    image_timeout_seconds: float = 180.0  # one image request
    image_size: str = "1024x1024"
    # gpt-image models: low | medium | high | auto. Cost rises steeply with quality; "medium" is the
    # balance for ads (text and the real logo are composited/kept short). Use "high" only when needed.
    image_quality: Literal["auto", "low", "medium", "high"] = "medium"
    # Read the words on a generated image and regenerate once if one is misspelled (one small vision call).
    image_text_check: bool = True
    # --- Web search --------------------------------------------------------
    search_provider: Literal["tavily", "serpapi", "none"] = "tavily"
    tavily_api_key: Optional[SecretStr] = None
    serpapi_api_key: Optional[SecretStr] = None
    search_max_results: int = 5

    # --- Connectors / Composio ---------------------------------------------
    connector_mode: Literal["composio", "mock"] = "composio"
    composio_api_key: Optional[SecretStr] = None
    composio_user_id: str = "default"
    # Pinned toolkit versions, e.g. "linkedin:20260924_00,whatsapp:20261023_00".
    # Composio refuses manual execution against 'latest' unless explicitly allowed.
    composio_toolkit_versions: str = ""
    composio_allow_latest_toolkits: bool = False
    composio_timeout_seconds: float = 60.0
    linkedin_connected_account_id: Optional[str] = None
    whatsapp_connected_account_id: Optional[str] = None
    linkedin_auth_config_id: Optional[str] = None
    whatsapp_auth_config_id: Optional[str] = None
    # Action slugs are configuration, verified against the live schema at runtime.
    linkedin_post_action: str = "LINKEDIN_CREATE_LINKED_IN_POST"
    linkedin_profile_action: str = "LINKEDIN_GET_MY_INFO"
    linkedin_upload_video_action: str = "LINKEDIN_UPLOAD_VIDEO"
    linkedin_video_post_action: str = "LINKEDIN_CREATE_VIDEO_POST"
    linkedin_get_videos_action: str = "LINKEDIN_GET_VIDEOS"
    linkedin_author_urn: Optional[str] = None
    linkedin_visibility: Literal["PUBLIC", "CONNECTIONS", "LOGGED_IN"] = "PUBLIC"
    whatsapp_send_text_action: str = "WHATSAPP_SEND_MESSAGE"
    whatsapp_send_media_action: str = "WHATSAPP_SEND_MEDIA"
    whatsapp_list_groups_action: str = "WHATSAPP_LIST_GROUPS"
    whatsapp_phone_numbers_action: str = "WHATSAPP_GET_PHONE_NUMBERS"
    # Optional pins. Normally empty: the connected account, LinkedIn author and WhatsApp sender
    # phone_number_id are discovered from Composio automatically.
    whatsapp_phone_number_id: Optional[str] = None
    # Instagram (Business/Creator accounts only; every post needs an image). Verified against the
    # live Composio schemas (instagram 20261101_00): create a media container, then publish it.
    instagram_connected_account_id: Optional[str] = None
    instagram_auth_config_id: Optional[str] = None
    instagram_create_media_action: str = "INSTAGRAM_POST_IG_USER_MEDIA"
    instagram_publish_action: str = "INSTAGRAM_POST_IG_USER_MEDIA_PUBLISH"
    instagram_user_info_action: str = "INSTAGRAM_GET_USER_INFO"
    instagram_user_id: Optional[str] = None  # optional pin; discovered via INSTAGRAM_GET_USER_INFO
    # Twitter / X (Composio has no managed OAuth for X: connect with your own X developer app).
    twitter_connected_account_id: Optional[str] = None
    twitter_auth_config_id: Optional[str] = None
    twitter_post_action: str = "TWITTER_CREATION_OF_A_POST"
    twitter_upload_media_action: str = "TWITTER_UPLOAD_MEDIA"
    twitter_upload_video_action: str = "TWITTER_UPLOAD_LARGE_MEDIA"  # chunked upload: the one that takes MP4
    twitter_media_status_action: str = "TWITTER_GET_MEDIA_UPLOAD_STATUS"
    video_processing_timeout_seconds: float = 300.0  # wait for LinkedIn/X/Instagram to finish processing a video
    twitter_max_chars: int = 280  # weighted length; raise for X Premium accounts
    # Facebook Pages (Meta does not let apps post into groups). Composio-managed login. Verified against the
    # live Composio schemas (facebook 20261211_01).
    facebook_connected_account_id: Optional[str] = None
    facebook_auth_config_id: Optional[str] = None
    facebook_list_pages_action: str = "FACEBOOK_LIST_MANAGED_PAGES"
    facebook_post_action: str = "FACEBOOK_CREATE_POST"
    facebook_photo_action: str = "FACEBOOK_CREATE_PHOTO_POST"
    # Slack channels. Composio-managed login. Verified against the live Composio schemas (slack 20261211_01).
    slack_connected_account_id: Optional[str] = None
    slack_auth_config_id: Optional[str] = None
    slack_list_channels_action: str = "SLACK_LIST_CONVERSATIONS"
    slack_post_action: str = "SLACK_SEND_MESSAGE"
    slack_post_action_fallback: str = "SLACK_CHAT_POST_MESSAGE"  # used when the first is not offered
    slack_upload_action: str = "SLACK_UPLOAD_OR_CREATE_A_FILE_IN_SLACK"
    # Base URL under which generated_images/ and uploads/ are publicly reachable (needed
    # for WhatsApp media sends that only accept a public link).
    public_media_base_url: Optional[str] = None

    # --- Scheduler ---------------------------------------------------------
    default_timezone: str = "Asia/Kolkata"
    scheduler_enabled: bool = True
    scheduler_misfire_grace_seconds: int = 900
    scheduler_overlap_wait_seconds: int = 1800

    # --- Reliability -------------------------------------------------------
    retry_max_attempts: int = 2
    retry_base_delay_seconds: float = 1.0
    retry_max_delay_seconds: float = 30.0
    content_similarity_threshold: float = 0.55
    angle_similarity_threshold: float = 0.6
    max_content_regenerations: int = 2
    # Feed: how many drafts are made at the same time (1 = one after another). Same tokens, shorter wait.
    feed_parallel_drafts: int = Field(default=2, ge=1, le=4)
    history_lookback: int = 30

    # --- Uploads -----------------------------------------------------------
    max_upload_mb: int = 8
    # Days a post's original image/video files are kept after their last use; the post itself
    # (text, destinations, a small preview) is kept forever. 0 = never delete media.
    # Read by the media cleanup job (planned, not built yet).
    media_retention_days: int = Field(default=90, ge=0, le=3650)

    @field_validator("*", mode="before")
    @classmethod
    def _blank_is_unset(cls, v, info: ValidationInfo):
        """`KEY=` left blank in .env means "not set" for optional fields (keys, ids, pins)."""
        if isinstance(v, str) and not v.strip():
            field = cls.model_fields.get(info.field_name)
            if field is not None and type(None) in get_args(field.annotation):
                return None
        return v

    @field_validator("image_provider", mode="before")
    @classmethod
    def _removed_image_provider(cls, v):
        """IMAGE_PROVIDER=bfl or stability (removed) falls back to the default instead of stopping the server."""
        return "openai" if isinstance(v, str) and v.strip().lower() in ("bfl", "stability") else v

    @field_validator("video_screenshot_urls", mode="before")
    @classmethod
    def _comma_list(cls, v):
        """.env lists are plain comma-separated values: `A, B` (blank = empty list)."""
        if isinstance(v, str):
            return [part.strip() for part in v.split(",") if part.strip()]
        return v

    @field_validator("default_timezone")
    @classmethod
    def _valid_tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Unknown timezone: {v}") from exc
        return v

    @property
    def toolkit_versions(self) -> dict[str, str]:
        versions: dict[str, str] = {}
        for part in self.composio_toolkit_versions.split(","):
            if ":" in part:
                toolkit, version = part.split(":", 1)
                versions[toolkit.strip().lower()] = version.strip()
        return versions

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def uses_database(self) -> bool:
        return bool(self.database_url and self.database_url.get_secret_value().strip())

    def ensure_directories(self) -> None:
        dirs = [self.data_dir, self.upload_dir, self.generated_images_dir, self.generated_videos_dir, self.log_dir]
        for path in dirs:
            # with PostgreSQL nothing is created in the project: records and logs are in the database, and
            # the media folders are moved to the temp cache (dependencies.configure_media) before use
            if self.uses_database and (path.resolve() == PROJECT_ROOT or PROJECT_ROOT in path.resolve().parents):
                continue
            path.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    return Settings()
