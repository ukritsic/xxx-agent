"""The worker process: takes jobs from PostgreSQL and runs them.

It listens on no port. Stop it or kill it at any time: another worker continues each job from
its last saved step.
"""

import asyncio
import contextlib
import logging
import signal

from agent_runtime import jobs
from agent_runtime.agent.loop import AgentRunner
from agent_runtime.config import Settings
from agent_runtime.ingestion.pipeline import Ingestion
from agent_runtime.jobs import Lease, LeaseLost
from agent_runtime.runs import lifecycle
from agent_runtime.services import Resources, open_resources

log = logging.getLogger("worker")
IDLE_S = 0.2
RETRY_BASE_S = 2


class Worker:
    def __init__(self, resources: Resources):
        self._pool = resources.services.pool
        self._settings = resources.settings
        self._ingestion = Ingestion(
            resources.services.store, resources.services.search, resources.settings.max_pages
        )
        self._runner = AgentRunner(resources.model, resources.settings)

    async def run_forever(self) -> None:
        async with asyncio.TaskGroup() as group:
            for _ in range(self._settings.worker_concurrency):
                group.create_task(self._consume())
            group.create_task(self._expire_approvals())

    async def _consume(self) -> None:
        while True:
            try:
                lease = await jobs.claim(self._pool, self._settings.lease_s)
                if lease:
                    await self.process(lease)
                else:
                    await asyncio.sleep(IDLE_S)
            except Exception:  # for example, the database is restarting
                log.exception("worker loop error")
                await asyncio.sleep(1)

    async def process(self, lease: Lease) -> None:
        """Run one job while renewing its lease. One bad job never stops the worker."""
        work = asyncio.create_task(self._handle(lease))
        heartbeat = asyncio.create_task(self._heartbeat(lease))
        try:
            await asyncio.wait({work, heartbeat}, return_when=asyncio.FIRST_COMPLETED)
            if not work.done():
                log.warning("lost the lease on job %s", lease.id)
                return
            await work
        except asyncio.CancelledError:
            await _stop(work)
            await lease.release(count_attempt=False)  # clean shutdown: hand over at once
            raise
        except LeaseLost:
            log.warning("job %s was taken over by another worker", lease.id)
        except Exception:
            log.exception("job %s failed (attempt %s)", lease.id, lease.attempts)
            await lease.release(delay_s=RETRY_BASE_S**lease.attempts)
        finally:
            await _stop(work, heartbeat)

    async def _handle(self, lease: Lease) -> None:
        if lease.attempts > self._settings.job_max_attempts:
            await self._give_up(lease)
        elif lease.kind == "run":
            await self._runner.run(lease)
        elif lease.kind == "ingest":
            await self._ingestion.ingest(lease)
        else:
            await self._ingestion.purge(lease)

    async def _give_up(self, lease: Lease) -> None:
        if lease.kind == "ingest":
            await self._ingestion.fail(lease, "The file could not be processed. Please try again.")
            return
        async with lease.tx() as conn:
            if lease.kind == "run":
                await lifecycle.finish(conn, lease.ref_id, "failed", "internal_error")
            await lease.complete(conn, "failed")

    async def _heartbeat(self, lease: Lease) -> None:
        """Returns only when the lease is lost."""
        while True:
            await asyncio.sleep(self._settings.lease_s / 3)
            try:
                if not await lease.renew(self._settings.lease_s):
                    return
            except Exception:
                log.exception("could not renew job %s", lease.id)

    async def _expire_approvals(self) -> None:
        while True:
            try:
                await self.expire_once()
            except Exception:
                log.exception("approval expiry failed")
            await asyncio.sleep(5)

    async def expire_once(self) -> None:
        await lifecycle.expire_approvals(self._pool)


async def _stop(*tasks: asyncio.Task) -> None:
    """Cancel the tasks and wait for them. Unlike `await task` in a suppress, this does not hide
    a shutdown that arrives in the meantime.
    """
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    async with open_resources(Settings()) as resources:
        task = asyncio.create_task(Worker(resources).run_forever())
        for sig in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(sig, task.cancel)
        log.info("worker started, model=%s", resources.model.name)
        with contextlib.suppress(asyncio.CancelledError):
            await task
        log.info("worker stopped")


if __name__ == "__main__":
    asyncio.run(main())
