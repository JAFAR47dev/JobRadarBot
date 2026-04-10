### `sources/base.py`
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional
import logging

logger = logging.getLogger(__name__)


@dataclass
class Job:
    """
    Normalised job object returned by every source fetcher.
    Every field maps directly to a column in the jobs table.
    """
    source:      str
    external_id: str
    title:       str
    company:     str
    url:         str

    # Optional but should be populated wherever the source provides it
    location:    Optional[str] = None
    tags:        Optional[str] = None   # comma-separated string
    salary:      Optional[str] = None   # raw display string e.g. "$120k - $160k"
    salary_min:  Optional[int] = None   # parsed integer for filtering
    remote:      bool          = False
    job_type:    Optional[str] = None   # full-time | part-time | contract
    description: Optional[str] = None  # trimmed, no HTML
    posted_at:   Optional[str] = None  # ISO 8601 string


class BaseSource(ABC):
    """
    Abstract base class all source fetchers must implement.

    Each source is responsible for:
    - Fetching raw data from its API or RSS feed
    - Normalising each listing into a Job object
    - Returning a list of Job objects

    Sources must never write to the database directly.
    That is the fetcher orchestrator's responsibility.
    """

    # Override in each subclass
    SOURCE_NAME: str = "unknown"

    def __init__(self, session=None):
        """
        session — optional shared aiohttp.ClientSession.
        If None the subclass creates its own per request.
        """
        self.session = session
        self.logger  = logging.getLogger(
            f"{__name__}.{self.__class__.__name__}"
        )

    @abstractmethod
    async def fetch(self) -> list[Job]:
        """
        Fetch and return a list of Job objects from this source.
        Must never raise — catch all exceptions internally and
        return an empty list on failure so one broken source
        never stops the others from running.
        """
        ...

    # ─────────────────────────────────────
    # Shared utility methods
    # ─────────────────────────────────────

    def _clean_text(self, text: str | None) -> str | None:
        """Strip HTML tags and excessive whitespace from description text."""
        if not text:
            return None
        import re
        text = re.sub(r"<[^>]+>", " ", text)       # strip HTML
        text = re.sub(r"&[a-z]+;", " ", text)       # strip HTML entities
        text = re.sub(r"\s+", " ", text).strip()    # collapse whitespace
        return text[:1000]  # cap description length — we don't need the full JD

    def _parse_salary_min(self, salary_str: str | None) -> int | None:
        """
        Best-effort extraction of a minimum salary integer from
        a raw salary string for filtering purposes.

        Examples handled:
            "$120k - $160k"  → 120000
            "120,000 - 160,000" → 120000
            "€80k+"          → 80000
            "Competitive"    → None
        """
        if not salary_str:
            return None
        import re
        # Find all numbers in the string
        numbers = re.findall(r"[\d,]+", salary_str.replace("k", "000"))
        if not numbers:
            return None
        try:
            # Take the first (lowest) number as salary_min
            return int(numbers[0].replace(",", ""))
        except (ValueError, IndexError):
            return None

    def _normalise_job_type(self, raw: str | None) -> str | None:
        """
        Normalise varied job type strings to one of:
        full-time | part-time | contract
        """
        if not raw:
            return None
        raw = raw.lower().strip()
        if any(x in raw for x in ["full", "permanent"]):
            return "full-time"
        if any(x in raw for x in ["part", "partial"]):
            return "part-time"
        if any(x in raw for x in ["contract", "freelance", "temp"]):
            return "contract"
        return None

    def _is_remote(self, location: str | None, tags: str | None = None) -> bool:
        """
        Best-effort remote detection from location string and tags.
        """
        signals = [location or "", tags or ""]
        text    = " ".join(signals).lower()
        return any(word in text for word in [
            "remote", "anywhere", "worldwide", "distributed",
            "work from home", "wfh", "fully remote"
        ])

    def _tags_to_str(self, tags) -> str | None:
        """
        Normalise tags from various formats to a
        comma-separated string.

        Handles: list, tuple, space-separated string,
                 semicolon-separated string, None
        """
        if not tags:
            return None
        if isinstance(tags, (list, tuple)):
            return ", ".join(str(t).strip() for t in tags if t)
        if isinstance(tags, str):
            # Try to detect delimiter
            if "," in tags:
                return tags.strip()
            if ";" in tags:
                return ", ".join(t.strip() for t in tags.split(";"))
            # Space-separated or single tag
            return tags.strip()
        return None

    def _safe_external_id(self, raw_id) -> str:
        """Coerce any external ID to a clean string."""
        return str(raw_id).strip().replace(" ", "-")
