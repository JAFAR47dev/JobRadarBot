### `sources/jobicy.py`
import aiohttp
import asyncio
from datetime import datetime, timezone
from sources.base import BaseSource, Job


class JobicySource(BaseSource):
    """
    Fetches jobs from Jobicy's free public REST API.
    No API key required. No auth required.

    Jobicy returns up to 50 remote jobs per request.
    Supports optional tag and region filters via query params
    but we fetch broadly and let our own matcher filter.

    API docs: https://jobicy.com/api/v2/remote-jobs
    """

    SOURCE_NAME = "jobicy"
    API_URL     = "https://jobicy.com/api/v2/remote-jobs"
    MAX_JOBS    = 50    # API hard limit per request
    HEADERS     = {
        "User-Agent": "JobRadarBot/1.0 (Telegram job alert bot)",
        "Accept":     "application/json",
    }

    async def fetch(self) -> list[Job]:
        try:
            data = await self._get_json()
            if not data:
                return []

            jobs = self._parse_response(data)
            self.logger.info(
                f"Jobicy: fetched {len(jobs)} jobs"
            )
            return jobs

        except Exception as e:
            self.logger.error(
                f"Jobicy fetch failed: {e}", exc_info=True
            )
            return []

    async def _get_json(self) -> dict | None:
        """Fetch the job listing JSON from Jobicy API."""
        url = f"{self.API_URL}?count={self.MAX_JOBS}"
        try:
            if self.session and not self.session.closed:
                async with self.session.get(
                    url, headers=self.HEADERS
                ) as resp:
                    if resp.status != 200:
                        self.logger.warning(
                            f"Jobicy returned status {resp.status}"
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
            self.logger.warning("Jobicy request timed out")
            return None
        except Exception as e:
            self.logger.error(f"Jobicy _get_json error: {e}")
            return None

    def _parse_response(self, data: dict) -> list[Job]:
        """Parse the API response envelope into Job objects."""
        # Jobicy wraps listings in a "jobs" key
        items = data.get("jobs", [])
        if not items:
            return []

        jobs = []
        for item in items:
            job = self._parse_item(item)
            if job:
                jobs.append(job)
        return jobs

    def _parse_item(self, item: dict) -> Job | None:
        """Parse a single Jobicy job dict into a Job object."""
        try:
            # Required fields
            external_id = self._safe_external_id(item.get("id", ""))
            title       = (item.get("jobTitle")   or "").strip()
            company     = (item.get("companyName") or "").strip()
            url         = (item.get("url")         or "").strip()

            if not all([external_id, title, company, url]):
                return None

            # Location and remote
            region      = item.get("jobGeo")     or ""
            location    = self._parse_location(region)
            remote      = True  # Jobicy is remote-only

            # Tags — Jobicy provides jobIndustry and jobType
            # as separate fields alongside a tags list
            industry    = item.get("jobIndustry") or ""
            raw_tags    = item.get("jobTags")     or []
            tags_str    = self._build_tags(industry, raw_tags)

            # Job type
            raw_type    = item.get("jobType")     or ""
            job_type    = self._normalise_job_type(raw_type)

            # Salary — Jobicy provides annualSalaryMin
            # and annualSalaryMax as separate fields
            salary_str  = self._parse_salary_string(item)
            salary_min  = self._parse_salary_min(salary_str)

            # Description
            description = self._clean_text(
                item.get("jobDescription") or item.get("jobExcerpt")
            )

            # Company metadata — nice to have for job card
            company_url = item.get("companyUrl") or None

            # Posted at — Jobicy provides pubDate as
            # a human-readable string e.g. "2025-04-01"
            posted_at   = self._parse_posted_at(
                item.get("pubDate") or item.get("publishDate")
            )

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
            self.logger.warning(f"Jobicy _parse_item error: {e}")
            return None

    # ─────────────────────────────────────
    # Parsing utilities
    # ─────────────────────────────────────

    def _parse_location(self, region: str) -> str:
        """
        Jobicy uses a jobGeo field for regional restrictions.
        Common values: "Worldwide", "USA Only", "Europe",
        "UK", "Canada", "" (empty = worldwide).
        Normalise to a clean display string.
        """
        if not region or region.strip() == "":
            return "Remote — Worldwide"

        region = region.strip()

        normalised = {
            "worldwide":    "Remote — Worldwide",
            "anywhere":     "Remote — Worldwide",
            "usa only":     "Remote — USA Only",
            "usa":          "Remote — USA Only",
            "us only":      "Remote — USA Only",
            "europe":       "Remote — Europe",
            "europe only":  "Remote — Europe",
            "uk":           "Remote — UK Only",
            "uk only":      "Remote — UK Only",
            "canada":       "Remote — Canada",
            "canada only":  "Remote — Canada",
            "latam":        "Remote — LATAM",
            "apac":         "Remote — APAC",
            "australia":    "Remote — Australia",
        }

        key = region.lower()
        return normalised.get(key, f"Remote — {region}")

    def _build_tags(
        self, industry: str, raw_tags
    ) -> str | None:
        """
        Jobicy provides both an industry string and
        a tags list. Combine both into a clean tag string.
        """
        tags = []

        if industry:
            tags.append(industry.strip())

        if raw_tags:
            if isinstance(raw_tags, list):
                tags.extend([t.strip() for t in raw_tags if t])
            elif isinstance(raw_tags, str):
                tags.extend([
                    t.strip() for t in raw_tags.split(",") if t.strip()
                ])

        if not tags:
            return None

        # Dedupe while preserving order
        seen   = set()
        unique = []
        for tag in tags:
            if tag.lower() not in seen:
                seen.add(tag.lower())
                unique.append(tag)

        return ", ".join(unique[:7])  # cap at 7 tags

    def _parse_salary_string(self, item: dict) -> str | None:
        """
        Jobicy provides annualSalaryMin and annualSalaryMax
        as separate numeric fields. Build a display string.
        Also checks a salaryRange string field as fallback.
        """
        # Try structured fields first
        s_min = item.get("annualSalaryMin")
        s_max = item.get("annualSalaryMax")

        if s_min and s_max:
            try:
                return f"${int(s_min):,} - ${int(s_max):,}"
            except (ValueError, TypeError):
                pass

        if s_min:
            try:
                return f"${int(s_min):,}+"
            except (ValueError, TypeError):
                pass

        # Fallback to raw salary string if provided
        raw = item.get("salaryRange") or item.get("salary")
        if raw:
            return str(raw).strip()

        return None

    def _parse_posted_at(self, date_str: str | None) -> str | None:
        """
        Jobicy provides pubDate in several formats:
        - "2025-04-01"           (date only)
        - "2025-04-01 12:00:00"  (datetime)
        - "April 1, 2025"        (human readable)
        Try each format in order.
        """
        if not date_str:
            return None

        date_str = date_str.strip()

        formats = [
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d",
            "%B %d, %Y",
            "%b %d, %Y",
        ]
        for fmt in formats:
            try:
                dt = datetime.strptime(date_str, fmt)
                return dt.replace(tzinfo=timezone.utc).isoformat()
            except ValueError:
                continue

        # Last resort — return as-is
        return date_str
