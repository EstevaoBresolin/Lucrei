"""Montagem da busca no ML e comparação entre o item do catálogo e o anúncio."""
from __future__ import annotations

import re
import unicodedata

from rapidfuzz import fuzz

MARCAS = [
    "Acrilex", "Bambola", "Bandeirante", "Bee Toys", "Bee", "Braskit", "Candide", "Copag",
    "Cotiplás", "Cotiplas", "Dalebol", "Diver", "Divertoys", "DM Toys", "Dute Toys", "Elka",
    "Estrela", "Etitoys", "Fun", "Gava", "GGB", "Grow", "Hasbro", "IOB", "JR Toys", "Kendy",
    "Kinsmart", "Le Chef", "Letron", "Lig Brink", "Mattel", "Multikids", "Omotcha", "Pica Pau",
    "Plasbrink", "Polibrinq", "Poliplac", "Puff", "Roma", "Samba Toys", "Samba", "Silmar",
    "Sunny", "Toyng", "Tris Toy", "Usual", "Welly", "Xalingo", "Zoop Toys", "Zoop", "Aquarela",
]

# palavras que só descrevem a embalagem do atacado e atrapalham a busca
RUIDO = [
    r"\bsolapa\b", r"\bna (?:cx|caixa|rede|solapa)\b", r"\brede\b", r"\bindiv\.?\b", r"\bsortid[oa]s?\b",
    r"\b(?:cx|caixa|display|pacote|pct)\s*c/\s*\d+\b", r"\bc/\s*\d+\s*(?:pçs|pcs|pecas|peças)?\b",
    r"\bref\.?\s*\S+", r"\bpeq\b", r"\bgde\b", r"[|·•]",
]


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s/]", " ", s)).strip()


def detectar_marca(nome: str) -> str | None:
    n = norm(nome)
    for marca in MARCAS:
        if re.search(rf"\b{re.escape(norm(marca))}\b", n):
            return marca
    return None


def montar_busca(nome: str, marca: str | None = None, max_palavras: int = 9) -> str:
    texto = nome
    for pat in RUIDO:
        texto = re.sub(pat, " ", texto, flags=re.I)
    palavras = [p for p in re.split(r"\s+", texto) if p]
    if marca and norm(marca) not in norm(texto):
        palavras.append(marca)
    return " ".join(palavras[:max_palavras]).strip()


UNIT_PATTERNS = [
    re.compile(r"\b(?:kit|combo|lote|caixa|cx|display|pacote|pct)\s*(?:c/|com|de)?\s*(\d{1,3})\b", re.I),
    re.compile(r"\b(\d{1,3})\s*(?:unidades|unid\.?|un\.?)\b", re.I),
    re.compile(r"^\s*(\d{1,2})\s+(?!anos|cm|mm|ml|g\b|kg|pe[cç]as|pcs|pçs|notas|cores)[a-zà-ú]", re.I),
]


def unidades_no_titulo(titulo: str) -> int:
    for pat in UNIT_PATTERNS:
        m = pat.search(titulo)
        if m:
            n = int(m.group(1))
            if 2 <= n <= 500:
                return n
    return 1


def score(nome: str, titulo: str, marca: str | None = None, ref: str | None = None) -> float:
    a, b = norm(montar_busca(nome, None, 20)), norm(titulo)
    s = 0.6 * fuzz.token_set_ratio(a, b) + 0.4 * fuzz.partial_ratio(a, b)
    if marca and norm(marca) in b:
        s += 8
    if ref and len(ref) >= 3 and re.search(rf"\b{re.escape(norm(ref))}\b", b):
        s += 12
    return min(100.0, s)
