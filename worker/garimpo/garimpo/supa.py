"""Cliente mínimo do Supabase (PostgREST, Storage e Edge Functions) para o worker.

Usa a service role, que ignora o RLS. Por isso todo select/update daqui filtra
por empresa_id e todo insert grava empresa_id explicitamente.
"""
from __future__ import annotations

from typing import Any

import httpx

BUCKET = "garimpo-catalogos"
TIPOS = {
    ".pdf": "application/pdf",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
    ".csv": "text/csv",
}


class SupaErro(RuntimeError):
    pass


class Supa:
    def __init__(self, url: str, chave: str, empresa_id: str, transport: httpx.BaseTransport | None = None,
                 timeout: float = 60):
        if not url or not chave or not empresa_id:
            raise SupaErro("Configure [supabase] url e empresa_id no config.toml e SUPABASE_SERVICE_ROLE_KEY no .env")
        self.empresa_id = empresa_id
        self.http = httpx.Client(base_url=url.rstrip("/"), timeout=timeout, transport=transport,
                                 headers={"apikey": chave, "Authorization": f"Bearer {chave}"})

    # --- helpers -------------------------------------------------------------
    @staticmethod
    def _ok(r: httpx.Response) -> httpx.Response:
        if r.status_code >= 400:
            raise SupaErro(f"{r.request.method} {r.request.url.path}: {r.status_code} {r.text[:400]}")
        return r

    def _filtros(self, filtros: dict[str, Any] | None) -> dict[str, Any]:
        return {"empresa_id": f"eq.{self.empresa_id}", **(filtros or {})}

    # --- tabelas ---------------------------------------------------------------
    def select(self, tabela: str, filtros: dict[str, Any] | None = None, colunas: str = "*",
               ordem: str | None = None, limite: int | None = None, pagina: int = 1000) -> list[dict]:
        """Filtros no formato do PostgREST: {"status": "eq.novo", "pontuacao": "gte.3"}."""
        params = {"select": colunas, **self._filtros(filtros)}
        if ordem:
            params["order"] = ordem
        out: list[dict] = []
        while True:
            n = pagina if limite is None else min(pagina, limite - len(out))
            if n <= 0:
                break
            r = self._ok(self.http.get(f"/rest/v1/{tabela}", params={**params, "limit": n, "offset": len(out)}))
            lote = r.json()
            out.extend(lote)
            if len(lote) < n:
                break
        return out

    def insert(self, tabela: str, linhas: list[dict] | dict, ignorar_duplicados: bool = False,
               on_conflict: str | None = None, mesclar: bool = False) -> list[dict]:
        """Devolve as linhas criadas (duplicadas ignoradas não voltam). mesclar=True atualiza a existente."""
        linhas = [linhas] if isinstance(linhas, dict) else linhas
        if not linhas:
            return []
        linhas = [{**l, "empresa_id": self.empresa_id} for l in linhas]
        prefer = ["return=representation"]
        params = {}
        if ignorar_duplicados or mesclar:
            prefer.append("resolution=merge-duplicates" if mesclar else "resolution=ignore-duplicates")
            if on_conflict:
                params["on_conflict"] = on_conflict
        r = self._ok(self.http.post(f"/rest/v1/{tabela}", json=linhas, params=params,
                                    headers={"Prefer": ",".join(prefer)}))
        return r.json()

    def update(self, tabela: str, filtros: dict[str, Any], valores: dict) -> list[dict]:
        if not filtros:
            raise SupaErro("update sem filtro")
        r = self._ok(self.http.patch(f"/rest/v1/{tabela}", params=self._filtros(filtros), json=valores,
                                     headers={"Prefer": "return=representation"}))
        return r.json()

    def um(self, tabela: str, filtros: dict[str, Any], colunas: str = "*") -> dict | None:
        rows = self.select(tabela, filtros, colunas, limite=1)
        return rows[0] if rows else None

    # --- storage ---------------------------------------------------------------
    def upload(self, caminho: str, conteudo: bytes, tipo: str = "application/octet-stream") -> None:
        if not caminho.startswith(self.empresa_id + "/"):
            raise SupaErro("o arquivo precisa ficar na pasta da empresa")
        self._ok(self.http.post(f"/storage/v1/object/{BUCKET}/{caminho}", content=conteudo,
                                headers={"Content-Type": tipo, "x-upsert": "true"}))

    def download(self, caminho: str) -> bytes:
        return self._ok(self.http.get(f"/storage/v1/object/{BUCKET}/{caminho}")).content

    # --- edge functions --------------------------------------------------------
    def funcao(self, nome: str, corpo: dict, timeout: float = 150) -> dict:
        r = self._ok(self.http.post(f"/functions/v1/{nome}", json={**corpo, "empresa_id": self.empresa_id},
                                    timeout=timeout))
        return r.json()


def conectar(cfg) -> Supa:
    s = cfg.section("supabase")
    return Supa(s.get("url", ""), cfg.secret("SUPABASE_SERVICE_ROLE_KEY"), s.get("empresa_id", ""))
