"""Cliente da API do Mercado Livre (busca de anúncios) com OAuth.

O ML pede access token também nas consultas públicas. Crie um app em
https://developers.mercadolivre.com.br (Minhas aplicações), copie Client ID e
Client Secret e rode `garimpo ml-login` uma vez.
"""
from __future__ import annotations

import json
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

import httpx

from .matching import montar_busca, score, unidades_no_titulo

API = "https://api.mercadolibre.com"
AUTH = "https://auth.mercadolivre.com.br/authorization"


@dataclass
class Cotacao:
    busca: str
    preco_ref: float | None
    preco_min: float | None
    preco_max: float | None
    n_anuncios: int
    score: float
    titulo: str | None
    link: str | None
    unidades_anuncio: int
    observacao: str = ""


class MercadoLivre:
    def __init__(self, client_id: str, client_secret: str, redirect_uri: str, token_file: Path,
                 limite: int = 20, score_minimo: float = 62):
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.token_file = token_file
        self.limite = limite
        self.score_minimo = score_minimo
        self.http = httpx.Client(timeout=20, headers={"Accept": "application/json"})

    # --- OAuth --------------------------------------------------------------
    def url_autorizacao(self) -> str:
        return f"{AUTH}?{urlencode({'response_type': 'code', 'client_id': self.client_id, 'redirect_uri': self.redirect_uri})}"

    def trocar_codigo(self, code: str) -> None:
        self._salvar(self._post_token({
            "grant_type": "authorization_code", "code": code, "redirect_uri": self.redirect_uri,
        }))

    def _post_token(self, extra: dict) -> dict:
        r = self.http.post(f"{API}/oauth/token", data={
            "client_id": self.client_id, "client_secret": self.client_secret, **extra,
        })
        r.raise_for_status()
        data = r.json()
        data["expira_em"] = time.time() + int(data.get("expires_in", 21600)) - 120
        return data

    def _salvar(self, data: dict) -> None:
        self.token_file.write_text(json.dumps(data), encoding="utf-8")

    def _token(self) -> str:
        if not self.token_file.exists():
            raise RuntimeError("Sem token do ML. Rode `garimpo ml-login`.")
        data = json.loads(self.token_file.read_text(encoding="utf-8"))
        if time.time() >= data.get("expira_em", 0):
            data = self._post_token({"grant_type": "refresh_token", "refresh_token": data["refresh_token"]})
            self._salvar(data)
        return data["access_token"]

    # --- busca --------------------------------------------------------------
    def buscar(self, q: str) -> list[dict]:
        for tentativa in range(4):
            r = self.http.get(f"{API}/sites/MLB/search", params={"q": q, "limit": self.limite},
                              headers={"Authorization": f"Bearer {self._token()}"})
            if r.status_code == 429:
                time.sleep(2 ** tentativa)
                continue
            r.raise_for_status()
            return r.json().get("results", [])
        return []

    def cotar(self, nome: str, marca: str | None, ref: str | None) -> Cotacao:
        q = montar_busca(nome, marca)
        resultados = [r for r in self.buscar(q) if r.get("condition", "new") == "new" and r.get("price")]
        return avaliar_resultados(q, nome, marca, ref, resultados, self.score_minimo)


def avaliar_resultados(q: str, nome: str, marca: str | None, ref: str | None,
                       resultados: list[dict], score_minimo: float) -> Cotacao:
    """Separa anúncios parecidos, converte kits para preço por unidade e tira a mediana."""
    avaliados = []
    for r in resultados:
        titulo = r.get("title", "")
        un = unidades_no_titulo(titulo)
        avaliados.append({
            "score": score(nome, titulo, marca, ref),
            "unit": float(r["price"]) / un,
            "un": un,
            "titulo": titulo,
            "link": r.get("permalink"),
        })
    if not avaliados:
        return Cotacao(q, None, None, None, 0, 0, None, None, 1, "sem resultados")

    bons = [a for a in avaliados if a["score"] >= score_minimo]
    obs = ""
    if not bons:
        bons = sorted(avaliados, key=lambda a: -a["score"])[:3]
        obs = "match fraco"
    bons.sort(key=lambda a: -a["score"])
    top = bons[:7]
    precos = [a["unit"] for a in top]
    melhor = top[0]
    return Cotacao(
        busca=q,
        preco_ref=round(statistics.median(precos), 2),
        preco_min=round(min(precos), 2),
        preco_max=round(max(precos), 2),
        n_anuncios=len(bons),
        score=round(melhor["score"], 1),
        titulo=melhor["titulo"],
        link=melhor["link"],
        unidades_anuncio=melhor["un"],
        observacao=obs,
    )
