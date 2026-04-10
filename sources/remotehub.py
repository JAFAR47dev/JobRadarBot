### `sources/remotehub.py`
import aiohttp
import asyncio
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from sources.base import BaseSource, Job


class RemoteHubSource(BaseSource):
    """
    Fetches jobs from RemoteHub via their public RSS feed.
    No API key required. No auth required.

    RemoteHub aggregates remote jobs across categories.
    Their RSS feed returns the most recent listings
    across all categories in a single feed.

    Feed URL: https://remotehub.io/jobs.rss
    """

    SOURCE_NAME = "remotehub"
    FEED_URL    = "https://remotehub.io/jobs.rss"
    HEADERS     = {
        "User-Agent": "JobRadarBot/1.0 (Telegram job alert bot)",
        "Accept":     "application/rss+xml, application/xml, text/xml",
    }

    # RemoteHub RSS namespace
    # Some fields live under a custom namespace
    NAMESPACE   = {
        "dc": "http://purl.org/dc/elements/1.1/"
    }

    async def fetch(self) -> list[Job]:
        try:
            xml_text = await self._get_xml()
            if not xml_text:
                return []

            jobs = self._parse_feed(xml_text)
            self.logger.info(
                f"RemoteHub: fetched {len(jobs)} jobs"
            )
            return jobs

        except Exception as e:
            self.logger.error(
                f"RemoteHub fetch failed: {e}", exc_info=True
            )
            return []

    async def _get_xml(self) -> str | None:
        """Fetch raw RSS XML from RemoteHub."""
        try:
            if self.session and not self.session.closed:
                async with self.session.get(
                    self.FEED_URL,
                    headers=self.HEADERS
                ) as resp:
                    if resp.status != 200:
                        self.logger.warning(
                            f"RemoteHub returned status {resp.status}"
                        )
                        return None
                    return await resp.text()
            else:
                async with aiohttp.ClientSession() as s:
                    async with s.get(
                        self.FEED_URL,
                        headers=self.HEADERS
                    ) as resp:
                        if resp.status != 200:
                            return None
                        return await resp.text()

        except asyncio.TimeoutError:
            self.logger.warning("RemoteHub request timed out")
            return None
        except Exception as e:
            self.logger.error(f"RemoteHub _get_xml error: {e}")
            return None

    def _parse_feed(self, xml_text: str) -> list[Job]:
        """Parse raw RSS XML into a list of Job objects."""
        jobs = []
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as e:
            self.logger.warning(f"RemoteHub XML parse error: {e}")
            return []

        channel = root.find("channel")
        if channel is None:
            return []

        for item in channel.findall("item"):
            job = self._parse_item(item)
            if job:
                jobs.append(job)

        return jobs

    def _parse_item(self, item: ET.Element) -> Job | None:
        """Parse a single RSS <item> into a Job object."""
        try:
            title_raw   = self._get_text(item, "title") or ""
            url         = self._get_text(item, "link")  or ""
            guid        = self._get_text(item, "guid")  or url
            pub_date    = self._get_text(item, "pubDate")
            description = self._get_text(item, "description")
            category    = self._get_text(item, "category")

            # dc:creator often holds the company name
            company     = self._get_ns_text(
                item, "creator", self.NAMESPACE["dc"]
            )

            if not url or not guid:
                return None

            external_id = self._safe_external_id(guid)

            # Title is sometimes "Job Title at Company"
            # or just "Job Title"
            title, company = self._parse_title_company(
                title_raw, company
            )

            if not title:
                return None

            # If company still missing after title parse
            # use domain from URL as fallback
            if not company:
                company = self._company_from_url(url)

            # Clean description HTML
            clean_desc  = self._clean_text(description)

            # Tags — from category field + keyword scan
            tags_str    = self._build_tags(category, clean_desc)

            # Salary — scan description
            salary_str  = self._extract_salary(clean_desc)
            salary_min  = self._parse_salary_min(salary_str)

            # Location — RemoteHub is remote-focused
            # but some listings specify regions
            location    = self._extract_location(clean_desc, category)

            # Job type — infer from title and description
            job_type    = self._normalise_job_type(
                f"{title} {clean_desc or ''}"
            )

            # Posted at
            posted_at   = self._parse_pub_date(pub_date)

            return Job(
                source      = self.SOURCE_NAME,
                external_id = external_id,
                title       = title,
                company     = company or "Unknown",
                url         = url,
                location    = location,
                tags        = tags_str,
                salary      = salary_str,
                salary_min  = salary_min,
                remote      = True,  # RemoteHub is remote-only
                job_type    = job_type,
                description = clean_desc,
                posted_at   = posted_at
            )

        except Exception as e:
            self.logger.warning(f"RemoteHub _parse_item error: {e}")
            return None

    # ─────────────────────────────────────
    # Parsing utilities
    # ─────────────────────────────────────

    def _get_text(
        self, element: ET.Element, tag: str
    ) -> str | None:
        """Safely extract text from a standard XML element."""
        node = element.find(tag)
        if node is None or node.text is None:
            return None
        return node.text.strip()

    def _get_ns_text(
        self, element: ET.Element, tag: str, namespace: str
    ) -> str | None:
        """
        Safely extract text from a namespaced XML element.
        e.g. dc:creator → {http://purl.org/dc/elements/1.1/}creator
        """
        node = element.find(f"{{{namespace}}}{tag}")
        if node is None or node.text is None:
            return None
        return node.text.strip()

    def _parse_title_company(
        self, raw_title: str, dc_company: str | None
    ) -> tuple[str, str | None]:
        """
        RemoteHub titles come in several formats:
        - "Senior Python Developer at Stripe"
        - "Senior Python Developer - Stripe"
        - "Senior Python Developer"

        Parse out the company if embedded in the title.
        Prefer dc:creator if already provided.
        """
        if not raw_title:
            return "", dc_company

        # If dc:creator already gave us a company
        # just clean the title
        if dc_company:
            # Remove " at Company" or " - Company" suffix if present
            for pattern in [f" at {dc_company}", f" - {dc_company}"]:
                raw_title = raw_title.replace(pattern, "")
            return raw_title.strip(), dc_company.strip()

        # Try "at" separator
        if " at " in raw_title:
            parts   = raw_title.rsplit(" at ", 1)
            return parts[0].strip(), parts[1].strip()

        # Try " - " separator (only if right side looks like a company)
        if " - " in raw_title:
            parts = raw_title.rsplit(" - ", 1)
            right = parts[1].strip()
            # Heuristic: company names are usually short
            if len(right.split()) <= 4:
                return parts[0].strip(), right

        return raw_title.strip(), None

    def _company_from_url(self, url: str) -> str | None:
        """
        Last resort — extract domain from URL and use
        as a rough company name.
        e.g. "https://remotehub.io/jobs/stripe/..." → "remotehub.io"
        Not ideal but better than "Unknown" for display.
        """
        try:
            from urllib.parse import urlparse
            parsed = urlparse(url)
            domain = parsed.netloc.replace("www.", "")
            # RemoteHub job URLs often contain company slug
            # e.g. remotehub.io/jobs/stripe-...
            path_parts = parsed.path.strip("/").split("/")
            if len(path_parts) >= 2 and path_parts[0] == "jobs":
                slug = path_parts[1].split("-")[0].title()
                if slug and len(slug) > 2:
                    return slug
            return domain
        except Exception:
            return None

    def _build_tags(
        self, category: str | None, description: str | None
    ) -> str | None:
        """
        Build tags from RSS category field and
        keyword scan of description.
        """
        tags = []

        if category:
            tags.append(category.strip())

        if not description:
            return ", ".join(tags) if tags else None

        keywords = [
            "Python", "JavaScript", "TypeScript", "React", "Vue",
            "Angular", "Node.js", "Django", "FastAPI", "Flask",
            "AWS", "GCP", "Azure", "Docker", "Kubernetes",
            "PostgreSQL", "MySQL", "MongoDB", "Redis", "Kafka",
            "Go", "Golang", "Rust", "Java", "Kotlin", "Swift",
            "Ruby", "Rails", "PHP", "Laravel", "GraphQL",
            "Machine Learning", "ML", "AI", "LLM",
            "Data Science", "DevOps", "Linux", "Terraform",
            "CI/CD", "Elixir", "Scala", "C++", "C#", ".NET"
        ]
        desc_lower  = description.lower()
        found       = [kw for kw in keywords if kw.lower() in desc_lower]
        tags.extend(found[:5])

        return ", ".join(tags) if tags else None

    def _extract_salary(self, description: str | None) -> str | None:
        """Scan description text for salary patterns."""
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

    def _extract_location(
        self, description: str | None, category: str | None
    ) -> str:
        """
        RemoteHub is remote-only but many listings
        specify regional restrictions in the description.
        Surface these for the job card.
        """
        region_hints = {
            "usa only":       "Remote — USA Only",
            "us only":        "Remote — USA Only",
            "europe only":    "Remote — Europe Only",
            "uk only":        "Remote — UK Only",
            "canada only":    "Remote — Canada Only",
            "latam":          "Remote — LATAM",
            "latin america":  "Remote — LATAM",
            "apac":           "Remote — APAC",
            "worldwide":      "Remote — Worldwide",
            "anywhere":       "Remote — Worldwide",
        }
        text = f"{description or ''} {category or ''}".lower()
        for hint, label in region_hints.items():
            if hint in text:
                return label
        return "Remote"

    def _parse_pub_date(self, pub_date: str | None) -> str | None:
        """Parse RSS pubDate RFC 2822 string to ISO 8601."""
        if not pub_date:
            return None
        try:
            dt = parsedate_to_datetime(pub_date)
            return dt.astimezone(timezone.utc).isoformat()
        except Exception:
            return None
