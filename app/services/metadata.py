"""Video metadata model + validation against YouTube's documented limits. No AI required: every field is user-editable.
(An AI generator can later fill a MetadataDraft; the validation and upload path stay identical.)"""
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

CATEGORIES = {"1": "Film & Animation", "2": "Autos & Vehicles", "10": "Music", "15": "Pets & Animals", "17": "Sports",
              "20": "Gaming", "22": "People & Blogs", "23": "Comedy", "24": "Entertainment", "25": "News & Politics",
              "26": "Howto & Style", "27": "Education", "28": "Science & Technology", "29": "Nonprofits & Activism"}
PRIVACY = ("public", "unlisted", "private")
MIN_LEAD = timedelta(minutes=10)


@dataclass
class MetadataDraft:
    title: str = ""
    description: str = ""
    tags: list[str] = field(default_factory=list)
    hashtags: list[str] = field(default_factory=list)
    category_id: str = "28"
    language: str = "en"
    made_for_kids: bool = False

    def full_description(self) -> str:
        return (self.description.rstrip() + ("\n\n" + " ".join(self.hashtags) if self.hashtags else "")).strip()

    def validate(self) -> list[str]:
        errs = []
        if not 1 <= len(self.title.strip()) <= 100:
            errs.append("Title must be 1–100 characters.")
        desc = self.full_description()
        if len(desc.encode("utf-8")) > 5000:
            errs.append("Description (with hashtags) must be at most 5000 bytes.")
        for label, text in (("Title", self.title), ("Description", desc), ("Tags", ",".join(self.tags))):
            if "<" in text or ">" in text:
                errs.append(f"{label} can't contain < or >.")
        if sum(len(t) + (2 if " " in t else 0) for t in self.tags) + max(len(self.tags) - 1, 0) > 500:
            errs.append("Tags are too long (YouTube allows about 500 characters in total).")
        if len(self.hashtags) > 15:
            errs.append("Use at most 15 hashtags (YouTube ignores all hashtags beyond that).")
        if self.category_id not in CATEGORIES:
            errs.append("Unknown category.")
        if not re.fullmatch(r"[a-zA-Z]{2,3}(-[a-zA-Z0-9]{2,8})?", self.language):
            errs.append("Language must be a code like en, hi, gu or en-US.")
        return errs

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "MetadataDraft":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


def parse_tags_input(text: str) -> tuple[list[str], list[str]]:
    """'ai, python #tutorial #Coding' -> tags=['ai','python'], hashtags=['#tutorial','#Coding']."""
    hashtags = [("#" + re.sub(r"\W", "", w.lstrip("#"))) for w in re.findall(r"#\S+", text) if re.sub(r"\W", "", w.lstrip("#"))]
    rest = re.sub(r"#\S+", "", text)
    tags = [t.strip() for t in rest.split(",") if t.strip()]
    return tags, list(dict.fromkeys(hashtags))


def parse_publish_time(text: str, tz_name: str, now: datetime | None = None) -> datetime:
    """'2026-12-01 18:30' in tz_name -> aware UTC datetime. Must be ≥10 minutes ahead."""
    try:
        local = datetime.strptime(text.strip(), "%Y-%m-%d %H:%M").replace(tzinfo=ZoneInfo(tz_name))
    except ValueError as exc:
        raise ValueError("Use the format YYYY-MM-DD HH:MM, e.g. 2026-12-01 18:30") from exc
    utc = local.astimezone(timezone.utc)
    if utc - (now or datetime.now(timezone.utc)) < MIN_LEAD:
        raise ValueError("Pick a time at least 10 minutes in the future.")
    return utc


def build_api_body(draft: MetadataDraft, privacy: str, publish_at: datetime | None) -> dict:
    status = {"privacyStatus": privacy, "selfDeclaredMadeForKids": draft.made_for_kids}
    if publish_at is not None:
        status["privacyStatus"] = "private"  # YouTube requires private + publishAt for scheduled publishing
        status["publishAt"] = publish_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    snippet = {"title": draft.title.strip(), "description": draft.full_description(), "categoryId": draft.category_id,
               "defaultLanguage": draft.language}
    if draft.tags:
        snippet["tags"] = draft.tags
    return {"snippet": snippet, "status": status}
