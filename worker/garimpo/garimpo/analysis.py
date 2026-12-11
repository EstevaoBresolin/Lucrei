"""Junta produtos + última cotação e calcula margem no melhor formato de venda."""
from __future__ import annotations

from dataclasses import dataclass

from .db import DB
from .pricing import Regras, custo_maximo, desconto_necessario, margem, preco_minimo

SQL = """
SELECT p.*, c.id AS catalogo, c.fornecedor_id, f.nome AS fornecedor,
       q.preco_ref, q.preco_min, q.preco_max, q.n_anuncios, q.score, q.titulo, q.link,
       q.observacao, q.consultado_em
FROM produtos p
JOIN catalogos c ON c.id = p.catalogo_id
LEFT JOIN fornecedores f ON f.id = c.fornecedor_id
LEFT JOIN cotacoes q ON q.id = (
    SELECT id FROM cotacoes WHERE produto_id = p.id ORDER BY consultado_em DESC LIMIT 1)
"""


@dataclass
class Linha:
    fornecedor: str
    produto: str
    ref: str | None
    marca: str | None
    esgotado: bool
    custo_catalogo: float
    pacote: int
    formato: str
    custo_venda: float
    preco_ml: float | None
    lucro: float | None
    margem: float | None
    custo_max: float | None
    desconto: float | None
    preco_min_alvo: float
    score: float | None
    n_anuncios: int | None
    titulo_ml: str | None
    link_ml: str | None
    observacao: str | None


def analisar(db: DB, r: Regras, fornecedor_id: int | None = None) -> list[Linha]:
    sql = SQL + (" WHERE c.fornecedor_id = ?" if fornecedor_id else "")
    linhas = []
    for row in db.q(sql, (fornecedor_id,) if fornecedor_id else ()):
        custo_u, pacote = row["custo_unit"], row["pacote"] or 1
        base = dict(
            fornecedor=row["fornecedor"] or "(sem fornecedor)", produto=row["nome"], ref=row["ref"],
            marca=row["marca"], esgotado=bool(row["esgotado"]), custo_catalogo=row["preco"], pacote=pacote,
            score=row["score"], n_anuncios=row["n_anuncios"], titulo_ml=row["titulo"], link_ml=row["link"],
            observacao=row["observacao"],
        )
        p = row["preco_ref"]
        if not p:
            linhas.append(Linha(**base, formato="unidade", custo_venda=custo_u, preco_ml=None, lucro=None,
                                margem=None, custo_max=None, desconto=None,
                                preco_min_alvo=round(preco_minimo(custo_u, r), 2)))
            continue
        opcoes = [("unidade", p, custo_u)]
        if pacote > 1:
            opcoes.append((f"kit {pacote}", p * pacote, row["preco"]))
        melhor = max(opcoes, key=lambda o: margem(o[1], o[2], r).margem)
        fmt, preco, custo = melhor
        res = margem(preco, custo, r)
        linhas.append(Linha(
            **base, formato=fmt, custo_venda=round(custo, 2), preco_ml=round(preco, 2),
            lucro=round(res.lucro, 2), margem=round(res.margem, 4),
            custo_max=round(custo_maximo(preco, r), 2),
            desconto=round(desconto_necessario(custo, preco, r), 4),
            preco_min_alvo=round(preco_minimo(custo, r), 2),
        ))
    return linhas
