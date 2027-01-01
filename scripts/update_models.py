"""Regenerates src/metajot/data/models.json, the model and price list shipped
with the app, from models.dev:

    uv run python scripts/update_models.py
"""

import json

from metajot.catalog import BUNDLED_PATH, download_models

if __name__ == "__main__":
    data = download_models()
    BUNDLED_PATH.write_text(
        json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )
    for provider, models in data["providers"].items():
        print(f"{provider}: {len(models)} models")
