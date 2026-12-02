import math
from datetime import UTC, datetime
from pathlib import PurePosixPath

from telethon import types, utils


def iso_date(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def positive(value):
    if isinstance(value, (int, float)) and value > 0 and math.isfinite(value):
        return value
    return None


def photo_info(photo) -> tuple[int | None, int | None, int | None, bool]:
    ordinary = []
    thumbnails = []
    for size in photo.sizes:
        if isinstance(size, (types.PhotoSize, types.PhotoSizeProgressive, types.PhotoCachedSize)):
            width, height = positive(size.w), positive(size.h)
            byte_count = getattr(size, "size", None)
            if isinstance(size, types.PhotoSizeProgressive):
                byte_count = max(size.sizes, default=0)
            elif isinstance(size, types.PhotoCachedSize):
                byte_count = len(size.bytes)
            if width and height:
                ordinary.append((width, height, positive(byte_count)))
                thumbnails.append(size)
        elif isinstance(size, types.PhotoStrippedSize):
            thumbnails.append(size)
    dimensions = max(ordinary, key=lambda item: item[0] * item[1], default=(None, None, None))
    return *dimensions, len(thumbnails) > 1 or any(
        isinstance(size, types.PhotoStrippedSize) for size in thumbnails
    )


def document_info(document) -> dict:
    attributes = document.attributes
    video = next((a for a in attributes if isinstance(a, types.DocumentAttributeVideo)), None)
    audio = next((a for a in attributes if isinstance(a, types.DocumentAttributeAudio)), None)
    image = next((a for a in attributes if isinstance(a, types.DocumentAttributeImageSize)), None)
    name = next(
        (a.file_name for a in attributes if isinstance(a, types.DocumentAttributeFilename)), None
    )
    mime = (document.mime_type or "").lower() or None
    extension = PurePosixPath(name.replace("\\", "/")).suffix.lstrip(".").lower() if name else None
    if any(
        isinstance(a, (types.DocumentAttributeSticker, types.DocumentAttributeCustomEmoji))
        for a in attributes
    ):
        kind = "sticker"
    elif video and video.round_message:
        kind = "round_video"
    elif audio and audio.voice:
        kind = "voice"
    elif mime == "image/gif" or any(
        isinstance(a, types.DocumentAttributeAnimated) for a in attributes
    ):
        kind = "animation"
    elif (
        video
        or (mime or "").startswith("video/")
        or extension in {"mp4", "mov", "mkv", "webm", "avi", "m4v"}
    ):
        kind = "video"
    elif audio or (mime or "").startswith("audio/"):
        kind = "audio"
    elif (mime or "").startswith("image/"):
        kind = "photo"
    elif mime == "application/pdf" or extension == "pdf":
        kind = "pdf"
    elif extension in {"rar", "zip", "7z", "tar", "gz", "bz2", "xz", "tgz"} or mime in {
        "application/zip",
        "application/x-7z-compressed",
        "application/vnd.rar",
        "application/x-rar-compressed",
        "application/gzip",
        "application/x-tar",
    }:
        kind = "archive"
    else:
        kind = "document"
    dimensions = video or image
    duration = getattr(video or audio, "duration", None)
    return {
        "media_type": kind,
        "telegram_document_id": document.id,
        "file_name": name,
        "file_size": positive(document.size),
        "duration": float(duration)
        if duration is not None and math.isfinite(duration) and duration >= 0
        else None,
        "width": positive(getattr(dimensions, "w", None)),
        "height": positive(getattr(dimensions, "h", None)),
        "mime_type": mime,
        "extension": extension or None,
        "thumbnail_available": any(
            isinstance(
                thumb,
                (
                    types.PhotoSize,
                    types.PhotoSizeProgressive,
                    types.PhotoCachedSize,
                    types.PhotoStrippedSize,
                ),
            )
            for thumb in (document.thumbs or [])
        ),
        "document_attributes": [
            {
                key: value
                for key, value in attr.to_dict().items()
                if isinstance(value, (str, float, int, bool))
            }
            for attr in attributes
        ],
    }


def metadata(message, *, forum: bool = False) -> dict | None:
    attachment = getattr(message, "media", None)
    if isinstance(attachment, types.MessageMediaDocument) and isinstance(
        attachment.document, types.Document
    ):
        values = document_info(attachment.document)
    elif isinstance(attachment, types.MessageMediaPhoto) and isinstance(
        attachment.photo, types.Photo
    ):
        width, height, size, thumbnail = photo_info(attachment.photo)
        values = {
            "media_type": "photo",
            "telegram_document_id": attachment.photo.id,
            "file_size": size,
            "width": width,
            "height": height,
            "mime_type": "image/jpeg",
            "extension": "jpg",
            "thumbnail_available": thumbnail,
        }
    elif isinstance(attachment, (types.MessageMediaDocument, types.MessageMediaPhoto)):
        return None
    elif isinstance(
        attachment,
        (
            types.MessageMediaContact,
            types.MessageMediaGeo,
            types.MessageMediaGeoLive,
            types.MessageMediaVenue,
            types.MessageMediaPoll,
            types.MessageMediaDice,
            types.MessageMediaGame,
            types.MessageMediaPaidMedia,
            types.MessageMediaUnsupported,
        ),
    ):
        values = {"media_type": "other"}
    else:
        return None
    reply = getattr(message, "reply_to", None)
    topic = None
    if forum:
        topic = 1
        if reply and getattr(reply, "forum_topic", False):
            topic = (
                getattr(reply, "reply_to_top_id", None)
                or getattr(reply, "reply_to_msg_id", None)
                or 1
            )
    sender = getattr(message, "sender", None)
    body = getattr(message, "message", None) or None
    return {
        "message_id": message.id,
        "sender_id": getattr(message, "sender_id", None),
        "sender_name": (utils.get_display_name(sender) if sender else None)
        or getattr(message, "post_author", None),
        "topic_id": topic,
        "message_date": iso_date(message.date),
        "caption": body,
        "message_text": body,
        "protected": bool(getattr(message, "noforwards", False))
        or bool(getattr(attachment, "ttl_seconds", None)),
        **values,
    }
