### `sources/weworkremotely.py`
import aiohttp
import asyncio
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from sources.base import BaseSource, Job


class WeWorkRemotelySource(BaseSource):
    """
    Fetches jobs from We Work Remotely via their public RSS feed.
    No API key required. No auth required.

    WWR publishes separate feeds per category. We fetch all
    relevant ones in parallel and merge the results.

    Feed list: https://weworkremotely.com/categories
    """

    SOURCE_NAME = "weworkremotely"

    # Each feed is a separate category on WWR
    # Add or remove feeds here to control which categories
    # are included without touching any other code
    FEEDS: dict[str, str] = {
        "programming":  "https://weworkremotely.com/categories/remote-programming-jobs.rss",
        "design":       "https://weworkremotely.com/categories/remote-design-jobs.rss",
        "devops":       "https://weworkremotely.com/categories/remote-devops-sysadmin-jobs.rss",
        "product":      "https://weworkremotely.com/categories/remote-product-jobs.rss",
        "marketing":    "https://weworkremotely.com/categories/remote-marketing-jobs.rss",
        "data":         "https://weworkremotely.com/categories/remote-data-science-jobs.rss",
        "finance":      "https://weworkremotely.com/categories/remote-finance-legal-jobs.rss",
        "writing":      "https://weworkremotely.com/categories/remote-writing-jobs.rss",
        "management":   "https://weworkremotely.com/categories/remote-management-jobs.rss",
        "all_others":   "https://weworkremotely.com/categories/remote-jobs.rss",
    }

    HEADERS = {
        "User-Agent": "JobRadarBot/1.0 (Telegram job alert bot)"
    }

    async def fetch(self) -> list[Job]:
        try:
            # Fetch all feeds concurrently
            tasks   = [
                self._fetch_feed(name, url)
                for name, url in self.FEEDS.items()
            ]
            results = await asyncio.gather(*tasks, return_exceptions=True)

            jobs = []
            seen_ids = set()  # dedupe within this fetch cycle

            for result in results:
                if isinstance(result, Exception):
                    self.logger.warning(
                        f"WeWorkRemotely feed error: {result}"
                    )
                    continue
                for job in result:
                    if job.external_id not in seen_ids:
                        seen_ids.add(job.external_id)
                        jobs.append(job)

            self.logger.info(
                f"WeWorkRemotely: fetched {len(jobs)} jobs "
                f"across {len(self.FEEDS)} feeds"
            )
            return jobs

        except Exception as e:
            self.logger.error(
                f"WeWorkRemotely fetch failed: {e}", exc_info=True
            )
            return []

    async def _fetch_feed(self, name: str, url: str) -> list[Job]:
        """Fetch and parse a single RSS feed."""
        xml_text = await self._get_xml(url)
        if not xml_text:
            return []
        return self._parse_feed(xml_text, category=name)

    async def _get_xml(self, url: str) -> str | None:
        """Fetch raw XML text from a feed URL."""
        try:
            if self.session and not self.session.closed:
                async with self.session.get(
                    url, headers=self.HEADERS
                ) as resp:
                    if resp.status != 200:
                        self.logger.warning(
                            f"WWR feed returned {resp.status}: {url}"
                        )
                        return None
                    return await resp.text()
            else:
                async with aiohttp.ClientSession() as s:
                    async with s.get(
                        url, headers=self.HEADERS
                    ) as resp:
                        if resp.status != 200:
                            return None
                        return await resp.text()

        except asyncio.TimeoutError:
            self.logger.warning(f"WWR feed timed out: {url}")
            return None
        except Exception as e:
            self.logger.error(f"WWR _get_xml error ({url}): {e}")
            return None

    def _parse_feed(self, xml_text: str, category: str) -> list[Job]:
        """Parse raw RSS XML into a list of Job objects."""
        jobs = []
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as e:
            self.logger.warning(f"WWR XML parse error: {e}")
            return []

        channel = root.find("channel")
        if channel is None:
            return []

        for item in channel.findall("item"):
            job = self._parse_item(item, category)
            if job:
                jobs.append(job)

        return jobs

    def _parse_item(self, item: ET.Element, category: str) -> Job | None:
        """Parse a single RSS <item> into a Job object."""
        try:
            # WWR encodes title as "Company: Job Title"
            raw_title = self._get_text(item, "title") or ""
            company, title = self._split_title(raw_title)

            if not title or not company:
                return None

            url         = self._get_text(item, "link") or ""
            guid        = self._get_text(item, "guid") or url
            external_id = self._safe_external_id(guid)

            if not url or not external_id:
                return None

            # Region / location lives in the <region> tag
            # WWR uses a custom namespace — fall back to description scan
            region      = self._get_text(item, "region") or ""
            location    = self._parse_location(region)

            # Description — contains HTML, needs cleaning
            description = self._clean_text(
                self._get_text(item, "description")
            )

            # Tags — infer from category + description
            tags_str    = self._build_tags(category, description)

            # Published date
            pub_date    = self._get_text(item, "pubDate")
            posted_at   = self._parse_pub_date(pub_date)

            # Job type — WWR doesn't provide this explicitly
            # infer from title and description
            job_type    = self._infer_job_type(title, description)

            return Job(
                source      = self.SOURCE_NAME,
                external_id = external_id,
                title       = title,
                company     = company,
                url         = url,
                location    = location,
                tags        = tags_str,
                salary      = None,  # WWR rarely includes salary
                salary_min  = None,
                remote      = True,  # WWR is 100% remote
                job_type    = job_type,
                description = description,
                posted_at   = posted_at
            )

        except Exception as e:
            self.logger.warning(f"WWR _parse_item error: {e}")
            return None

    # ─────────────────────────────────────
    # Parsing utilities
    # ─────────────────────────────────────

    def _get_text(self, element: ET.Element, tag: str) -> str | None:
        """Safely extract text content from an XML element."""
        node = element.find(tag)
        if node is None or node.text is None:
            return None
        return node.text.strip()

    def _split_title(self, raw: str) -> tuple[str, str]:
        """
        WWR encodes titles as "Company: Job Title" or
        "Company - Job Title". Split on first separator.
        Returns (company, title).
        """
        for sep in [": ", " - "]:
            if sep in raw:
                parts = raw.split(sep, 1)
                return parts[0].strip(), parts[1].strip()
        # No separator found — treat whole string as title
        return "", raw.strip()

    def _parse_location(self, region: str) -> str:
        """
        WWR region values are like "USA Only",
        "Worldwide", "Europe Only", empty string.
        Normalise to a clean location label.
        """
        if not region or region.strip() == "":
            return "Remote"
        region = region.strip()
        # Already clean for display
        return region

    def _build_tags(
        self, category: str, description: str | None
    ) -> str | None:
        """
        WWR doesn't provide structured tags.
        Build a minimal tag string from the feed category
        and common tech keywords found in the description.
        """
        tags = [category.replace("_", " ").title()]

        if not description:
            return ", ".join(tags)

        # Common tech keywords to surface as tags
        keywords = [
            "Python", "JavaScript", "TypeScript", "React", "Vue",
            "Node.js", "Django", "FastAPI", "AWS", "GCP", "Azure",
            "Docker", "Kubernetes", "PostgreSQL", "MongoDB", "Redis",
            "Go", "Rust", "Java", "Kotlin", "Swift", "Ruby", "Rails",
            "PHP", "Laravel", "GraphQL", "REST", "Machine Learning",
            "AI", "Data Science", "DevOps", "Linux"
        ]
        desc_lower = description.lower()
        found = [kw for kw in keywords if kw.lower() in desc_lower]
        tags.extend(found[:5])  # cap at 5 tech tags to keep it clean

        return ", ".join(tags)

    def _parse_pub_date(self, pub_date: str | None) -> str | None:
        """
        Parse RSS pubDate format into ISO 8601.
        Example: "Mon, 07 Apr 2025 12:00:00 +0000"
        """
        if not pub_date:
            return None
        try:
            dt = parsedate_to_datetime(pub_date)
            return dt.astimezone(timezone.utc).isoformat()
        except Exception:
            return None

    def _infer_job_type(
        self, title: str, description: str | None
    ) -> str | None:
        """
        WWR has no job_type field. Infer from
        title and description text.
        """
        text = f"{title} {description or ''}".lower()
        return self._normalise_job_type(text)