"""What people say about the site, kept and delivered rather than lost.

WHY THIS EXISTS AND WHY IT IS NOT AN EMAIL LINK. The site already shows a support email
and a Telegram handle, and both work for somebody who has a problem urgent enough to
switch apps and compose a message. That is a high bar, and it filters out exactly the
feedback worth having: the half-thought "the streak board would be better if…" that
somebody has while looking at the streak board. A box on the page catches those; a mailto
link catches complaints.

STORED AND FORWARDED, NOT ONE OR THE OTHER. It goes in the database because a note that
only ever existed as a Telegram message is gone by the next morning, and it is pushed to
the owner because a collection in Mongo nobody opens is not feedback, it is a bin. The
waiting list makes the same argument at the same length.

RATE LIMITED PER PERSON, NOT GLOBALLY. A global cap means one angry visitor can silence
everybody else's feedback for an hour, which is the opposite of what this is for.

Pure functions plus the two shapes the endpoint needs. No database, no HTTP.
"""
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

#: What somebody is telling you. Kept short on purpose — a long list is a form, and a form
#: is the thing people abandon. The label is what the button says.
TOPICS = {
    "idea": "An idea",
    "bug": "Something looks wrong",
    "data": "A number looks wrong",
    "other": "Something else",
}
DEFAULT_TOPIC = "other"

#: Shortest message worth storing. Below this it is a slip of the keyboard, and letting it
#: through fills the list with "a" and "test" — which is how an owner learns to stop
#: reading the list.
MIN_LENGTH = 4

#: Longest. Generous enough for a real bug report with steps, short enough that a paste of
#: an entire page cannot fill the collection.
MAX_LENGTH = 2000

#: How long between messages from one person.
COOLDOWN_SECONDS = 60

#: And how many in a day, because a cooldown alone allows 1,440.
DAILY_CAP = 20

_WS = re.compile(r"[ \t]+")


def clean(message) -> str:
    """Trim, collapse runs of spaces, cap the length, keep the line breaks.

    LINE BREAKS SURVIVE because a bug report with steps on separate lines is the most
    useful thing this collects, and flattening it into one paragraph makes it the least
    readable. Runs of three or more blank lines collapse to two, which is the difference
    between formatting and padding.
    """
    text = str(message or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    text = _WS.sub(" ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text[:MAX_LENGTH]


def topic_of(raw) -> str:
    """A known topic, or the catch-all. Never whatever arrived."""
    key = str(raw or "").strip().lower()
    return key if key in TOPICS else DEFAULT_TOPIC


def validate(message, topic=None):
    """(ok, cleaned, reason). `reason` is written to be shown to the person."""
    text = clean(message)
    if len(text) < MIN_LENGTH:
        return False, text, "Tell us a little more than that."
    return True, text, None


def doc(user: dict, message: str, topic: str, *, page: Optional[str] = None,
        now: Optional[datetime] = None) -> dict:
    """The stored record.

    WHO SENT IT IS KEPT, and that is a deliberate call rather than an oversight. Feedback
    worth acting on usually needs a reply, and an anonymous note about a wrong number on a
    board cannot be chased. The form says plainly that the account is attached.

    `page` is where they were standing. It is the single most useful field here — "the
    number is wrong" means something entirely different on /streaks than on /results —
    and it costs the reader nothing because the page already knows.
    """
    now = now or datetime.now(timezone.utc)
    return {
        "user_id": (user or {}).get("user_id"),
        "email": (user or {}).get("email") or "",
        "name": (user or {}).get("name") or "",
        "member": bool((user or {}).get("member")),
        "topic": topic_of(topic),
        "message": clean(message),
        "page": str(page or "")[:200],
        "created_at": now.isoformat(),
        "handled": False,
    }


def since(now: Optional[datetime] = None, seconds: int = COOLDOWN_SECONDS) -> str:
    """The ISO cutoff for a cooldown window, matching how the rest of this app compares
    stored timestamps: both sides are isoformat() on a UTC-aware datetime, so a string
    comparison is a time comparison."""
    now = now or datetime.now(timezone.utc)
    return (now - timedelta(seconds=seconds)).isoformat()


def day_start(now: Optional[datetime] = None) -> str:
    now = now or datetime.now(timezone.utc)
    return now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()


def notice(record: dict) -> str:
    """The Telegram line the owner gets.

    THE MESSAGE IS NOT TRUNCATED TO A PREVIEW. The whole point of forwarding is that the
    owner reads it where they already are; a preview that stops at forty characters means
    opening a database to find out what somebody said, and nobody does that twice.
    """
    who = record.get("name") or record.get("email") or "someone"
    tag = "member" if record.get("member") else "free"
    where = f" on {record['page']}" if record.get("page") else ""
    label = TOPICS.get(record.get("topic"), TOPICS[DEFAULT_TOPIC])
    reply = record.get("email") or "no email on the account"
    return (f"Feedback — {label}\n"
            f"{who} ({tag}){where}\n\n"
            f"{record.get('message', '')}\n\n"
            f"Reply to: {reply}")
