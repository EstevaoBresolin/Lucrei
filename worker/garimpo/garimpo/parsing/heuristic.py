"""Leitor heurístico de catálogos em PDF.

Funciona com o formato mais comum de catálogo de distribuidora: cartões de
produto em uma ou mais colunas, com nome, uma linha de referência/código e uma
linha de preço ("R$ 12,90", às vezes "pacote c/6 · R$ 2,15 cada").
Também entende tabelas simples em que nome e preço estão na mesma linha.
"""
from __future__ import annotations

import re
import statistics
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber

PRICE_RE = re.compile(r"R\$\s*([\d\.]{1,9},\d{2})")
REF_RE = re.compile(r"\b(?:REF|Ref|ref|C[óo]d(?:igo)?|COD|SKU)\.?\s*:?\s*([A-Za-z0-9][\w\-\./]*)")
PACK_RE = re.compile(r"\b(?:pacote|pct|cx|caixa|display|kit|fardo|emb)\.?\s*(?:c/|com)\s*(\d{1,4})", re.I)
PACK_NAME_RE = re.compile(r"\b(?:display|cx|caixa|pacote|pct)\.?\s*c/\s*(\d{1,4})\b", re.I)
UNIT_PRICE_RE = re.compile(r"R\$\s*([\d\.]{1,9},\d{2})\s*cada", re.I)
NOISE = {"embalagem", "esgotado", "novidade", "lançamento", "lancamento", "promoção", "promocao"}
DETAIL_PREFIX = ("caixa:", "idade:", "estimula:", "dimens", "medida", "peso", "material:", "cor:")
INLINE_RE = re.compile(r"([^·]{1,40}?)\s*·\s*(?:REF|Ref|C[óo]d)\.?\s*:?\s*(\S+)\s*·\s*R\$\s*([\d\.]+,\d{2})(\s*·\s*esgotado)?", re.I)
VARIANT_LABEL_RE = re.compile(r"\S\s·\s[\w\-]{1,10}(\s|$)")
FRAG_RE = re.compile(r"^(?:[A-ZÇ]{1,3}\s?){1,4}$")
HEADER_RE = re.compile(r"preços de \d{2}/\d{2}/\d{4}|sujeitos à alteração|^ÍNDICE|^\d+\s*$", re.I)


@dataclass
class Item:
    nome: str
    preco: float
    ref: str | None = None
    pacote: int = 1
    esgotado: bool = False
    categoria: str | None = None
    pagina: int | None = None

    @property
    def custo_unit(self) -> float:
        return round(self.preco / max(self.pacote, 1), 4)


@dataclass
class _Line:
    text: str
    top: float
    bottom: float


@dataclass
class _Block:
    base: list[str] = field(default_factory=list)
    refs: list[tuple[str | None, str | None]] = field(default_factory=list)  # (variante, ref)
    esgotado: bool = False


def _money(s: str) -> float:
    return float(s.replace(".", "").replace(",", "."))


def _column_splits(words: list[dict], width: float, min_gap: float = 14.0) -> list[float]:
    """Acha faixas verticais vazias que separam colunas de cartões."""
    bins = int(width // 2) + 1
    cover = [0] * bins
    for w in words:
        for b in range(int(w["x0"] // 2), min(bins, int(w["x1"] // 2) + 1)):
            cover[b] += 1
    tol = max(1, len(words) // 200)  # cabeçalhos podem cruzar a faixa
    splits, start = [], None
    lo, hi = int(bins * 0.15), int(bins * 0.85)
    for b in range(lo, hi):
        if cover[b] <= tol:
            start = b if start is None else start
        else:
            if start is not None and (b - start) * 2 >= min_gap:
                splits.append((start + b))  # ponto médio em pt (bins de 2pt)
            start = None
    return [float(s) for s in splits]


def _lines(words: list[dict], tol: float = 3.0) -> list[_Line]:
    words = sorted(words, key=lambda w: (round(w["top"]), w["x0"]))
    lines: list[list[dict]] = []
    for w in words:
        if lines and abs(lines[-1][0]["top"] - w["top"]) <= tol:
            lines[-1].append(w)
        else:
            lines.append([w])
    out = []
    for ln in lines:
        ln.sort(key=lambda w: w["x0"])
        out.append(_Line(" ".join(w["text"] for w in ln),
                         min(w["top"] for w in ln), max(w["bottom"] for w in ln)))
    return out


def _is_category(text: str) -> bool:
    letters = re.sub(r"[^A-Za-zÀ-ú]", "", text)
    return len(letters) >= 5 and text.upper() == text and not PRICE_RE.search(text) and not REF_RE.search(text)


def _parse_column(lines: list[_Line], pagina: int, categoria: str | None) -> tuple[list[Item], str | None]:
    items: list[Item] = []
    if not lines:
        return items, categoria
    heights = [l.bottom - l.top for l in lines] or [10]
    gap_limit = statistics.median(heights) * 4.5
    frag: list[str] = []  # selos girados ("ESGOTADO" vira "D O / OT A / ES G")
    block = _Block()
    pending_name: list[str] = []
    prev_bottom = None

    def flush_name_from(idx: int) -> list[str]:
        # linhas acima da primeira REF, até um espaço grande ou linha de preço/categoria
        name, j, last_top = [], idx - 1, lines[idx].top
        while j >= 0:
            ln = lines[j]
            t = ln.text.strip()
            if last_top - ln.bottom > gap_limit or PRICE_RE.search(t) or _is_category(t) or HEADER_RE.search(t):
                break
            low = t.lower()
            if low not in NOISE and not low.startswith(DETAIL_PREFIX) and not REF_RE.search(t) and "·" not in t[:2]:
                name.insert(0, t)
            last_top = ln.top
            j -= 1
        # descarta legendas de variantes tipo "Capivara · 171 Porquinho · 165"
        return [n for n in name if not VARIANT_LABEL_RE.search(n)]

    for i, ln in enumerate(lines):
        t = ln.text.strip()
        if HEADER_RE.search(t):
            continue
        if _is_category(t) and not block.refs:
            categoria = t.title()
            continue
        if t.upper() == "ESGOTADO":
            block.esgotado = True
            continue
        if FRAG_RE.match(t):
            frag.extend(re.sub(r"\s", "", t))
            if not (Counter("ESGOTADO") - Counter(frag)):
                block.esgotado, frag = True, []
            continue

        ref_m = REF_RE.search(t)
        price_m = PRICE_RE.search(t)

        if ref_m and not price_m:
            if not block.refs:
                block.base = flush_name_from(i)
            last = 0
            for m in REF_RE.finditer(t):  # pode haver 2 variantes na mesma linha
                prefix = t[last: m.start()].strip(" ·-–:")
                block.refs.append((prefix or None, m.group(1)))
                last = m.end()
            prev_bottom = ln.bottom
            continue

        inline = list(INLINE_RE.finditer(t)) if price_m and not block.refs else []
        if inline:  # "Rosa · REF. 2136 · R$ 14,79   Azul · REF. 2099 · R$ 14,79 · esgotado"
            j = i
            while j > 0 and INLINE_RE.search(lines[j - 1].text):
                j -= 1
            base = " ".join(flush_name_from(j)).strip()
            for m in inline:
                var = m.group(1).strip(" ·")
                nome = f"{base} - {var}" if base else var
                items.append(Item(nome, _money(m.group(3)), m.group(2), 1, bool(m.group(4)), categoria, pagina))
            continue
        if price_m and not block.refs and UNIT_PRICE_RE.search(t) and PACK_RE.search(t[: price_m.start()]):
            continue  # linha "pacote c/6 · R$ 2,15 cada" já usada pelo item anterior
        if price_m:
            preco = _money(price_m.group(1))
            pack_m = PACK_RE.search(t)
            if not pack_m and i + 1 < len(lines) and "cada" in lines[i + 1].text.lower():
                pack_m = PACK_RE.search(lines[i + 1].text)
            if not pack_m and block.base:
                pack_m = PACK_NAME_RE.search(" ".join(block.base))
            pacote = int(pack_m.group(1)) if pack_m else 1
            if block.refs:
                base = " ".join(block.base).strip()
                for variante, ref in block.refs:
                    if variante and base:
                        nome = f"{base} - {variante}"
                    elif variante:
                        nome = f"{categoria} - {variante}" if categoria else variante
                    else:
                        nome = base
                    if nome:
                        items.append(Item(nome, preco, ref, pacote, block.esgotado, categoria, pagina))
                block, frag = _Block(), []
            else:
                # tabela: nome e preço na mesma linha
                nome = t[: price_m.start()].strip(" .:-–|")
                ref = None
                rm = REF_RE.search(nome)
                if rm:
                    ref = rm.group(1)
                    nome = (nome[: rm.start()] + nome[rm.end():]).strip(" .:-–|")
                if len(nome) >= 3 and not nome.lower().startswith(DETAIL_PREFIX):
                    items.append(Item(nome, preco, ref, pacote, False, categoria, pagina))
            prev_bottom = ln.bottom
            continue
        prev_bottom = ln.bottom
    return items, categoria


def parse_pdf(path: str | Path) -> list[Item]:
    items: list[Item] = []
    categoria = None
    with pdfplumber.open(path) as pdf:
        for pno, page in enumerate(pdf.pages, start=1):
            words = page.extract_words(x_tolerance=1.5, y_tolerance=2)
            if not words:
                continue
            splits = _column_splits(words, page.width)
            edges = [0.0, *splits, page.width + 1]
            # cabeçalho de página (largura total) é tratado na 1ª coluna
            for a, b in zip(edges, edges[1:]):
                col = [w for w in words if a <= (w["x0"] + w["x1"]) / 2 < b]
                got, categoria = _parse_column(_lines(col), pno, categoria)
                items.extend(got)
    return _dedupe(items)


def _dedupe(items: list[Item]) -> list[Item]:
    seen, out = set(), []
    for it in items:
        key = (it.ref or it.nome.lower(), it.preco)
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out
