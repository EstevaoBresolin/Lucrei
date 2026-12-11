"""Cálculo de margem no Mercado Livre com as premissas do config [margem]."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Regras:
    taxa_ml: float = 0.11
    tarifa_fixa: float = 6.0
    limite_tarifa: float = 79.0
    frete_acima: float = 22.0
    margem_alvo: float = 0.20

    @classmethod
    def from_config(cls, cfg: dict) -> "Regras":
        campos = cls.__dataclass_fields__
        return cls(**{k: float(v) for k, v in cfg.items() if k in campos})

    def custo_venda_fixo(self, preco: float) -> float:
        """Tarifa fixa (abaixo do limite) ou frete (a partir do limite)."""
        return self.tarifa_fixa if preco < self.limite_tarifa else self.frete_acima


@dataclass(frozen=True)
class Resultado:
    preco: float
    custo: float
    comissao: float
    fixo: float
    lucro: float
    margem: float


def margem(preco: float, custo: float, r: Regras) -> Resultado:
    comissao = preco * r.taxa_ml
    fixo = r.custo_venda_fixo(preco)
    lucro = preco - comissao - fixo - custo
    return Resultado(preco, custo, comissao, fixo, lucro, lucro / preco if preco else 0.0)


def custo_maximo(preco: float, r: Regras, alvo: float | None = None) -> float:
    """Maior custo que ainda dá a margem-alvo vendendo a `preco`."""
    alvo = r.margem_alvo if alvo is None else alvo
    return preco * (1 - r.taxa_ml - alvo) - r.custo_venda_fixo(preco)


def preco_minimo(custo: float, r: Regras, alvo: float | None = None) -> float:
    """Menor preço de venda que atinge a margem-alvo para um custo dado."""
    alvo = r.margem_alvo if alvo is None else alvo
    fator = 1 - r.taxa_ml - alvo
    if fator <= 0:
        raise ValueError("Margem-alvo + comissão >= 100%")
    abaixo = (custo + r.tarifa_fixa) / fator
    if abaixo < r.limite_tarifa:
        return abaixo
    return max(r.limite_tarifa, (custo + r.frete_acima) / fator)


def desconto_necessario(custo: float, preco_ml: float, r: Regras, alvo: float | None = None) -> float:
    """Fração de desconto no custo para chegar na margem-alvo (0 se já atinge)."""
    teto = custo_maximo(preco_ml, r, alvo)
    if custo <= 0 or teto >= custo:
        return 0.0
    if teto <= 0:
        return 1.0
    return 1 - teto / custo
