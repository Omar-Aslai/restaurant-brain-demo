"""Reads restaurant data for the brain.

For now this reads made-up sample data from memory/sample_data/. The Memory
and Data team will replace it with a real database once the schema is done.
"""

import json
import os

SAMPLE_DIR = os.path.join(os.path.dirname(__file__), "sample_data")


def load_restaurant(restaurant_id: str) -> dict | None:
    """Returns all known data for one restaurant, or None if there is none."""
    path = os.path.join(SAMPLE_DIR, f"{restaurant_id}.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)
