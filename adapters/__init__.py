"""Choix de l'adaptateur selon API_MODE dans .env : le seul endroit qui connaît le mode."""

import os

from adapters.base import Adapter


def get_adapter() -> Adapter:
    mode = os.getenv("API_MODE", "simulateur").strip().lower()
    if mode == "production":
        from adapters.production import ProductionAdapter
        return ProductionAdapter(url=os.environ["API_URL"], key=os.environ["API_KEY"])
    if mode == "simulateur":
        from adapters.simulator import SimulatorAdapter
        return SimulatorAdapter(data_dir=os.getenv("MOCK_DATA_DIR", "mock_data"))
    raise ValueError(f"API_MODE inconnu : {mode!r} (attendu : simulateur ou production)")
