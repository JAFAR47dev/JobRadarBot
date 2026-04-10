### `sources/arbeitnow.py`
import aiohttp
import asyncio
from datetime import datetime, timezone
from sources.base import BaseSource, Job


class ArbeitnowSource(BaseSource):
    """
    Fetches jobs from Arbeitnow's free public REST API.
    No API key required. No auth required.
    Returns paginated JSON with up to 100 jobs per page.

    API docs: https://arbeitnow.com/api/job-board-api
    Endpoint: https://arbeitnow.com/api/job-board-api
    """

    SOURCE_NAME = "arbeitnow"
    API_URL     = "https://arbeitnow.com/api/job-board-api"
    MAX_PAGES   = 5      # 5 pages × up to 100 jobs = up to 500 jobs
    HEADERS     = {
        "User-Agent":  "JobRadarBot/1.0 (Telegram job alert bot)",
        "Accept":      "application/json",
    }

    async def fetch(self) -> list[Job]:
        try:
            # Fetch all pages concurrently
            tasks   = [
                self._fetch_page(page)
                for page in range(1, self.MAX_PAGES + 1)
            ]
            results = await asyncio.gather(*tasks, return_exceptions=True)

            jobs     = []
            seen_ids = set()

            for result in results:
                if isinstance(result, Exception):
                    self.logger.warning(
                        f"Arbeitnow page error: {result}"
                    )
                    continue
                for job in result:
                    if job.external_id not in seen_ids:
                        seen_ids.add(job.external_id)
                        jobs.append(job)

            self.logger.info(
                f"Arbeitnow: fetched {len(jobs)} jobs "
                f"across {self.MAX_PAGES} pages"
            )
            return jobs

        except Exception as e:
            self.logger.error(
                f"Arbeitnow fetch failed: {e}", exc_info=True
            )
            return []

    async def _fetch_page(self, page: int) -> list[Job]:
        """Fetch and parse a single page of results."""
        data = await self._get_json(page)
        if not data:
            return []
        return self._parse_page(data)

    async def _get_json(self, page: int) -> dict | None:
        """Fetch a single page of job listings as JSON."""
        url    = f"{self.API_URL}?page={page}"
        try:
            if self.session and not self.session.closed:
                async with self.session.get(
                    url, headers=self.HEADERS
                ) as resp:
                    if resp.status != 200:
                        self.logger.warning(
                            f"Arbeitnow page {page} returned {resp.status}"
                        )
                        return None
                    return await resp.json(content_type=None)
            else:
                async with aiohttp.ClientSession() as s:
                    async with s.get(
                        url, headers=self.HEADERS
                    ) as resp:
                        if resp.status != 200:
                            return None
                        return await resp.json(content_type=None)

        except asyncio.TimeoutError:
            self.logger.warning(f"Arbeitnow page {page} timed out")
            return None
        except Exception as e:
            self.logger.error(f"Arbeitnow _get_json error (page {page}): {e}")
            return None

    def _parse_page(self, data: dict) -> list[Job]:
        """Parse a page response into a list of Job objects."""
        items = data.get("data", [])
        if not items:
            return []

        jobs = []
        for item in items:
            job = self._parse_item(item)
            if job:
                jobs.append(job)
        return jobs

    def _parse_item(self, item: dict) -> Job | None:
        """Parse a single Arbeitnow job dict into a Job object."""
        try:
            # Required fields
            external_id = self._safe_external_id(item.get("slug", ""))
            title       = (item.get("title")   or "").strip()
            company     = (item.get("company_name") or "").strip()
            url         = (item.get("url")      or "").strip()

            if not all([external_id, title, company, url]):
                return None

            # Location
            location    = self._parse_location(item)

            # Remote flag — Arbeitnow provides this explicitly
            remote      = bool(item.get("remote", False))

            # Tags — provided as a list
            raw_tags    = item.get("tags") or []
            tags_str    = self._tags_to_str(raw_tags)

            # Job type — Arbeitnow provides this as a string
            raw_type    = item.get("job_types", [])
            job_type    = self._parse_job_types(raw_type)

            # Salary — Arbeitnow doesn't reliably provide salary
            # but sometimes includes it in the description
            description = self._clean_text(item.get("description"))
            salary_str  = self._extract_salary_from_description(description)
            salary_min  = self._parse_salary_min(salary_str)

            # Posted at — Arbeitnow provides created_at as epoch
            posted_at   = self._parse_posted_at(item.get("created_at"))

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
                remote      = remote,
                job_type    = job_type,
                description = description,
                posted_at   = posted_at
            )

        except Exception as e:
            self.logger.warning(f"Arbeitnow _parse_item error: {e}")
            return None

    # ─────────────────────────────────────
    # Parsing utilities
    # ─────────────────────────────────────

    def _parse_location(self, item: dict) -> str:
        """
        Arbeitnow provides a location string and a
        separate remote boolean. Build a clean location label.
        """
        location = (item.get("location") or "").strip()
        remote   = bool(item.get("remote", False))

        if not location and remote:
            return "Remote"
        if location and remote:
            return f"{location} / Remote"
        if location:
            return location
        return "Remote"

    def _parse_job_types(self, job_types) -> str | None:
        """
        Arbeitnow returns job_types as a list of strings.
        e.g. ["full-time"], ["contract"], ["part-time"]
        Take the first value and normalise it.
        """
        if not job_types:
            return None
        if isinstance(job_types, list) and len(job_types) > 0:
            return self._normalise_job_type(job_types[0])
        if isinstance(job_types, str):
            return self._normalise_job_type(job_types)
        return None

    def _extract_salary_from_description(
        self, description: str | None
    ) -> str | None:
        """
        Arbeitnow rarely provides structured salary data.
        Scan the description for salary patterns as a fallback.
        Same patterns used in HackerNews source.
        """
        if not description:
            return None
        import re
        patterns = [
            r'\$[\d,]+k?\s*[-–]\s*\$[\d,]+k?',
            r'[\$€£][\d,]+k?\+?',
            r'[\d,]+k\s*[-–]\s*[\d,]+k',
            r'[\d,]{3,}\s*[-–]\s*[\d,]{3,}',
        ]
        for pattern in patterns:
            match = re.search(pattern, description, re.IGNORECASE)
            if match:
                return match.group(0).strip()
        return None

    def _parse_posted_at(self, created_at) -> str | None:
        """
        Arbeitnow returns created_at as a Unix epoch integer.
        Convert to ISO 8601 string.
        """
        if not created_at:
            return None
        try:
            return datetime.fromtimestamp(
                int(created_at), tz=timezone.utc
            ).isoformat()
        except (ValueError, OSError):
            return None
