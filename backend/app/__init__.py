"""Restaurant Brain backend (FastAPI + Claude agent loop)."""

import sys
from pathlib import Path

# Make the repo root importable so the Memory team's `memory` package can be used
# no matter which folder the server is started from.
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
