"""Centralized error handling for Shorts Maker.

Backend-patterns skill (ECC, learned 2026-12-09):
- Centralized error handler, one shape for all failures.
- Retry with exponential backoff for transient failures
  (e.g. Whisper model download).
- Python version of the Node.js ApiError pattern in that skill.
  Stack stays Python + FastAPI, no switch to Node.js.

Every public function should return {"ok": True, ...} on success
or {"ok": False, "error": "<clear message>", ...} on failure,
never raise for a user-facing error like no-audio or bad format.
"""

import time


class ShortsMakerError(Exception):
    """Operational error with a user-readable message."""

    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def ok_result(**data):
    result = {"ok": True}
    result.update(data)
    return result


def error_result(message, **data):
    result = {"ok": False, "error": str(message)}
    result.update(data)
    return result


def retry_with_backoff(fn, max_retries=3, base_delay=1.0):
    """Run fn, retry on exception with 1s, 2s, 4s delays."""
    last_error = None
    for attempt in range(max_retries):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - retry then re-raise
            last_error = exc
            if attempt < max_retries - 1:
                time.sleep(base_delay * (2 ** attempt))
    raise last_error
