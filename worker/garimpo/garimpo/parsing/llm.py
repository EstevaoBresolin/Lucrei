"""Leitura de catálogos difíceis com um modelo de linguagem (opcional).

Usado quando o leitor heurístico acha poucos produtos. Envia o texto de cada
página e recebe JSON estruturado.
"""
from __future__ import annotations

import json
from pathlib import Path

import pdfplumber

from .heuristic import Item

PROMPT = """Extraia todos os produtos com preço desta página de catálogo de fornecedor.
Responda só com JSON: {"produtos": [{"nome": str, "ref": str|null, "marca": str|null,
"preco": number, "pacote": int, "esgotado": bool}]}.
"preco" é o valor em reais exatamente como impresso (preço do pacote, se for pacote);
"pacote" é a quantidade de unidades que esse preço compra (1 se não disser).
Ignore cabeçalhos, rodapés, endereço e textos institucionais.

PÁGINA:
"""


def parse_with_llm(path: str | Path, model: str, api_key: str, max_pages: int = 80) -> list[Item]:
    try:
        import anthropic
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("Instale o extra: pip install 'garimpo[llm]'") from exc

    client = anthropic.Anthropic(api_key=api_key)
    items: list[Item] = []
    with pdfplumber.open(path) as pdf:
        for pno, page in enumerate(pdf.pages[:max_pages], start=1):
            text = page.extract_text(layout=True) or ""
            if "R$" not in text and not any(ch.isdigit() for ch in text):
                continue
            msg = client.messages.create(
                model=model,
                max_tokens=4000,
                messages=[{"role": "user", "content": PROMPT + text[:15000]}],
            )
            raw = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
            raw = raw[raw.find("{"): raw.rfind("}") + 1]
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue
            for p in data.get("produtos", []):
                try:
                    items.append(Item(
                        nome=str(p["nome"]).strip(),
                        preco=float(p["preco"]),
                        ref=p.get("ref"),
                        pacote=int(p.get("pacote") or 1),
                        esgotado=bool(p.get("esgotado")),
                        pagina=pno,
                    ))
                except (KeyError, TypeError, ValueError):
                    continue
    return items
