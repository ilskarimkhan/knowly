"""Optional, local presentation hints for already-authorized source messages."""

from app.personal_review_hints import is_short_reply


def low_signal(message, seen):
    """Identify exact same-chat repeats or a short reply; never judge truth or intent.

    Call only after authorization and scope filtering. ``seen`` is request-local.
    """
    text = " ".join(message["text"].split())
    key = (message["channel_id"], text)
    duplicate = key in seen
    seen.add(key)
    if is_short_reply(text):
        return "short_reply"
    return "repeated_text" if duplicate else None
