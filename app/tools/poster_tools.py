"""Publishing service used by the Poster Agent.

Guarantees:
* every destination (LinkedIn, Instagram, X, each WhatsApp group, each Facebook Page and Slack channel) is
  processed independently and concurrently;
* a destination is PUBLISHED only when its connector reports platform confirmation;
* transient failures are retried with backoff; auth/validation failures are not;
* ambiguous failures (timeouts after sending) are never retried automatically and are flagged
  ``needs_verification``; an idempotency key blocks re-publishing the same destination.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional

from app.integrations.base_connector import BaseConnector
from app.integrations.destination_manager import DestinationManager, noun
from app.integrations.whatsapp_group_manager import WhatsAppGroupManager
from app.schemas.input_schema import CHANNEL_PLATFORMS, Platform, channels_for
from app.schemas.post_schema import DestinationResult, ErrorKind, FormattedPayloads, PublishStatus, utcnow
from app.storage.history_manager import HistoryManager
from app.utils.file_handler import UnsafePathError, resolve_media
from app.utils.logger import get_logger
from app.utils.retry_handler import RetryPolicy

log = get_logger(__name__)


@dataclass
class PublishTarget:
    platform: Platform
    destination_id: str
    text: str
    image_path: Optional[Path]
    target_id: Optional[str] = None
    target_name: Optional[str] = None
    video_path: Optional[Path] = None
    reply_to: Optional[str] = None  # destination id of the post this one replies under (X thread), published first


def split_media(target: PublishTarget, mix: str, image_text: Optional[str], replies: bool) -> list[PublishTarget]:
    """A post with both an image and a video. LinkedIn and X allow one of them per post, so (mix "both" / "reply")
    the video goes out as the post and the image as a second post with its own text; on X with "reply" the image
    goes in a reply under the video post. "video_only" / "image_only" (one alternate scheduled run) keep one."""
    if target.image_path is None or target.video_path is None:
        return [target]
    if mix == "video_only":
        return [replace(target, image_path=None)]
    if mix == "image_only":
        return [replace(target, video_path=None)]
    video = replace(target, image_path=None)
    image = replace(target, destination_id=f"{target.destination_id}:image", video_path=None, text=image_text or target.text,
                    reply_to=target.destination_id if mix == "reply" and replies else None)
    return [video, image]


class PublishingService:
    def __init__(
        self,
        connectors: dict[Platform, BaseConnector],
        history: HistoryManager,
        group_manager: WhatsAppGroupManager,
        policy: RetryPolicy,
        media_dirs: list[Path],
        destinations: Optional[DestinationManager] = None,
    ):
        self.connectors = connectors
        self.history = history
        self.group_manager = group_manager
        self.policy = policy
        self.media_dirs = media_dirs
        self.destinations = destinations or DestinationManager(history.storage, connectors)

    def _resolve_image(self, relative: Optional[str]) -> Optional[Path]:
        if not relative:
            return None
        try:
            path = resolve_media(relative, self.media_dirs)
        except UnsafePathError:
            log.error("Refusing to publish image outside media directories: %s", relative)
            return None
        return path if path.is_file() else None

    async def _finalize(self, execution_id: str, result: DestinationResult) -> DestinationResult:
        await self.history.record_destination(execution_id, result)
        return result

    async def build_targets(
        self, execution_id: str, payloads: FormattedPayloads, platforms: list[Platform], group_ids: list[str],
        channel_ids: Optional[list[str]] = None,
    ) -> tuple[list[PublishTarget], list[DestinationResult]]:
        targets: list[PublishTarget] = []
        immediate: list[DestinationResult] = []

        def immediate_result(platform: Platform, dest_id: str, status: PublishStatus, error: str, target_id=None, kind=None):
            immediate.append(
                DestinationResult(
                    destination_id=dest_id,
                    platform=platform,
                    target_id=target_id,
                    status=status,
                    error=error,
                    error_kind=kind,
                    idempotency_key=f"{execution_id}:{dest_id}",
                )
            )

        # platforms with a single destination (the connected account's own feed)
        single = {Platform.LINKEDIN: payloads.linkedin, Platform.INSTAGRAM: payloads.instagram, Platform.TWITTER: payloads.twitter}
        for platform in platforms:
            if platform.value in payloads.rejected:
                immediate_result(platform, platform.value, PublishStatus.FAILED, payloads.rejected[platform.value], kind=ErrorKind.PERMANENT)
                continue
            if platform not in self.connectors:
                immediate_result(platform, platform.value, PublishStatus.UNSUPPORTED, "No connector configured", kind=ErrorKind.UNSUPPORTED)
                continue
            if single.get(platform):
                payload = single[platform]
                target = PublishTarget(
                    platform, platform.value, payload.text, self._resolve_image(payload.image_path),
                    video_path=self._resolve_image(payload.video_path),
                )
                targets.extend(split_media(target, payloads.media_mix, payload.image_text, platform == Platform.TWITTER))
            elif platform == Platform.WHATSAPP and payloads.whatsapp:
                if not group_ids:
                    immediate_result(platform, "whatsapp", PublishStatus.SKIPPED, "No WhatsApp groups selected")
                    continue
                groups, rejected = await self.group_manager.resolve_targets(group_ids)
                for gid, reason in rejected.items():
                    immediate_result(platform, f"whatsapp:{gid}", PublishStatus.SKIPPED, reason, target_id=gid)
                image = self._resolve_image(payloads.whatsapp.image_path)
                video = self._resolve_image(payloads.whatsapp.video_path)
                for group in groups:
                    target = PublishTarget(
                        platform, f"whatsapp:{group.group_id}", payloads.whatsapp.text, image, group.group_id, group.name, video
                    )
                    targets.extend(split_media(target, payloads.media_mix, payloads.whatsapp.image_text, False))
            elif platform in CHANNEL_PLATFORMS and getattr(payloads, platform.value, None) is not None:
                payload = getattr(payloads, platform.value)
                wanted = channels_for(platform, channel_ids or []) or list(payload.channel_ids)
                if not wanted:
                    immediate_result(platform, platform.value, PublishStatus.SKIPPED,
                                     f"No {platform.value.title()} {noun(platform, 2)} selected")
                    continue
                places, rejected = await self.destinations.resolve_targets(platform, wanted)
                for destination_id, reason in rejected.items():
                    immediate_result(platform, f"{platform.value}:{destination_id}", PublishStatus.SKIPPED, reason,
                                     target_id=destination_id)
                image = self._resolve_image(payload.image_path)
                video = self._resolve_image(payload.video_path)
                for place in places:
                    target = PublishTarget(platform, f"{platform.value}:{place.destination_id}", payload.text, image,
                                           place.destination_id, place.name, video)
                    targets.extend(split_media(target, payloads.media_mix, payload.image_text, False))
        return targets, immediate

    async def publish(
        self, execution_id: str, payloads: FormattedPayloads, platforms: list[Platform], group_ids: list[str],
        channel_ids: Optional[list[str]] = None,
    ) -> list[DestinationResult]:
        targets, immediate = await self.build_targets(execution_id, payloads, platforms, group_ids, channel_ids)
        for result in immediate:
            await self._finalize(execution_id, result)
        first = [t for t in targets if t.reply_to is None]
        published = list(await asyncio.gather(*(self._publish_one(execution_id, t) for t in first)))
        # replies (X: the image under the video post) need the parent's post id, so they go second
        by_dest = {r.destination_id: r for r in published}
        for t in (t for t in targets if t.reply_to is not None):
            parent = by_dest.get(t.reply_to)
            parent_id = parent.external_post_id if parent and parent.status == PublishStatus.PUBLISHED else None
            published.append(await self._publish_one(execution_id, t, reply_to=parent_id))
        return immediate + published

    async def _publish_one(self, execution_id: str, target: PublishTarget, reply_to: Optional[str] = None) -> DestinationResult:
        key = f"{execution_id}:{target.destination_id}"
        prior = await self.history.find_destination(key)
        if prior and (prior.status == PublishStatus.PUBLISHED or prior.needs_verification):
            log.info("Skipping %s: already %s (idempotency key %s)", target.destination_id, prior.status.value, key)
            return prior

        result = DestinationResult(
            destination_id=target.destination_id,
            platform=target.platform,
            target_id=target.target_id,
            target_name=target.target_name,
            status=PublishStatus.PENDING,
            idempotency_key=key,
        )
        await self.history.record_destination(execution_id, result)
        connector = self.connectors[target.platform]
        send_video = target.video_path is not None and getattr(connector, "supports_video", False)
        if target.video_path is not None and not send_video:
            result.warnings.append(
                f"Video not attached: video upload to {target.platform.value} is not implemented yet, so the post went out with its image"
            )

        if target.reply_to is not None and reply_to is None:
            result.warnings.append("Posted on its own: the video post it should reply under was not published")
        while True:
            result.attempts += 1
            try:
                if reply_to is not None:
                    outcome = await connector.publish(target.text, target.image_path, target.target_id, reply_to=reply_to)
                elif send_video:
                    outcome = await connector.publish(target.text, target.image_path, target.target_id, video_path=target.video_path)
                else:
                    outcome = await connector.publish(target.text, target.image_path, target.target_id)
            except Exception as exc:  # unknown failure mid-request: treat as ambiguous, never auto-retry
                log.exception("Connector raised during publish to %s", target.destination_id)
                result.status = PublishStatus.FAILED
                result.error = f"Unexpected connector error: {exc.__class__.__name__}"
                result.error_kind = ErrorKind.AMBIGUOUS
                result.needs_verification = True
                break
            result.warnings = list(dict.fromkeys(result.warnings + outcome.warnings))
            if outcome.status == PublishStatus.PUBLISHED:
                result.status = PublishStatus.PUBLISHED
                result.external_post_id = outcome.external_post_id
                result.published_at = utcnow()
                result.error = result.error_kind = None
                break
            result.status = outcome.status
            result.error = outcome.error
            result.error_kind = outcome.error_kind
            if outcome.error_kind == ErrorKind.TRANSIENT and result.attempts < self.policy.max_attempts:
                await asyncio.sleep(self.policy.delay_for(result.attempts))
                continue
            if outcome.error_kind == ErrorKind.AMBIGUOUS:
                result.needs_verification = True
            if outcome.status == PublishStatus.PENDING:  # connectors must not leave PENDING
                result.status = PublishStatus.FAILED
            break

        log.info(
            "Destination %s -> %s (attempts=%d, id=%s)",
            target.destination_id,
            result.status.value,
            result.attempts,
            result.external_post_id,
        )
        return await self._finalize(execution_id, result)
