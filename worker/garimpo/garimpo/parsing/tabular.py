"""Leitura de tabelas de preço em XLSX/CSV com detecção automática de colunas."""
from __future__ import annotations

import csv
import re
import unicodedata
from pathlib import Path

from .heuristic import PACK_RE, Item

SYNONYMS = {
    "nome": ["descricao", "produto", "nome", "item", "mercadoria"],
    "ref": ["ref", "referencia", "codigo", "cod", "sku"],
    "preco": ["preco", "valor", "unitario", "preco unit", "vlr", "r$"],
    "pacote": ["embalagem", "qtd", "quantidade", "caixa", "master", "multiplo", "cx"],
    "marca": ["marca", "fabricante"],
}


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", s.lower()).strip()


def _to_float(v) -> float | None:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[^\d,\.]", "", str(v))
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _rows(path: Path) -> list[list]:
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        rows: list[list] = []
        for ws in wb.worksheets:
            rows.extend([list(r) for r in ws.iter_rows(values_only=True)])
        return rows
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    dialect = csv.Sniffer().sniff(text[:4096], delimiters=";,\t")
    return [r for r in csv.reader(text.splitlines(), dialect)]


def _map_header(row: list) -> dict[str, int] | None:
    cols: dict[str, int] = {}
    for idx, cell in enumerate(row):
        c = _norm(cell)
        if not c:
            continue
        for key, words in SYNONYMS.items():
            if key not in cols and any(w == c or c.startswith(w) or w in c.split() for w in words):
                cols[key] = idx
                break
    return cols if {"nome", "preco"} <= cols.keys() else None


def parse_table(path: str | Path) -> list[Item]:
    rows = _rows(Path(path))
    header, start = None, 0
    for i, row in enumerate(rows[:40]):
        header = _map_header(row)
        if header:
            start = i + 1
            break
    if not header:
        return []
    items = []
    for row in rows[start:]:
        if len(row) <= max(header.values()):
            continue
        nome = str(row[header["nome"]] or "").strip()
        preco = _to_float(row[header["preco"]])
        if not nome or not preco or preco <= 0:
            continue
        pacote = 1
        if "pacote" in header:
            pacote = int(_to_float(row[header["pacote"]]) or 1) or 1
        else:
            m = PACK_RE.search(nome)
            pacote = int(m.group(1)) if m else 1
        ref = str(row[header["ref"]]).strip() if "ref" in header and row[header["ref"]] else None
        items.append(Item(nome=nome, preco=preco, ref=ref, pacote=pacote))
    return items
