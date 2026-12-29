"""Agent input/output contracts and execution (posting history) records."""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.input_schema import ContentPreferences, InputType, Platform, PostRequest


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ExecutionStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"  # ready to publish; waiting for the user to approve or discard
    COMPLETED = "COMPLETED"
    PARTIALLY_COMPLETED = "PARTIALLY_COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class PublishStatus(str, Enum):
    PENDING = "PENDING"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"
    UNSUPPORTED = "UNSUPPORTED"
    SKIPPED = "SKIPPED"


class ErrorKind(str, Enum):
    TRANSIENT = "TRANSIENT"
    PERMANENT = "PERMANENT"
    AUTH = "AUTH"
    AMBIGUOUS = "AMBIGUOUS"  # request may have reached the platform; never auto-retried
    UNSUPPORTED = "UNSUPPORTED"


class ExecutionType(str, Enum):
    ONE_TIME = "ONE_TIME"  # Mode A
    SCHEDULED = "SCHEDULED"  # Mode B recurring slot
    AGENT = "AGENT"  # made by the daily posting agent; waits in the feed to be kept or skipped


class StepStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    SKIPPED = "SKIPPED"
    FAILED = "FAILED"


WORKFLOW_STEPS = [
    "analysis",
    "topic_selection",
    "research",
    "content",
    "image",
    "video",
    "captions",
    "formatting",
    "publishing",
]


# ---------------------------------------------------------------------------
# Agent contracts
# ---------------------------------------------------------------------------
class OrchestratorAnalysis(BaseModel):
    """Output of the Orchestrator's own input analysis."""

    original_topic: str = Field(description="Concise topic (3-12 words) the post is about")
    needs_research: bool = Field(description="True when current facts would improve the post")
    summary_of_user_input: str = Field(default="", description="One sentence summary of user-provided material")


class TopicSelection(BaseModel):
    angle: str = Field(description="Specific content angle for this post, clearly within the original topic")
    rationale: str = Field(default="", description="Why this angle is fresh and relevant")
    candidate_angles: list[str] = Field(default_factory=list, description="Other relevant angles considered")
    search_query: str = Field(default="", description="Web search query for researching this angle")


class ResearchFinding(BaseModel):
    fact: str
    source_url: Optional[str] = None
    source_title: Optional[str] = None


class ResearchResult(BaseModel):
    search_performed: bool = False
    search_succeeded: bool = False
    query: str = ""
    summary: str = ""
    findings: list[ResearchFinding] = Field(default_factory=list)
    error: Optional[str] = None


class ResearchSynthesis(BaseModel):
    """LLM output used by the Web Search Agent; facts must come from supplied results."""

    summary: str = ""
    findings: list[ResearchFinding] = Field(default_factory=list)


class ContentDraft(BaseModel):
    headline: str = Field(description="Short hook / first line")
    body: str = Field(description="Main post body in plain text, no markdown")
    key_points: list[str] = Field(default_factory=list)


class ImageStatus(str, Enum):
    GENERATED = "GENERATED"
    UPLOADED_REUSED = "UPLOADED_REUSED"
    SKIPPED = "SKIPPED"
    FAILED = "FAILED"


class ImagePrompt(BaseModel):
    prompt: str = Field(description="Detailed visual description: subject, composition, style, colours, lighting")
    alt_text: str = Field(default="", description="Short accessible description")
    # Text shown on the image (poster style only); kept short so the image model spells it correctly.
    headline: str = Field(default="", description="Headline, at most 8 words")
    subheadline: str = Field(default="", description="Short supporting line, at most 10 words")
    key_points: list[str] = Field(default_factory=list, description="Up to 4 key points, at most 8 words each")
    call_to_action: str = Field(default="", description="Short call to action, at most 4 words")
    concept: str = Field(default="", description="The image idea in one sentence")


class ImageResult(BaseModel):
    status: ImageStatus
    path: Optional[str] = None  # relative to project root, e.g. generated_images/x.png
    mime_type: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    size_bytes: Optional[int] = None
    prompt: Optional[str] = None
    alt_text: Optional[str] = None
    error: Optional[str] = None
    concept: Optional[str] = None  # the idea behind the image
    warnings: list[str] = Field(default_factory=list)  # e.g. a word on the image may be misspelled
    variants: dict[str, str] = Field(default_factory=dict)  # platform -> image path in that platform's shape
    provider: Optional[str] = None  # the image provider / model that drew it (None: an upload)
    model: Optional[str] = None
    slides: list[str] = Field(default_factory=list)  # a carousel: every slide's path (path is the first slide)


class VideoStatus(str, Enum):
    RUNNING = "RUNNING"  # a "Generate video" request for an existing post is in progress
    GENERATED = "GENERATED"
    SKIPPED = "SKIPPED"
    FAILED = "FAILED"


class VideoResult(BaseModel):
    status: VideoStatus
    path: Optional[str] = None  # relative to project root, e.g. generated_videos/x.mp4
    aspect: Optional[str] = None
    duration_seconds: Optional[float] = None
    summary: str = ""
    claims_needing_check: list[str] = Field(default_factory=list)
    cost_usd: Optional[float] = None
    error: Optional[str] = None


class CaptionSet(BaseModel):
    linkedin_caption: str = Field(description="Full LinkedIn post text (without hashtags)")
    whatsapp_message: str = Field(description="Concise WhatsApp message (without hashtags)")
    instagram_caption: str = Field(default="", description="Engaging Instagram caption (without hashtags)")
    twitter_text: str = Field(default="", description="Single tweet under 240 characters (without hashtags)")
    hashtags: list[str] = Field(default_factory=list, description="Relevant hashtags without spaces")
    description: str = Field(default="", description="One plain sentence (under 25 words) that describes the post and its picture")


class CondensedText(BaseModel):
    text: str


class ImageTextRead(BaseModel):
    """Every word visible on a generated image, exactly as drawn (misspellings included)."""

    words: list[str] = Field(default_factory=list)


class LinkedInPayload(BaseModel):
    text: str
    image_path: Optional[str] = None
    image_alt_text: Optional[str] = None
    video_path: Optional[str] = None
    image_text: Optional[str] = None  # text of the separate image post when the video goes out on its own


class WhatsAppPayload(BaseModel):
    text: str
    image_path: Optional[str] = None
    video_path: Optional[str] = None
    image_text: Optional[str] = None
    group_ids: list[str] = Field(default_factory=list)


class InstagramPayload(BaseModel):
    text: str
    image_path: Optional[str] = None  # Instagram needs an image or a video (a reel)
    video_path: Optional[str] = None
    image_text: Optional[str] = None


class TwitterPayload(BaseModel):
    text: str
    image_path: Optional[str] = None
    video_path: Optional[str] = None
    image_text: Optional[str] = None


class FacebookPayload(BaseModel):
    """A Facebook Page post (sent to every chosen Page)."""

    text: str
    image_path: Optional[str] = None
    video_path: Optional[str] = None
    image_text: Optional[str] = None
    channel_ids: list[str] = Field(default_factory=list)  # Page ids this post goes to


class SlackPayload(BaseModel):
    """A Slack message (sent to every chosen channel)."""

    text: str
    image_path: Optional[str] = None
    video_path: Optional[str] = None
    image_text: Optional[str] = None
    channel_ids: list[str] = Field(default_factory=list)  # channel ids this post goes to


class ImageVersion(BaseModel):
    """One picture the user has had for this post (the original, a regeneration, an edit or an upload)."""

    id: str
    label: str
    status: ImageStatus
    path: Optional[str] = None
    variants: dict[str, str] = Field(default_factory=dict)  # platform -> path in that platform's format
    formats: dict[str, str] = Field(default_factory=dict)  # platform -> format name it was made for
    concept: Optional[str] = None
    alt_text: Optional[str] = None
    provider: Optional[str] = None  # which image provider / model made this picture
    model: Optional[str] = None
    slides: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)


class ContentVersion(BaseModel):
    """One version of the post text (the original, a rewrite, an AI edit or the user's own edit)."""

    id: str
    label: str
    headline: Optional[str] = None
    body: Optional[str] = None
    caption: Optional[str] = None
    whatsapp_message: Optional[str] = None
    instagram_caption: Optional[str] = None
    twitter_text: Optional[str] = None
    hashtags: list[str] = Field(default_factory=list)
    texts: dict[str, str] = Field(default_factory=dict)  # platform -> exactly what that platform posts
    description: Optional[str] = None
    descriptions: dict[str, str] = Field(default_factory=dict)  # platform -> its own description when edited
    created_at: datetime = Field(default_factory=utcnow)


class FormattedPayloads(BaseModel):
    linkedin: Optional[LinkedInPayload] = None
    whatsapp: Optional[WhatsAppPayload] = None
    instagram: Optional[InstagramPayload] = None
    twitter: Optional[TwitterPayload] = None
    facebook: Optional[FacebookPayload] = None
    slack: Optional[SlackPayload] = None
    warnings: list[str] = Field(default_factory=list)
    rejected: dict[str, str] = Field(default_factory=dict)  # platform -> validation error
    media_mix: str = "both"  # how a post with an image and a video goes out (ContentPreferences.media_mix)


class DestinationResult(BaseModel):
    destination_id: str  # "linkedin", "whatsapp:<group_id>", "facebook:<page_id>" or "slack:<channel_id>"
    platform: Platform
    target_id: Optional[str] = None
    target_name: Optional[str] = None
    status: PublishStatus = PublishStatus.PENDING
    external_post_id: Optional[str] = None
    error: Optional[str] = None
    error_kind: Optional[ErrorKind] = None
    attempts: int = 0
    needs_verification: bool = False
    idempotency_key: str = ""
    published_at: Optional[datetime] = None
    warnings: list[str] = Field(default_factory=list)


class StepTiming(BaseModel):
    """When one workflow step ran and how long it took (seconds measured with a monotonic clock)."""

    started_at: datetime
    finished_at: Optional[datetime] = None
    seconds: Optional[float] = None
    error: Optional[str] = None  # why the step failed, when it did


class TokenUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    llm_calls: int = 0


# ---------------------------------------------------------------------------
# Workflow trigger + persisted execution record
# ---------------------------------------------------------------------------
class WorkflowTrigger(BaseModel):
    execution_id: str
    execution_type: ExecutionType
    request: PostRequest
    schedule_id: Optional[str] = None
    slot_id: Optional[str] = None
    source_execution_id: Optional[str] = None
    original_topic: Optional[str] = None  # fixed topic for scheduled runs
    scheduled_time: Optional[datetime] = None
    planned_for: Optional[datetime] = None  # agent posts: when it goes out once kept


class RecurringDecision(str, Enum):
    YES = "yes"
    NO = "no"


class FeedState(str, Enum):
    NEW = "new"  # waiting in the feed
    KEPT = "kept"  # queued: published automatically at planned_for
    SKIPPED = "skipped"


class ExecutionRecord(BaseModel):
    execution_id: str
    user_id: Optional[str] = None  # owner; None = saved before accounts existed (the owner account)
    brand_id: Optional[str] = None  # which of the owner's brands; None = their default brand
    execution_type: ExecutionType
    status: ExecutionStatus = ExecutionStatus.PENDING
    schedule_id: Optional[str] = None
    slot_id: Optional[str] = None
    source_execution_id: Optional[str] = None
    topic_id: Optional[str] = None
    original_topic: Optional[str] = None
    topic_key: Optional[str] = None
    input_type: InputType
    website_url: Optional[str] = None  # the website the post is about (after redirects)
    website_title: Optional[str] = None
    content_angle: Optional[str] = None
    angle_reserved_at: Optional[datetime] = None
    generated_content: Optional[str] = None
    content_headline: Optional[str] = None
    content_fingerprint: Optional[str] = None
    image_status: Optional[ImageStatus] = None
    image_path: Optional[str] = None
    image_variants: dict[str, str] = Field(default_factory=dict)  # platform -> image path in that platform's shape
    image_versions: list[ImageVersion] = Field(default_factory=list)  # every picture, newest last (for Revert)
    image_version_id: Optional[str] = None  # which one is in use
    content_versions: list[ContentVersion] = Field(default_factory=list)
    content_version_id: Optional[str] = None
    image_provider: Optional[str] = None  # which image provider / model drew the current picture
    image_model: Optional[str] = None
    image_slides: list[str] = Field(default_factory=list)  # a carousel's slides (empty for a single picture)
    content_approved: bool = False  # Step 5: the user approved the written content (the picture is made after this)
    content_description: Optional[str] = None  # the AI's short description of the post
    content_descriptions: dict[str, str] = Field(default_factory=dict)  # platform -> the user's own edit of it
    image_concept: Optional[str] = None  # so later ads on the topic use a different idea and style
    image_art_style: Optional[str] = None
    uploaded_image: Optional[str] = None
    video_status: Optional[VideoStatus] = None
    video_path: Optional[str] = None
    video_summary: Optional[str] = None
    video_claims_needing_check: list[str] = Field(default_factory=list)
    video_cost_usd: Optional[float] = None
    caption: Optional[str] = None
    whatsapp_message: Optional[str] = None
    instagram_caption: Optional[str] = None
    twitter_text: Optional[str] = None
    hashtags: list[str] = Field(default_factory=list)
    platforms: list[Platform] = Field(default_factory=list)
    whatsapp_group_ids: list[str] = Field(default_factory=list)
    channel_ids: list[str] = Field(default_factory=list)  # Facebook Pages / Slack channels, "<platform>:<id>"
    preferences: ContentPreferences = Field(default_factory=ContentPreferences)
    research_sources: list[ResearchFinding] = Field(default_factory=list)
    scheduled_time: Optional[datetime] = None
    planned_for: Optional[datetime] = None  # agent posts: the time slot it goes out at
    feed_state: Optional[FeedState] = None  # agent posts only
    created_at: datetime = Field(default_factory=utcnow)
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    updated_at: datetime = Field(default_factory=utcnow)
    steps: dict[str, StepStatus] = Field(default_factory=lambda: {s: StepStatus.PENDING for s in WORKFLOW_STEPS})
    step_timings: dict[str, StepTiming] = Field(default_factory=dict)  # step -> when it ran and for how long
    destination_results: list[DestinationResult] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    retry_info: dict[str, int] = Field(default_factory=dict)
    token_usage: dict[str, TokenUsage] = Field(default_factory=dict)  # per workflow step
    token_usage_by_agent: dict[str, TokenUsage] = Field(default_factory=dict)
    total_token_usage: TokenUsage = Field(default_factory=TokenUsage)
    recurring_decision: Optional[RecurringDecision] = None
    request_snapshot: dict[str, Any] = Field(default_factory=dict)
    # Review before posting: the exact payloads shown to the user, published only after approval.
    pending_payloads: Optional[FormattedPayloads] = None
    # A recurring schedule to start once this (first) post is approved and published.
    pending_schedule: Optional[dict[str, Any]] = None


class PostedItem(BaseModel):
    """One destination of an execution; ``post_id`` is the id the platform returned."""

    platform: Platform
    destination_id: str
    target_name: Optional[str] = None
    status: PublishStatus
    post_id: Optional[str] = None
    published_at: Optional[datetime] = None
    error: Optional[str] = None


class PostSummary(BaseModel):
    execution_id: str
    execution_type: ExecutionType
    status: ExecutionStatus
    original_topic: Optional[str] = None
    schedule_id: Optional[str] = None
    created_at: datetime
    finished_at: Optional[datetime] = None
    posts: list[PostedItem] = Field(default_factory=list)

    @classmethod
    def from_record(cls, record: ExecutionRecord) -> "PostSummary":
        return cls(
            execution_id=record.execution_id,
            execution_type=record.execution_type,
            status=record.status,
            original_topic=record.original_topic,
            schedule_id=record.schedule_id,
            created_at=record.created_at,
            finished_at=record.finished_at,
            posts=[
                PostedItem(
                    platform=d.platform,
                    destination_id=d.destination_id,
                    target_name=d.target_name,
                    status=d.status,
                    post_id=d.external_post_id,
                    published_at=d.published_at,
                    error=d.error,
                )
                for d in record.destination_results
            ],
        )


class PostListResponse(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[PostSummary]


class NextAction(BaseModel):
    type: Literal["offer_recurring_schedule"] = "offer_recurring_schedule"
    question: str = "Would you like to schedule recurring posts for this topic?"
    options: list[dict[str, str]] = Field(
        default_factory=lambda: [
            {"value": "yes", "label": "Yes — Create a recurring schedule."},
            {"value": "no", "label": "No — Finish the workflow."},
        ]
    )
    source_execution_id: str
    original_topic: str
    # "yes": POST /api/schedules with this source_execution_id. Next time, a recurring schedule can
    # be chosen up front with the `recurrence` field of POST /api/posts/create.
    endpoint: str = "POST /api/schedules"


class ExecutionResponse(BaseModel):
    execution_id: str
    status: ExecutionStatus
    original_topic: Optional[str] = None
    website_url: Optional[str] = None
    content_angle: Optional[str] = None
    content: Optional[str] = None
    caption: Optional[str] = None
    whatsapp_message: Optional[str] = None
    instagram_caption: Optional[str] = None
    twitter_text: Optional[str] = None
    hashtags: list[str] = Field(default_factory=list)
    image_status: Optional[ImageStatus] = None
    image_path: Optional[str] = None
    video_status: Optional[VideoStatus] = None
    video_path: Optional[str] = None
    video_claims_needing_check: list[str] = Field(default_factory=list)
    destination_results: list[DestinationResult] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    token_usage: dict[str, TokenUsage] = Field(default_factory=dict)
    total_token_usage: TokenUsage = Field(default_factory=TokenUsage)
    next_action: Optional[NextAction] = None

    @classmethod
    def from_record(cls, record: ExecutionRecord) -> "ExecutionResponse":
        next_action = None
        if (
            record.execution_type == ExecutionType.ONE_TIME
            and record.status in (ExecutionStatus.COMPLETED, ExecutionStatus.PARTIALLY_COMPLETED)
            and record.recurring_decision is None
            and record.original_topic
        ):
            next_action = NextAction(source_execution_id=record.execution_id, original_topic=record.original_topic)
        return cls(
            execution_id=record.execution_id,
            status=record.status,
            original_topic=record.original_topic,
            website_url=record.website_url,
            content_angle=record.content_angle,
            content=record.generated_content,
            caption=record.caption,
            whatsapp_message=record.whatsapp_message,
            instagram_caption=record.instagram_caption,
            twitter_text=record.twitter_text,
            hashtags=record.hashtags,
            image_status=record.image_status,
            image_path=record.image_path,
            video_status=record.video_status,
            video_path=record.video_path,
            video_claims_needing_check=record.video_claims_needing_check,
            destination_results=record.destination_results,
            errors=record.errors,
            warnings=record.warnings,
            token_usage=record.token_usage,
            total_token_usage=record.total_token_usage,
            next_action=next_action,
        )
