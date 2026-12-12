"""Backend tests. Run from the backend folder:  python -m unittest discover -s tests -v

They need no API key and no database: Claude is replaced by a scripted fake client
and the data comes from the simulated restaurant.
"""

import os
import tempfile

# Settings are read once, so pin them before any `app` module is imported.
os.environ["DATA_BACKEND"] = "simulated"
os.environ["SIMULATED_TODAY"] = "2026-12-03"
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["QA_LOG_PATH"] = os.path.join(tempfile.mkdtemp(prefix="brain-test-"), "qa_log.jsonl")
