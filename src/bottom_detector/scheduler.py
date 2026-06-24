"""Evaluation loop scheduling helpers for the Bottom Detector.

Aligns evaluations to 4-hour UTC boundaries (00:00, 04:00, 08:00, 12:00,
16:00, 20:00). Provides pure functions for computing the next boundary,
determining whether an evaluation should run, and calculating sleep duration.

Requirements: 9.1, 9.4, 9.6
"""

from __future__ import annotations

# 4-hour interval in seconds
_4H_SECONDS = 4 * 3600  # 14400


def next_4h_boundary(now_ts: int) -> int:
    """Compute the next 4H UTC boundary timestamp after *now_ts*.

    The 4H boundaries are: 00:00, 04:00, 08:00, 12:00, 16:00, 20:00 UTC.
    These correspond to Unix timestamps that are multiples of 14400 (4 * 3600).

    Parameters
    ----------
    now_ts : int
        Current Unix timestamp (seconds since epoch).

    Returns
    -------
    int
        Unix timestamp of the next 4H boundary strictly after *now_ts*.
    """
    # Find which 4H slot we're currently in, then advance to the next one.
    # Since Unix epoch (1970-01-01 00:00:00 UTC) is itself a 4H boundary,
    # multiples of 14400 are exactly the 4H UTC boundaries.
    current_slot = now_ts // _4H_SECONDS
    return (current_slot + 1) * _4H_SECONDS


def should_evaluate(last_eval_ts: int | None, now_ts: int) -> bool:
    """Determine whether an evaluation should run now.

    Returns True if:
    - No previous evaluation exists (last_eval_ts is None), OR
    - The last evaluation is >= 4 hours old relative to *now_ts*.

    This is used on restart to skip re-evaluation if the last eval is
    still fresh (< 4h old).

    Parameters
    ----------
    last_eval_ts : int | None
        Unix timestamp of the last completed evaluation, or None if
        no evaluation has been performed yet.
    now_ts : int
        Current Unix timestamp (seconds since epoch).

    Returns
    -------
    bool
        True if enough time has passed since the last evaluation.
    """
    if last_eval_ts is None:
        return True
    elapsed = now_ts - last_eval_ts
    return elapsed >= _4H_SECONDS


def seconds_until_next_boundary(now_ts: int) -> float:
    """Compute how many seconds to sleep until the next 4H boundary.

    The result is always in the range (0, 14400]. If *now_ts* is exactly
    on a boundary, returns 14400.0 (the full interval until the next one).

    Parameters
    ----------
    now_ts : int
        Current Unix timestamp (seconds since epoch).

    Returns
    -------
    float
        Number of seconds until the next 4H UTC boundary.
    """
    boundary = next_4h_boundary(now_ts)
    return float(boundary - now_ts)
