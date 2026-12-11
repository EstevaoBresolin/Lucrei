from __future__ import annotations

from pathlib import Path

from .heuristic import Item, parse_pdf
from .tabular import parse_table

__all__ = ["Item", "read_catalog"]


def read_catalog(path: str | Path, llm: dict | None = None, api_key: str = "") -> tuple[list[Item], str]:
    """Lê um catálogo e devolve (itens, método)."""
    path = Path(path)
    ext = path.suffix.lower()
    if ext in (".xlsx", ".xlsm", ".csv", ".txt"):
        return parse_table(path), "tabela"
    if ext != ".pdf":
        raise ValueError(f"Formato não suportado: {ext}")

    items = parse_pdf(path)
    if len(items) >= 5:
        return items, "heuristica"
    if llm and llm.get("habilitado") and api_key:
        from .llm import parse_with_llm

        return parse_with_llm(path, llm.get("modelo", "claude-sonnet-5-5"), api_key), "llm"
    return items, "heuristica"
