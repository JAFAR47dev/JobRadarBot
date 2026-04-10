### `services/matcher.py`
import asyncio
import logging
from db.database import (
    get_all_active_alerts,
    get_recent_jobs,
    insert_match,
    has_seen,
    is_pro
)

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────
# Data classes
# ─────────────────────────────────────────

from dataclasses import dataclass, field

@dataclass
class MatchResult:
    """
    Summary of a single matching run.
    Returned to the scheduler to trigger delivery.
    """
    total_alerts:   int = 0
    total_jobs:     int = 0
    total_matches:  int = 0
    matches:        list = field(default_factory=list)
    # Each entry: {"alert_id": int, "job_id": int,
    #              "user_id": int, "is_pro": bool}

    @property
    def has_matches(self) -> bool:
        return self.total_matches > 0


# ─────────────────────────────────────────
# Matching engine
# ─────────────────────────────────────────

class JobMatcher:
    """
    Matches newly fetched jobs against all active user alerts.

    Responsibilities:
    - Load all active alerts from DB
    - Load recently fetched jobs from DB
    - Run each alert against each job
    - Insert matches into DB
    - Return MatchResult to scheduler for delivery

    Does NOT send Telegram messages — delivery is
    handled separately by notifications/delivery.py
    """

    # Weight thresholds for scoring
    # A job must score above MIN_SCORE to be a match
    MIN_SCORE = 10

    # Scoring weights per signal
    SCORE_KEYWORD_TITLE      = 20   # keyword in job title
    SCORE_KEYWORD_TAGS       = 15   # keyword in tags
    SCORE_KEYWORD_DESCRIPTION = 8   # keyword in description
    SCORE_EXACT_TITLE        = 10   # bonus for exact phrase match in title
    SCORE_LOCATION_MATCH     = 5    # location matches alert location
    SCORE_JOB_TYPE_MATCH     = 5    # job type matches alert preference


    def __init__(self):
        self.loop = asyncio.get_event_loop()

    # ─────────────────────────────────────
    # Main entry point
    # ─────────────────────────────────────

    async def run(self, new_job_ids: list[int]) -> MatchResult:
        """
        Match a specific set of new job IDs against
        all active alerts.

        Called by the scheduler immediately after
        a fetch cycle that produced new jobs.
        """
        result = MatchResult()

        if not new_job_ids:
            return result

        # Load data
        alerts = await self.loop.run_in_executor(
            None, get_all_active_alerts
        )
        jobs   = await self.loop.run_in_executor(
            None, lambda: self._load_jobs(new_job_ids)
        )

        if not alerts or not jobs:
            return result

        result.total_alerts = len(alerts)
        result.total_jobs   = len(jobs)

        logger.info(
            f"Matcher: running {len(alerts)} alerts "
            f"against {len(jobs)} new jobs"
        )

        # Run matching
        for alert in alerts:
            for job in jobs:
                await self._match_one(alert, job, result)

        logger.info(
            f"Matcher: found {result.total_matches} matches"
        )
        return result

    # ─────────────────────────────────────
    # Core match logic
    # ─────────────────────────────────────

    async def _match_one(
        self,
        alert: dict,
        job: dict,
        result: MatchResult
    ):
        """
        Evaluate a single alert against a single job.
        Inserts a match record and appends to result
        if the job passes all filters and scores above
        the minimum threshold.
        """
        try:
            user_id = alert["user_id"]
            job_id  = job["id"]

            # Hard filters first — fast exits before scoring
            if not self._passes_hard_filters(alert, job):
                return

            # Skip jobs the user has already seen (Pro only)
            pro = await self.loop.run_in_executor(
                None, lambda: is_pro(user_id)
            )
            if pro:
                seen = await self.loop.run_in_executor(
                    None, lambda: has_seen(user_id, job_id)
                )
                if seen:
                    return

            # Score the job against the alert keywords
            score = self._score(alert, job)
            if score < self.MIN_SCORE:
                return

            # Insert match into DB
            inserted = await self.loop.run_in_executor(
                None, lambda: insert_match(alert["id"], job_id)
            )

            if inserted:
                result.total_matches += 1
                result.matches.append({
                    "alert_id": alert["id"],
                    "job_id":   job_id,
                    "user_id":  user_id,
                    "is_pro":   pro
                })

        except Exception as e:
            logger.error(
                f"Matcher: error on alert {alert.get('id')} "
                f"/ job {job.get('id')}: {e}",
                exc_info=True
            )

    # ─────────────────────────────────────
    # Hard filters
    # ─────────────────────────────────────

    def _passes_hard_filters(self, alert: dict, job: dict) -> bool:
        """
        Hard filters are binary pass/fail checks applied
        before scoring. A job that fails any hard filter
        is immediately excluded regardless of keyword match.

        Filters applied:
        1. Remote filter
        2. Job type filter
        3. Salary minimum filter
        4. Exclude keywords filter
        """

        # 1. Remote filter
        if alert["remote_only"] and not job["remote"]:
            return False

        # 2. Job type filter
        if alert["job_type"] and job["job_type"]:
            if alert["job_type"] != job["job_type"]:
                return False

        # 3. Salary minimum filter
        if alert["salary_min"] and job["salary_min"]:
            if job["salary_min"] < alert["salary_min"]:
                return False

        # 4. Exclude keywords
        if alert["exclude_keywords"]:
            excludes = [
                e.strip().lower()
                for e in alert["exclude_keywords"].split(",")
                if e.strip()
            ]
            combined = self._job_text(job).lower()
            if any(ex in combined for ex in excludes):
                return False

        return True

    # ─────────────────────────────────────
    # Scoring
    # ─────────────────────────────────────

    def _score(self, alert: dict, job: dict) -> int:
        """
        Score a job against an alert's keywords.

        Scoring philosophy:
        - Title match scores highest — if the keyword
          is in the job title it's almost certainly relevant
        - Tag match scores next — structured taxonomy signal
        - Description match scores lowest — keyword could
          appear in requirements, not the role itself
        - Bonus for exact phrase match in title
        - Bonus for location and job type alignment

        A job must exceed MIN_SCORE to be a match.
        This filters out weak description-only matches
        that would create noise.
        """
        keywords = [
            kw.strip().lower()
            for kw in alert["keywords"].split(",")
            if kw.strip()
        ]

        if not keywords:
            return 0

        title       = (job["title"]       or "").lower()
        tags        = (job["tags"]        or "").lower()
        description = (job["description"] or "").lower()
        location    = (job["location"]    or "").lower()

        score = 0

        for kw in keywords:
            # Title match
            if kw in title:
                score += self.SCORE_KEYWORD_TITLE

                # Exact phrase bonus — full word boundary match
                import re
                if re.search(rf'\b{re.escape(kw)}\b', title):
                    score += self.SCORE_EXACT_TITLE

            # Tags match
            if kw in tags:
                score += self.SCORE_KEYWORD_TAGS

            # Description match
            if description and kw in description:
                score += self.SCORE_KEYWORD_DESCRIPTION

        # Location bonus
        if alert["location"]:
            alert_loc = alert["location"].lower().strip()
            if alert_loc and alert_loc in location:
                score += self.SCORE_LOCATION_MATCH

        # Job type bonus
        if alert["job_type"] and job["job_type"]:
            if alert["job_type"] == job["job_type"]:
                score += self.SCORE_JOB_TYPE_MATCH

        return score

    # ─────────────────────────────────────
    # Utilities
    # ─────────────────────────────────────

    def _job_text(self, job: dict) -> str:
        """
        Combine all searchable text fields of a job
        into a single string for exclude keyword scanning.
        """
        return " ".join(filter(None, [
            job.get("title")       or "",
            job.get("company")     or "",
            job.get("tags")        or "",
            job.get("description") or "",
            job.get("location")    or "",
        ]))

    def _load_jobs(self, job_ids: list[int]) -> list:
        """
        Load specific jobs by their IDs from the DB.
        Used instead of get_recent_jobs so we only
        match against jobs from this fetch cycle.
        """
        from db.database import get_conn
        if not job_ids:
            return []

        conn = get_conn()
        c    = conn.cursor()

        # SQLite IN clause with parameterised placeholders
        placeholders = ",".join("?" * len(job_ids))
        c.execute(
            f"SELECT * FROM jobs WHERE id IN ({placeholders})",
            job_ids
        )
        rows = c.fetchall()
        conn.close()

        # Convert sqlite3.Row to dict for easier access
        return [dict(row) for row in rows]
