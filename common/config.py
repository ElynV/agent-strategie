"""Lecture de la configuration depuis .env : rien n'est écrit en dur dans le code."""

import os


def env_str(name: str, default: str) -> str:
    return os.getenv(name, default).strip()


def env_int(name: str, default: int) -> int:
    return int(os.getenv(name, str(default)))


def env_float(name: str, default: float) -> float:
    return float(os.getenv(name, str(default)))


def env_list(name: str, default: str) -> list[str]:
    return [x.strip() for x in os.getenv(name, default).split(",") if x.strip()]


def env_int_list(name: str, default: str) -> list[int]:
    return [int(x) for x in env_list(name, default)]


def env_map(name: str, default: str) -> dict[str, str]:
    """Lit "cle1:valeur1,cle2:valeur2" et renvoie un dictionnaire (clés en minuscules)."""
    out = {}
    for pair in env_list(name, default):
        if ":" in pair:
            k, v = pair.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out
