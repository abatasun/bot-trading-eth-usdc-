"""Shared pytest configuration for the eth-usdc-base-bot test suite.

Adds the repo root to ``sys.path`` so tests can ``import src.scanner.*`` (and
existing modules) without an editable install.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
