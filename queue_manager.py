"""
Concurrency manager — controls simultaneous downloads via asyncio.Semaphore.
"""

import asyncio
import logging
from typing import Any, Coroutine

from config import Config

logger = logging.getLogger(__name__)


class TaskManager:
    """
    Manages concurrent download tasks with a global semaphore.
    Max concurrent tasks = Config.MAX_CONCURRENT (default 2).
    """

    def __init__(self) -> None:
        self._semaphore = asyncio.Semaphore(Config.MAX_CONCURRENT)
        self._active_tasks: dict[str, asyncio.Task] = {}
        self._task_counter: int = 0
        logger.info("TaskManager initialized — max concurrent: %d", Config.MAX_CONCURRENT)

    @property
    def active_count(self) -> int:
        """Number of currently active (running) tasks."""
        return Config.MAX_CONCURRENT - self._semaphore._value

    @property
    def is_full(self) -> bool:
        """True if all concurrency slots are occupied."""
        return self._semaphore._value == 0

    async def submit(
        self,
        coro: Coroutine,
        task_id: str | None = None,
    ) -> asyncio.Task:
        """
        Submit a coroutine for execution under the semaphore.
        Returns the asyncio.Task immediately (the caller can await it if needed).
        """
        if task_id is None:
            self._task_counter += 1
            task_id = f"task-{self._task_counter}"

        async def _wrapped() -> Any:
            async with self._semaphore:
                logger.info("Task %s started (active: %d)", task_id, self.active_count + 1)
                try:
                    return await coro
                except Exception:
                    logger.exception("Task %s failed", task_id)
                    raise
                finally:
                    self._active_tasks.pop(task_id, None)
                    logger.info("Task %s finished (active: %d)", task_id, self.active_count)

        task = asyncio.create_task(_wrapped(), name=task_id)
        self._active_tasks[task_id] = task
        return task
