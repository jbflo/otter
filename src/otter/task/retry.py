"""Retry configuration for tasks."""

from __future__ import annotations

import random

from pydantic import BaseModel, field_validator


class RetryConfig(BaseModel):
    """Retry configuration for a task.

    When present on a :py:class:`otter.task.model.Spec`, the coordinator will
    automatically retry the task on failure using exponential back-off, up to
    ``max_attempts`` total runs (first attempt + retries).

    Example YAML::

        - name: download data
          source: https://api.example.com/data.json
          destination: data.json
          retry:
            max_attempts: 4
            delay: 2.0
            backoff: 2.0
            max_delay: 30.0
    """

    max_attempts: int = 3
    """Total number of attempts, including the first run.
    ``1`` means no retry (identical to omitting ``retry`` entirely)."""

    delay: float = 1.0
    """Base delay in seconds before the first retry."""

    backoff: float = 2.0
    """Exponential multiplier applied to ``delay`` on each successive retry."""

    max_delay: float = 60.0
    """Upper bound on the computed delay, in seconds."""

    jitter: bool = True
    """Whether to add ±25 % random jitter to the computed delay.

    Jitter spreads retries from multiple concurrent tasks so they don't all
    hammer the same endpoint at the same moment (thundering herd)."""

    @field_validator('max_attempts')
    @classmethod
    def _positive_attempts(cls, v: int) -> int:
        if v < 1:
            raise ValueError('max_attempts must be >= 1')
        return v

    @field_validator('delay', 'max_delay')
    @classmethod
    def _positive_delays(cls, v: float) -> float:
        if v <= 0:
            raise ValueError('delay and max_delay must be > 0')
        return v

    @field_validator('backoff')
    @classmethod
    def _positive_backoff(cls, v: float) -> float:
        if v < 1:
            raise ValueError('backoff must be >= 1')
        return v

    def compute_delay(self, attempt: int) -> float:
        """Return the delay (seconds) to wait before the given retry attempt.

        :param attempt: 1-indexed attempt number (1 = after first failure).
        :return: Delay in seconds, capped at ``max_delay`` and optionally jittered.
        """
        raw = min(self.delay * (self.backoff ** (attempt - 1)), self.max_delay)
        if self.jitter:
            raw *= random.uniform(0.75, 1.25)
        return raw
