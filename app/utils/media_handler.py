"""Image validation (content sniffing, not client MIME), storage and SSRF-safe downloads."""
from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin

import httpx
from PIL import Image, UnidentifiedImageError

from app.utils.file_handler import UnsafeURLError, safe_join, unique_filename, validate_public_url

ALLOWED_FORMATS = {"JPEG": ("image/jpeg", "jpg"), "PNG": ("image/png", "png"), "WEBP": ("image/webp", "webp")}
MAX_PIXELS = 40_000_000
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


class InvalidImageError(ValueError):
    pass


@dataclass
class ImageInfo:
    mime_type: str
    extension: str
    width: int
    height: int
    size_bytes: int


def inspect_image_bytes(data: bytes, max_bytes: int) -> ImageInfo:
    if not data:
        raise InvalidImageError("Empty file")
    if len(data) > max_bytes:
        raise InvalidImageError(f"Image exceeds {max_bytes // (1024 * 1024)} MB limit")
    try:
        with Image.open(io.BytesIO(data)) as img:
            fmt = img.format
            img.verify()
        with Image.open(io.BytesIO(data)) as img:  # verify() invalidates the object; reopen for size
            width, height = img.size
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise InvalidImageError("File is not a valid image") from exc
    if fmt not in ALLOWED_FORMATS:
        raise InvalidImageError(f"Unsupported image format {fmt}; allowed: JPEG, PNG, WEBP")
    mime, ext = ALLOWED_FORMATS[fmt]
    return ImageInfo(mime, ext, width, height, len(data))


def save_image_bytes(data: bytes, directory: Path, max_bytes: int, prefix: str = "") -> tuple[Path, ImageInfo]:
    info = inspect_image_bytes(data, max_bytes)
    directory.mkdir(parents=True, exist_ok=True)
    path = safe_join(directory, unique_filename(info.extension, prefix))
    path.write_bytes(data)
    return path, info


LOGO_MAX = (0.15, 0.08)  # max logo size as a fraction of image width/height: small but legible
CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")


def _corner_box(corner: str, size: tuple[int, int], box: tuple[int, int], margin: int) -> tuple[int, int]:
    width, height = size
    x = margin if "left" in corner else width - margin - box[0]
    y = margin if "top" in corner else height - margin - box[1]
    return x, y


def _busyness(canvas: Image.Image, origin: tuple[int, int], box: tuple[int, int]) -> float:
    """How much is going on in a region (edges + contrast). Text and faces score high, plain areas low."""
    from PIL import ImageFilter, ImageStat

    x, y = origin
    region = canvas.crop((x, y, x + box[0], y + box[1])).convert("L")
    edges = ImageStat.Stat(region.filter(ImageFilter.FIND_EDGES)).mean[0]
    return edges * 2 + ImageStat.Stat(region).stddev[0]


def add_logo(image_bytes: bytes, logo: Image.Image, preferred: str = "top-left", corners: tuple[str, ...] = CORNERS) -> bytes:
    """Place the brand's real logo small in the calmest corner (the preferred one unless it is busy).

    The logo sits on a soft white rounded plate so it stays legible on any background. Returns PNG bytes.
    """
    from PIL import ImageDraw

    with Image.open(io.BytesIO(image_bytes)) as base:
        canvas = base.convert("RGBA")
    width, height = canvas.size
    margin, pad = int(width * 0.03), max(4, int(width * 0.012))
    mark = logo.copy()
    mark.thumbnail((int(width * LOGO_MAX[0]), int(height * LOGO_MAX[1])), Image.LANCZOS)
    plate = (mark.width + 2 * pad, mark.height + 2 * pad)

    # Never cover the headline or a face: compare the corners and avoid busy ones.
    scores = {c: _busyness(canvas, _corner_box(c, canvas.size, plate, margin), plate) for c in corners}
    calmest = min(scores, key=scores.get)
    corner = preferred if preferred in scores and scores[preferred] <= scores[calmest] * 1.15 + 1 else calmest

    x, y = _corner_box(corner, canvas.size, plate, margin)
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(overlay).rounded_rectangle(
        (x, y, x + plate[0], y + plate[1]), radius=int(min(plate) * 0.3), fill=(255, 255, 255, 230)
    )
    overlay.alpha_composite(mark, (x + pad, y + pad))
    out = io.BytesIO()
    Image.alpha_composite(canvas, overlay).save(out, format="PNG", optimize=True)
    return out.getvalue()


def fit_to_size(image_bytes: bytes, width: int, height: int) -> bytes:
    """Return the image at exactly width x height without cropping any of it.

    Used when the image model could only produce a different shape (e.g. 1024x1536 for a 1088x1360 request):
    the whole picture is kept and the extra space is filled with a blurred, enlarged copy of it. Returns PNG bytes.
    """
    from PIL import ImageFilter

    with Image.open(io.BytesIO(image_bytes)) as src:
        img = src.convert("RGB")
    if img.size == (width, height):
        return image_bytes
    background = img.resize((width, height), Image.LANCZOS).filter(ImageFilter.GaussianBlur(radius=max(width, height) // 25))
    scale = min(width / img.width, height / img.height)
    fitted = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))), Image.LANCZOS)
    background.paste(fitted, ((width - fitted.width) // 2, (height - fitted.height) // 2))
    out = io.BytesIO()
    background.save(out, format="PNG", optimize=True)
    return out.getvalue()


def _cover(img: Image.Image, width: int, height: int) -> Image.Image:
    """Centre-crop to the shape width:height (never stretched), then scale to exactly width x height."""
    target = width / height
    if img.width / img.height > target:  # too wide: trim the sides
        crop_w, crop_h = round(img.height * target), img.height
    else:  # too tall: trim top and bottom
        crop_w, crop_h = img.width, round(img.width / target)
    left, top = (img.width - crop_w) // 2, (img.height - crop_h) // 2
    return img.crop((left, top, left + crop_w, top + crop_h)).resize((width, height), Image.LANCZOS)


def cover_to_size(image_bytes: bytes, width: int, height: int) -> bytes:
    """A picture the user uploaded, cropped to exactly width x height (the preview shows this crop). JPEG bytes."""
    with Image.open(io.BytesIO(image_bytes)) as src:
        img = _cover(src.convert("RGB"), width, height)
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=92, optimize=True)
    return out.getvalue()


def ensure_size(image_bytes: bytes, width: int, height: int) -> bytes:
    """A generated picture at exactly width x height, without stretching.

    Nearly the right shape (the model's size was snapped to a multiple of 16): scaled, with a sliver trimmed.
    A different shape: the whole picture is kept and the rest is filled (fit_to_size). PNG bytes.
    """
    with Image.open(io.BytesIO(image_bytes)) as src:
        if src.size == (width, height):
            return image_bytes
        img = src.convert("RGB")
    if abs((img.width / img.height) / (width / height) - 1) <= 0.03:
        out = io.BytesIO()
        _cover(img, width, height).save(out, format="PNG", optimize=True)
        return out.getvalue()
    return fit_to_size(image_bytes, width, height)


def convert_for_platform(path: Path, max_bytes: int, allowed_mimes: set[str], max_side: int = 4096) -> Path:
    """Return a path to a copy of the image re-encoded as JPEG when the original is not acceptable."""
    data = path.read_bytes()
    info = inspect_image_bytes(data, max(max_bytes, len(data)))
    if info.mime_type in allowed_mimes and info.size_bytes <= max_bytes and max(info.width, info.height) <= max_side:
        return path
    with Image.open(path) as img:
        img = img.convert("RGB")
        img.thumbnail((max_side, max_side))
        for quality in (90, 80, 70, 60, 50):
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=quality, optimize=True)
            if buf.tell() <= max_bytes:
                out = safe_join(path.parent, unique_filename("jpg", "conv_"))
                out.write_bytes(buf.getvalue())
                return out
    raise InvalidImageError("Image could not be reduced below the platform size limit")


async def safe_download(url: str, max_bytes: int, timeout: float = 30.0, max_redirects: int = 3) -> bytes:
    """Download with SSRF checks on every hop and a hard size cap."""
    current = url
    async with httpx.AsyncClient(follow_redirects=False, timeout=timeout) as client:
        for _ in range(max_redirects + 1):
            validate_public_url(current)
            async with client.stream("GET", current) as resp:
                if resp.is_redirect:
                    location = resp.headers.get("location")
                    if not location:
                        raise UnsafeURLError("Redirect without location")
                    current = urljoin(current, location)
                    continue
                resp.raise_for_status()
                chunks, total = [], 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise InvalidImageError("Downloaded file exceeds size limit")
                    chunks.append(chunk)
                return b"".join(chunks)
    raise UnsafeURLError("Too many redirects")
