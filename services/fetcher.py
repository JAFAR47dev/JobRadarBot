### `services/fetcher.py`
import asyncio
import logging
from dataclasses import dataclass

from sources.remoteok       import RemoteOKSource
from sources.weworkremotely import WeWorkRemotelySource
from sources.hackernews     import HackerNewsSource
from sources.arbeitnow      import ArbeitnowSource
from sources.remotehub      import RemoteHubSource
from sources.jobicy         import JobicySource
from sources.base           import Job
from db.database            import insert_job, job_exists

logger = logging.getLogger(__name__)


@dataclass
class FetchResult:
    """
    Summary of a single fetch cycle.
    Returned to the scheduler so it can log and
    trigger the matcher only when new jobs exist.
    """
    total_fetched:  int = 0
    total_new:      int = 0
    total_skipped:  int = 0
    new_job_ids:    list = None
    errors:         dict = None  # source_name → error message

    def __post_init__(self):
        if self.new_job_ids is None:
            self.new_job_ids = []
        if self.errors is None:
            self.errors = {}

    @property
    def has_new_jobs(self) -> bool:
        return self.total_new > 0


class JobFetcher:
    """
    Orchestrates all source fetchers.

    Responsibilities:
    - Run all sources concurrently
    - Deduplicate across sources within a single cycle
    - Insert new jobs into the DB
    - Return a FetchResult summary to the caller

    Does NOT run matching or delivery — that is the
    scheduler's responsibility after fetching completes.
    """

    # HackerNews is slow (400 individual API calls)
    # Give it a longer timeout than the others
    SOURCE_TIMEOUTS = {
        "hackernews":     120,  # 2 minutes
        "weworkremotely": 30,
        "remoteok":       20,
        "arbeitnow":      30,
        "remotehub":      20,
        "jobicy":         20,
    }

    DEFAULT_TIMEOUT = 30

    def __init__(self, session=None):
        """
        session — shared aiohttp.ClientSession from bot_data.
        Passed through to each source so they reuse the
        same connection pool.
        """
        self.session = session
        self._sources = self._build_sources()

    def _build_sources(self) -> list:
        """Instantiate all sources with the shared session."""
        return [
            RemoteOKSource(session=self.session),
            WeWorkRemotelySource(session=self.session),
            HackerNewsSource(session=self.session),
            ArbeitnowSource(session=self.session),
            RemoteHubSource(session=self.session),
            JobicySource(session=self.session),
        ]

    # ─────────────────────────────────────
    # Main entry point
    # ─────────────────────────────────────

    async def run(self) -> FetchResult:
        """
        Run all sources concurrently and insert new jobs.
        Returns a FetchResult with counts and new job IDs.
        """
        logger.info("Fetcher: starting fetch cycle")

        # Run all sources concurrently with per-source timeouts
        raw_results = await self._fetch_all_sources()

        # Merge all Job objects from all sources
        all_jobs, errors = self._merge_results(raw_results)
        logger.info(
            f"Fetcher: {len(all_jobs)} total jobs across all sources"
        )

        # Deduplicate within this fetch cycle
        # (same job appearing in multiple sources)
        unique_jobs = self._dedupe_across_sources(all_jobs)
        logger.info(
            f"Fetcher: {len(unique_jobs)} after cross-source dedupe"
        )

        # Insert into DB — skip already-known jobs
        result = await self._insert_jobs(unique_jobs)
        result.errors = errors

        logger.info(
            f"Fetcher: cycle complete — "
            f"{result.total_new} new, "
            f"{result.total_skipped} skipped, "
            f"{len(result.errors)} source errors"
        )
        return result

    # ─────────────────────────────────────
    # Source execution
    # ─────────────────────────────────────

    async def _fetch_all_sources(self) -> list[tuple]:
        """
        Run every source concurrently with its own timeout.
        Returns a list of (source_name, result_or_exception) tuples.
        """
        tasks = []
        for source in self._sources:
            timeout = self.SOURCE_TIMEOUTS.get(
                source.SOURCE_NAME, self.DEFAULT_TIMEOUT
            )
            task = asyncio.create_task(
                self._run_source_with_timeout(source, timeout),
                name=source.SOURCE_NAME
            )
            tasks.append((source.SOURCE_NAME, task))

        results = []
        for source_name, task in tasks:
            try:
                jobs = await task
                results.append((source_name, jobs, None))
            except Exception as e:
                logger.error(
                    f"Fetcher: source {source_name} raised: {e}",
                    exc_info=True
                )
                results.append((source_name, [], str(e)))

        return results

    async def _run_source_with_timeout(
        self, source, timeout: int
    ) -> list[Job]:
        """
        Run a single source fetch with a hard timeout.
        Returns an empty list on timeout rather than raising.
        """
        try:
            return await asyncio.wait_for(
                source.fetch(), timeout=timeout
            )
        except asyncio.TimeoutError:
            logger.warning(
                f"Fetcher: {source.SOURCE_NAME} timed out "
                f"after {timeout}s"
            )
            return []

    # ─────────────────────────────────────
    # Deduplication
    # ─────────────────────────────────────

    def _merge_results(
        self, raw_results: list[tuple]
    ) -> tuple[list[Job], dict]:
        """
        Flatten all source results into a single job list.
        Collect any error messages for the FetchResult.
        """
        all_jobs = []
        errors   = {}

        for source_name, jobs, error in raw_results:
            if error:
                errors[source_name] = error
            if jobs:
                all_jobs.extend(jobs)
            logger.debug(
                f"Fetcher: {source_name} → {len(jobs)} jobs"
            )

        return all_jobs, errors

    def _dedupe_across_sources(self, jobs: list[Job]) -> list[Job]:
        """
        Remove duplicates that appear across multiple sources
        within the same fetch cycle.

        Deduplication strategy (in order):
        1. Exact match on (source, external_id) — primary key
        2. URL match — same job posted on multiple boards
        3. Title + company fuzzy match — catches reposts
           with slightly different IDs

        This runs in-memory before any DB writes.
        """
        seen_source_ids = set()
        seen_urls       = set()
        seen_title_co   = set()
        unique          = []

        for job in jobs:
            # 1. Source + external_id
            source_key = (job.source, job.external_id)
            if source_key in seen_source_ids:
                continue

            # 2. URL
            url_key = job.url.rstrip("/").lower() if job.url else None
            if url_key and url_key in seen_urls:
                continue

            # 3. Title + company (normalised)
            title_co_key = None
            if job.title and job.company:
                title_co_key = (
                    job.title.lower().strip(),
                    job.company.lower().strip()
                )
                if title_co_key in seen_title_co:
                    continue

            # Not a duplicate — add to unique set
            seen_source_ids.add(source_key)
            if url_key:
                seen_urls.add(url_key)
            if title_co_key:
                seen_title_co.add(title_co_key)

            unique.append(job)

        logger.debug(
            f"Fetcher: dedupe removed "
            f"{len(jobs) - len(unique)} duplicates"
        )
        return unique

    # ─────────────────────────────────────
    # DB insertion
    # ─────────────────────────────────────

    async def _insert_jobs(self, jobs: list[Job]) -> FetchResult:
        """
        Insert each unique job into the DB.
        insert_job returns None on duplicate (UNIQUE constraint)
        so we count new vs skipped cleanly.

        Runs synchronous DB calls in a thread executor to
        avoid blocking the event loop on large batches.
        """
        result = FetchResult(total_fetched=len(jobs))
        loop   = asyncio.get_event_loop()

        for job in jobs:
            try:
                job_id = await loop.run_in_executor(
                    None,
                    lambda j=job: insert_job(
                        source      = j.source,
                        external_id = j.external_id,
                        title       = j.title,
                        company     = j.company,
                        location    = j.location,
                        url         = j.url,
                        tags        = j.tags,
                        salary      = j.salary,
                        salary_min  = j.salary_min,
                        remote      = j.remote,
                        job_type    = j.job_type,
                        description = j.description,
                        posted_at   = j.posted_at
                    )
                )

                if job_id is not None:
                    result.total_new += 1
                    result.new_job_ids.append(job_id)
                else:
                    result.total_skipped += 1

            except Exception as e:
                logger.error(
                    f"Fetcher: DB insert failed for "
                    f"{job.source}/{job.external_id}: {e}"
                )
                result.total_skipped += 1

        return result

    # ─────────────────────────────────────
    # Utilities
    # ─────────────────────────────────────

    def update_session(self, session):
        """
        Update the shared session on all sources.
        Called if the session is recreated after a disconnect.
        """
        self.session = session
        for source in self._sources:
            source.session = session
        logger.info("Fetcher: session updated on all sources")

    def get_source_names(self) -> list[str]:
        """Return list of active source names — useful for logging."""
        return [s.SOURCE_NAME for s in self._sources]
