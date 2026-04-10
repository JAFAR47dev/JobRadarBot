### `sources/hackernews.py`
import aiohttp
import asyncio
import re
from datetime import datetime, timezone
from sources.base import BaseSource, Job


class HackerNewsSource(BaseSource):
    """
    Fetches jobs from Hacker News "Who's Hiring" monthly threads.

    HN posts a new "Ask HN: Who is hiring?" thread on the
    first weekday of every month. Each top-level comment
    is a job listing posted directly by the hiring company.

    This source:
    - Finds the most recent "Who's Hiring" thread automatically
    - Fetches all top-level comments (the actual job posts)
    - Parses free-form text into structured Job objects

    HN Algolia API docs: https://hn.algolia.com/api
    HN Firebase API:     https://hacker-news.firebaseio.com
    """

    SOURCE_NAME = "hackernews"

    # Algolia search — finds the monthly thread by title
    SEARCH_URL = (
        "https://hn.algolia.com/api/v1/search?"
        "query=Ask+HN+Who+is+hiring&tags=ask_hn&hitsPerPage=5"
    )

    # HN Firebase API — fetches item details and comments
    ITEM_URL = "https://hacker-news.firebaseio.com/v0/item/{}.json"

    # Max comments to fetch per thread
    # Threads regularly have 400-900 comments
    # We cap to keep fetch time reasonable
    MAX_COMMENTS = 400

    # Max concurrent comment fetches
    CONCURRENCY  = 20

    HEADERS = {
        "User-Agent": "JobRadarBot/1.0 (Telegram job alert bot)"
    }

    async def fetch(self) -> list[Job]:
        try:
            thread_id = await self._find_latest_thread()
            if not thread_id:
                self.logger.warning("HackerNews: could not find hiring thread")
                return []

            self.logger.info(
                f"HackerNews: found hiring thread {thread_id}"
            )

            comment_ids = await self._get_comment_ids(thread_id)
            if not comment_ids:
                self.logger.warning("HackerNews: no comments found in thread")
                return []

            # Cap and fetch concurrently in batches
            comment_ids = comment_ids[:self.MAX_COMMENTS]
            comments    = await self._fetch_comments(comment_ids)

            jobs = []
            for comment in comments:
                job = self._parse_comment(comment)
                if job:
                    jobs.append(job)

            self.logger.info(
                f"HackerNews: parsed {len(jobs)} jobs "
                f"from {len(comments)} comments"
            )
            return jobs

        except Exception as e:
            self.logger.error(
                f"HackerNews fetch failed: {e}", exc_info=True
            )
            return []

    # ─────────────────────────────────────
    # Thread discovery
    # ─────────────────────────────────────

    async def _find_latest_thread(self) -> int | None:
        """
        Use Algolia search to find the most recent
        "Who's Hiring" thread and return its HN item ID.
        """
        try:
            data = await self._get_json(self.SEARCH_URL)
            if not data or "hits" not in data:
                return None

            # Hits are sorted by relevance — find the most
            # recent one by checking the title pattern
            for hit in data["hits"]:
                title = hit.get("title", "").lower()
                if "who is hiring" in title or "who's hiring" in title:
                    return int(hit["objectID"])

            return None

        except Exception as e:
            self.logger.error(f"HN thread search error: {e}")
            return None

    async def _get_comment_ids(self, thread_id: int) -> list[int]:
        """Fetch the thread item and return its top-level comment IDs."""
        try:
            url  = self.ITEM_URL.format(thread_id)
            data = await self._get_json(url)
            if not data:
                return []
            return data.get("kids", [])
        except Exception as e:
            self.logger.error(f"HN _get_comment_ids error: {e}")
            return []

    # ─────────────────────────────────────
    # Comment fetching
    # ─────────────────────────────────────

    async def _fetch_comments(self, comment_ids: list[int]) -> list[dict]:
        """
        Fetch all comments concurrently using a semaphore
        to limit parallelism and avoid hammering the API.
        """
        semaphore = asyncio.Semaphore(self.CONCURRENCY)
        tasks     = [
            self._fetch_comment(cid, semaphore)
            for cid in comment_ids
        ]
        results   = await asyncio.gather(*tasks, return_exceptions=True)

        comments  = []
        for r in results:
            if isinstance(r, Exception):
                continue
            if r:
                comments.append(r)
        return comments

    async def _fetch_comment(
        self, comment_id: int, semaphore: asyncio.Semaphore
    ) -> dict | None:
        """Fetch a single comment item from the HN Firebase API."""
        async with semaphore:
            try:
                url  = self.ITEM_URL.format(comment_id)
                data = await self._get_json(url)
                # Skip deleted or dead comments
                if not data:
                    return None
                if data.get("deleted") or data.get("dead"):
                    return None
                if not data.get("text"):
                    return None
                return data
            except Exception as e:
                self.logger.warning(
                    f"HN comment {comment_id} fetch error: {e}"
                )
                return None

    # ─────────────────────────────────────
    # Parsing
    # ─────────────────────────────────────

    def _parse_comment(self, comment: dict) -> Job | None:
        """
        Parse a single HN comment into a Job object.

        HN job posts are free-form text. The community has
        an informal convention:

        Company | Role | Location | (Remote) | Salary | Tech stack
        ----------------------------------------------------------------
        "Stripe | Senior Backend Engineer | Remote | $180k | Python, Go"
        "Acme Corp | Full Stack Developer | NYC or Remote | React, Node"

        We parse the first line as structured data and treat
        the rest as the description.
        """
        try:
            raw_text    = comment.get("text", "")
            comment_id  = comment.get("id")
            created_at  = comment.get("time")  # epoch

            if not raw_text or not comment_id:
                return None

            # Clean HTML from the comment text
            clean_text  = self._clean_text(raw_text)
            if not clean_text:
                return None

            # Split into first line (structured) + rest (description)
            lines       = clean_text.split("\n")
            first_line  = lines[0].strip()
            description = "\n".join(lines[1:]).strip()[:1000]

            # Parse the pipe-delimited first line
            parsed      = self._parse_first_line(first_line)
            if not parsed:
                return None

            company     = parsed["company"]
            title       = parsed["title"]
            location    = parsed["location"]
            remote      = parsed["remote"]
            salary_str  = parsed["salary"]
            tags_str    = parsed["tags"]
            job_type    = parsed["job_type"]

            # Skip posts with no discernible title
            if not title or not company:
                return None

            # HN job URL points directly to the comment
            url = f"https://news.ycombinator.com/item?id={comment_id}"

            # Salary min for filtering
            salary_min  = self._parse_salary_min(salary_str)

            # Posted at from epoch
            posted_at   = self._epoch_to_iso(created_at)

            return Job(
                source      = self.SOURCE_NAME,
                external_id = self._safe_external_id(comment_id),
                title       = title,
                company     = company,
                url         = url,
                location    = location or "Remote",
                tags        = tags_str,
                salary      = salary_str,
                salary_min  = salary_min,
                remote      = remote,
                job_type    = job_type,
                description = description or clean_text[:1000],
                posted_at   = posted_at
            )

        except Exception as e:
            self.logger.warning(f"HN _parse_comment error: {e}")
            return None

    def _parse_first_line(self, line: str) -> dict | None:
        """
        Parse the pipe-delimited convention of HN job posts.

        Handles variable segment counts — not all posts follow
        the full convention. We extract what we can and leave
        the rest as None.

        Returns a dict of extracted fields or None if the line
        is too short to be a valid job post (e.g. just a greeting).
        """
        # Must have at least two pipe-delimited segments to be useful
        segments = [s.strip() for s in line.split("|")]

        if len(segments) < 2:
            # Try dash-delimited as fallback
            segments = [s.strip() for s in line.split(" - ")]
            if len(segments) < 2:
                return None

        company  = segments[0] if len(segments) > 0 else None
        title    = segments[1] if len(segments) > 1 else None

        if not company or not title:
            return None

        # Remaining segments — scan for location, remote,
        # salary, and tech tags
        rest        = " | ".join(segments[2:]).lower() if len(segments) > 2 else ""
        rest_full   = " | ".join(segments[2:])          if len(segments) > 2 else ""

        location    = self._extract_location(segments[2:])
        remote      = self._is_remote(rest, rest)
        salary_str  = self._extract_salary(rest_full)
        tags_str    = self._extract_tags(rest_full)
        job_type    = self._normalise_job_type(rest)

        return {
            "company":  company,
            "title":    title,
            "location": location,
            "remote":   remote,
            "salary":   salary_str,
            "tags":     tags_str,
            "job_type": job_type
        }

    def _extract_location(self, segments: list[str]) -> str | None:
        """
        Scan remaining segments for a location string.
        Location segments typically contain city names,
        country names, or "Remote".
        """
        location_hints = [
            "remote", "usa", "us", "uk", "europe", "canada",
            "australia", "worldwide", "anywhere", "onsite",
            "hybrid", "new york", "san francisco", "london",
            "berlin", "toronto", "singapore", "india"
        ]
        for seg in segments:
            seg_lower = seg.lower()
            if any(hint in seg_lower for hint in location_hints):
                return seg.strip()
        return None

    def _extract_salary(self, text: str) -> str | None:
        """
        Extract a salary string from free-form text.
        Handles patterns like:
            $120k-$160k
            $180,000
            120k-160k USD
            €80k
        """
        if not text:
            return None
        patterns = [
            r'\$[\d,]+k?\s*[-–]\s*\$[\d,]+k?',   # $120k-$160k
            r'[\$€£][\d,]+k?\+?',                  # $120k+ or €80k
            r'[\d,]+k\s*[-–]\s*[\d,]+k',           # 120k-160k
            r'[\d,]{3,}\s*[-–]\s*[\d,]{3,}',       # 120,000-160,000
        ]
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                return match.group(0).strip()
        return None

    def _extract_tags(self, text: str) -> str | None:
        """
        Scan free-form text for known tech keywords to use as tags.
        Same keyword list as WeWorkRemotely for consistency.
        """
        if not text:
            return None
        keywords = [
            "Python", "JavaScript", "TypeScript", "React", "Vue",
            "Angular", "Node.js", "Django", "FastAPI", "Flask",
            "AWS", "GCP", "Azure", "Docker", "Kubernetes",
            "PostgreSQL", "MySQL", "MongoDB", "Redis", "Kafka",
            "Go", "Golang", "Rust", "Java", "Kotlin", "Swift",
            "Ruby", "Rails", "PHP", "Laravel", "GraphQL",
            "Machine Learning", "ML", "AI", "LLM", "Data Science",
            "DevOps", "Linux", "Terraform", "CI/CD", "Elixir"
        ]
        text_lower = text.lower()
        found = [kw for kw in keywords if kw.lower() in text_lower]
        if not found:
            return None
        return ", ".join(found[:6])  # cap at 6 tags

    def _epoch_to_iso(self, epoch) -> str | None:
        """Convert HN epoch timestamp to ISO 8601 string."""
        if not epoch:
            return None
        try:
            return datetime.fromtimestamp(
                int(epoch), tz=timezone.utc
            ).isoformat()
        except (ValueError, OSError):
            return None

    # ─────────────────────────────────────
    # HTTP helper
    # ─────────────────────────────────────

    async def _get_json(self, url: str) -> dict | list | None:
        """Fetch JSON from any URL using shared or local session."""
        try:
            if self.session and not self.session.closed:
                async with self.session.get(
                    url, headers=self.HEADERS
                ) as resp:
                    if resp.status != 200:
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
            self.logger.warning(f"HN request timed out: {url}")
            return None
        except Exception as e:
            self.logger.error(f"HN _get_json error: {e}")
            return None
