### `sources/remoteok.py`
import aiohttp
import asyncio
import logging
from datetime import datetime, timezone
from sources.base import BaseSource, Job

logger = logging.getLogger(__name__)


class RemoteOKSource(BaseSource):
    """
    Fetches jobs from RemoteOK's free public JSON API.
    No API key required. No rate limit documented but
    we add a polite delay and a User-Agent header.

    API docs: https://remoteok.com/api
    Returns a JSON array — first element is a metadata
    object, remaining elements are job listings.
    """

    SOURCE_NAME = "remoteok"
    API_URL     = "https://remoteok.com/api"
    HEADERS     = {
        # RemoteOK blocks requests with no User-Agent
        "User-Agent": "JobRadarBot/1.0 (Telegram job alert bot)"
    }

    async def fetch(self) -> list[Job]:
        try:
            data = await self._get_json()
            if not data:
                return []

            jobs = []
            for item in data:
                # Skip the first metadata object
                # it has no "position" field
                if "position" not in item:
                    continue

                job = self._parse(item)
                if job:
                    jobs.append(job)

            self.logger.info(
                f"RemoteOK: fetched {len(jobs)} jobs"
            )
            return jobs

        except Exception as e:
            # Never propagate — return empty list so other
            # sources continue running
            self.logger.error(f"RemoteOK fetch failed: {e}", exc_info=True)
            return []

    async def _get_json(self) -> list | None:
        try:
            if self.session and not self.session.closed:
                async with self.session.get(
                    self.API_URL,
                    headers=self.HEADERS
                ) as resp:
                    if resp.status != 200:
                        self.logger.warning(
                            f"RemoteOK returned status {resp.status}"
                        )
                        return None
                    return await resp.json(content_type=None)
            else:
                # Fallback — create short-lived session
                async with aiohttp.ClientSession() as s:
                    async with s.get(
                        self.API_URL,
                        headers=self.HEADERS
                    ) as resp:
                        if resp.status != 200:
                            return None
                        return await resp.json(content_type=None)

        except asyncio.TimeoutError:
            self.logger.warning("RemoteOK request timed out")
            return None
        except Exception as e:
            self.logger.error(f"RemoteOK _get_json error: {e}")
            return None

    def _parse(self, item: dict) -> Job | None:
        """Parse a single RemoteOK job dict into a Job object."""
        try:
            # Required fields — skip if missing
            external_id = self._safe_external_id(item.get("id", ""))
            title       = (item.get("position") or "").strip()
            company     = (item.get("company")  or "").strip()
            url         = (item.get("url")       or "").strip()

            if not all([external_id, title, company, url]):
                return None

            # Ensure URL is absolute
            if url.startswith("/"):
                url = f"https://remoteok.com{url}"

            # Tags — RemoteOK returns a list
            raw_tags = item.get("tags") or []
            tags_str = self._tags_to_str(raw_tags)

            # Location — RemoteOK is remote-first
            # location field is often empty or "Worldwide"
            location = (item.get("location") or "Remote").strip()

            # Salary
            salary_str = self._parse_salary_string(item)
            salary_min = self._parse_salary_min(salary_str)

            # Description — RemoteOK returns HTML
            description = self._clean_text(item.get("description"))

            # Posted at — epoch timestamp
            posted_at = self._parse_posted_at(item.get("epoch"))

            return Job(
                source      = self.SOURCE_NAME,
                external_id = external_id,
                title       = title,
                company     = company,
                url         = url,
                location    = location,
                tags        = tags_str,
                salary      = salary_str,
                salary_min  = salary_min,
                remote      = True,  # RemoteOK is 100% remote
                job_type    = self._parse_job_type(raw_tags),
                description = description,
                posted_at   = posted_at
            )

        except Exception as e:
            self.logger.warning(f"RemoteOK _parse error on item: {e}")
            return None

    def _parse_salary_string(self, item: dict) -> str | None:
        """
        RemoteOK provides salary_min and salary_max
        as separate fields. Build a display string if present.
        """
        s_min = item.get("salary_min")
        s_max = item.get("salary_max")

        if s_min and s_max:
            return f"${int(s_min):,} - ${int(s_max):,}"
        if s_min:
            return f"${int(s_min):,}+"
        if s_max:
            return f"Up to ${int(s_max):,}"
        return None

    def _parse_job_type(self, tags: list) -> str | None:
        """
        RemoteOK doesn't have a dedicated job_type field.
        Infer it from tags.
        """
        if not tags:
            return None
        tags_lower = [t.lower() for t in tags]
        if "contract" in tags_lower or "freelance" in tags_lower:
            return "contract"
        if "part-time" in tags_lower or "part time" in tags_lower:
            return "part-time"
        # Default assumption for RemoteOK is full-time
        return "full-time"

    def _parse_posted_at(self, epoch) -> str | None:
        """Convert epoch timestamp to ISO 8601 string."""
        if not epoch:
            return None
        try:
            return datetime.fromtimestamp(
                int(epoch), tz=timezone.utc
            ).isoformat()
        except (ValueError, OSError):
            return None
