"""Fluxo `garimpo nuvem` contra um Supabase falso em memória (PostgREST + Storage + edge function)."""
from __future__ import annotations

import itertools
import json
import re
import uuid
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

PDF = Path(__file__).parent / "fixtures" / "bcl_bonecas.pdf"
EMP = "11111111-1111-1111-1111-111111111111"

DEFAULTS = {
    "garimpo_prospect": {"status": "novo", "emails": [], "whatsapps": [], "telefones": [], "pontuacao": 0,
                         "notas": None, "fornecedor_id": None, "dominio": None},
    "garimpo_mensagem": {"status": "pendente", "erro": None, "enviado_em": None, "tipo": "pedido"},
    "garimpo_catalogo": {"status": "pendente", "fornecedor_id": None},
    "garimpo_item": {},
    "garimpo_cotacao": {},
    "garimpo_busca": {},
    "garimpo_email_lido": {},
    "garimpo_rodada": {"resumo": {}, "erros": [], "fim": None},
}
UNIQUE = {"garimpo_prospect": ("empresa_id", "dominio"), "garimpo_mensagem": ("prospect_id", "canal", "destino", "tipo"),
          "garimpo_catalogo": ("empresa_id", "sha256"), "garimpo_busca": ("empresa_id", "consulta"),
          "garimpo_email_lido": ("empresa_id", "message_id")}


class FakeSupabase:
    def __init__(self):
        self.t: dict[str, list[dict]] = {k: [] for k in DEFAULTS}
        self.t["empresa"] = [{"id": EMP, "nome": "Loja Teste", "documento": "12.345.678/0001-90"}]
        self.t["garimpo_config"] = [{"empresa_id": EMP, "contato_nome": "Estevão", "cidade": "Caxias do Sul - RS",
                                     "contato_email": "compras@loja.com", "contato_whatsapp": None,
                                     "canais_venda": None, "nichos": {}}]
        self.t["ml_conta"] = [{"empresa_id": EMP, "ml_user_id": 1}]
        self.storage: dict[str, bytes] = {}
        self.seq = itertools.count(1)
        self.chamadas_funcao: list[dict] = []

    # --- filtros PostgREST ---
    @staticmethod
    def _casa(row: dict, col: str, expr: str) -> bool:
        v = row.get(col)
        if expr.startswith("eq."):
            return str(v).lower() == expr[3:].lower() if isinstance(v, bool) else str(v) == expr[3:]
        for op, fn in (("gte.", lambda a, b: a >= b), ("lt.", lambda a, b: a < b)):
            if expr.startswith(op):
                alvo = expr[len(op):]
                if v is None:
                    return False
                try:
                    return fn(float(v), float(alvo))
                except (TypeError, ValueError):
                    return fn(str(v), alvo)
        if expr.startswith("in.("):
            return str(v) in expr[4:-1].split(",")
        if expr == "is.true":
            return v is True
        if expr == "is.false":
            return v is False
        if expr == "is.null":
            return v is None
        if expr == "not.is.null":
            return v is not None
        if expr.startswith("cs."):
            alvo = json.loads("[" + expr[4:-1] + "]")
            return all(a in (v or []) for a in alvo)
        if expr.startswith("ilike."):
            return v is not None and str(v).lower() == expr[6:].lower()
        raise AssertionError(f"filtro não suportado: {col}={expr}")

    def _filtrar(self, rows, params):
        reservados = {"select", "order", "limit", "offset", "on_conflict"}
        for col, expr in params.multi_items():
            if col not in reservados:
                rows = [r for r in rows if self._casa(r, col, expr)]
        return rows

    def _view(self):
        out = []
        for i in self.t["garimpo_item"]:
            cots = [c for c in self.t["garimpo_cotacao"] if c["item_id"] == i["id"]]
            q = cots[-1] if cots else None
            preco = q and q["preco_ref"]
            margem = round((preco * 0.89 - 6 - i["custo_unit"]) / preco, 4) if preco else None
            out.append({"item_id": i["id"], "empresa_id": i["empresa_id"], "catalogo_id": i["catalogo_id"],
                        "nome": i["nome"], "formato": "unidade", "custo": i["custo_unit"], "preco_ml": preco,
                        "margem": margem, "fornecedor_nome": "BCL",
                        "oportunidade": margem is not None and margem >= 0.2 and not i["esgotado"]})
        return out

    def handler(self, req: httpx.Request) -> httpx.Response:
        path, p = req.url.path, req.url.params
        assert req.headers["authorization"] == "Bearer chave"
        if path.startswith("/storage/v1/object/garimpo-catalogos/"):
            chave = path.split("garimpo-catalogos/", 1)[1]
            if req.method == "POST":
                self.storage[chave] = req.content
                return httpx.Response(200, json={"Key": chave})
            return httpx.Response(200, content=self.storage[chave])
        if path == "/functions/v1/garimpo-cotar":
            return self._cotar(json.loads(req.content))
        tabela = path.removeprefix("/rest/v1/")
        if req.method == "GET":
            rows = self._view() if tabela == "garimpo_oportunidade" else list(self.t[tabela])
            rows = self._filtrar(rows, p)
            if "order" in p:
                col, _, dirc = p["order"].partition(".")
                rows.sort(key=lambda r: (r.get(col) is None, r.get(col) or 0), reverse=dirc == "desc")
            m = re.search(r"garimpo_prospect\(([^)]*)\)", p.get("select", ""))
            if m:
                rows = [{**r, "garimpo_prospect": next((x for x in self.t["garimpo_prospect"]
                                                        if x["id"] == r["prospect_id"]), None)} for r in rows]
            off, lim = int(p.get("offset", 0)), int(p.get("limit", 10 ** 6))
            return httpx.Response(200, json=rows[off:off + lim])
        if req.method == "POST":
            novos = []
            for linha in json.loads(req.content):
                linha = {**DEFAULTS[tabela], **linha}
                linha.setdefault("id", str(uuid.uuid4()))
                linha.setdefault("created_at", f"2026-12-11T00:00:{next(self.seq):05d}")
                linha.setdefault("recebido_em", linha["created_at"])
                u = UNIQUE.get(tabela)
                existente = next((r for r in self.t[tabela] if u and all(linha.get(c) is not None for c in u)
                                  and all(r.get(c) == linha.get(c) for c in u)), None)
                if existente:
                    if "merge-duplicates" in req.headers.get("prefer", ""):
                        existente.update({k: v for k, v in linha.items() if k not in ("id", "created_at", "recebido_em")})
                        novos.append(existente)
                        continue
                    if "ignore-duplicates" in req.headers.get("prefer", ""):
                        continue
                    return httpx.Response(409, json={"message": "duplicate"})
                self.t[tabela].append(linha)
                novos.append(linha)
            return httpx.Response(201, json=novos)
        if req.method == "PATCH":
            alvo = self._filtrar(self.t[tabela], p)
            for r in alvo:
                r.update(json.loads(req.content))
            return httpx.Response(200, json=alvo)
        raise AssertionError(req)

    def _cotar(self, corpo):
        self.chamadas_funcao.append(corpo)
        assert corpo["empresa_id"] == EMP
        itens = [i for i in self.t["garimpo_item"] if corpo.get("incluir_esgotados") or not i["esgotado"]]
        if corpo.get("item_ids"):
            itens = [i for i in itens if i["id"] in corpo["item_ids"]]
        if not corpo.get("forcar"):
            cotados = {c["item_id"] for c in self.t["garimpo_cotacao"]}
            itens = [i for i in itens if i["id"] not in cotados]
        lote = itens[: corpo.get("limite", 40)]
        for i in lote:
            self.t["garimpo_cotacao"].append({"item_id": i["id"], "preco_ref": round(i["custo_unit"] * 1.8, 2)})
        return httpx.Response(200, json={"cotados": len(lote), "match_fraco": 0, "sem_resultado": 0, "erros": [],
                                         "restantes": len(itens) - len(lote)})


@pytest.fixture()
def ambiente(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GARIMPO_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "chave")
    import importlib

    import garimpo.config as config
    importlib.reload(config)
    import garimpo.nuvem as nuvem
    importlib.reload(nuvem)
    import garimpo.cli as cli
    importlib.reload(cli)
    from garimpo.supa import Supa

    fake = FakeSupabase()
    monkeypatch.setattr(nuvem, "conectar",
                        lambda cfg: Supa("https://x.supabase.co", "chave", EMP, httpx.MockTransport(fake.handler)))
    run = CliRunner()
    assert run.invoke(cli.app, ["init"]).exit_code == 0
    toml = Path("config.toml")
    toml.write_text(toml.read_text().replace('empresa_id = ""', f'empresa_id = "{EMP}"'))
    return cli, run, fake


def test_contatar_aprovar_enviar(ambiente, monkeypatch):
    cli, run, fake = ambiente
    r = run.invoke(cli.app, ["nuvem", "adicionar", "Atacado X", "--email", "Vendas@AtacadoX.com",
                             "--whatsapp", "(11) 94462-3108", "--site", "https://www.atacadox.com.br"])
    assert r.exit_code == 0, r.output
    p = fake.t["garimpo_prospect"][0]
    assert p["dominio"] == "atacadox.com.br" and p["whatsapps"] == ["5511944623108"]
    # mesmo site de novo: não duplica
    run.invoke(cli.app, ["nuvem", "adicionar", "Atacado X", "--site", "https://atacadox.com.br"])
    assert len(fake.t["garimpo_prospect"]) == 1

    r = run.invoke(cli.app, ["nuvem", "contatar"])
    assert "2 mensagens" in r.output, r.output
    email = next(m for m in fake.t["garimpo_mensagem"] if m["canal"] == "email")
    assert "12.345.678/0001-90" in email["corpo"] and "Loja Teste" in email["assunto"]
    assert "Caxias do Sul" in email["corpo"]
    r = run.invoke(cli.app, ["nuvem", "contatar"])
    assert "0 mensagens" in r.output  # não duplica

    run.invoke(cli.app, ["nuvem", "aprovar", "--todos"])
    assert {m["status"] for m in fake.t["garimpo_mensagem"]} == {"aprovado"}
    enviados = []
    import garimpo.outreach as outreach
    monkeypatch.setenv("EMAIL_SENHA", "x")
    monkeypatch.setattr(outreach, "enviar_email", lambda *a: enviados.append(a[3]))
    r = run.invoke(cli.app, ["nuvem", "enviar"])
    assert r.exit_code == 0, r.output
    assert enviados == ["vendas@atacadox.com"]
    assert {m["status"] for m in fake.t["garimpo_mensagem"]} == {"enviado"}
    assert fake.t["garimpo_prospect"][0]["status"] == "contatado"
    assert "wa.me/5511944623108" in (Path("data") / "whatsapp_links.html").read_text()


@pytest.mark.skipif(not PDF.exists(), reason="sem PDF de exemplo")
def test_importar_ler_cotar(ambiente):
    cli, run, fake = ambiente
    run.invoke(cli.app, ["nuvem", "adicionar", "BCL", "--email", "vendas@bcl.com.br", "--site", "https://bcl.com.br"])
    fake.t["garimpo_mensagem"].append({"id": "m1", "empresa_id": EMP, "prospect_id": fake.t["garimpo_prospect"][0]["id"],
                                       "canal": "email", "destino": "vendas@bcl.com.br", "status": "enviado", "tipo": "pedido"})
    r = run.invoke(cli.app, ["nuvem", "importar", str(PDF), "--fornecedor", "vendas@bcl.com.br"])
    assert "registrado" in r.output, r.output
    cat = fake.t["garimpo_catalogo"][0]
    assert cat["arquivo_path"].startswith(f"{EMP}/{fake.t['garimpo_prospect'][0]['id']}/")
    assert fake.storage[cat["arquivo_path"]] == PDF.read_bytes()
    assert fake.t["garimpo_prospect"][0]["status"] == "catalogo_recebido"
    assert fake.t["garimpo_mensagem"][0]["status"] == "respondido"
    r = run.invoke(cli.app, ["nuvem", "importar", str(PDF)])
    assert "já importado" in r.output

    r = run.invoke(cli.app, ["nuvem", "ler"])
    assert r.exit_code == 0, r.output
    assert cat["status"] == "lido" and cat["total_itens"] > 100, r.output
    assert len(fake.t["garimpo_item"]) == cat["total_itens"]

    r = run.invoke(cli.app, ["nuvem", "cotar", "--lote", "50"])
    assert r.exit_code == 0, r.output
    nao_esgotados = [i for i in fake.t["garimpo_item"] if not i["esgotado"]]
    assert len(fake.t["garimpo_cotacao"]) == len(nao_esgotados)
    assert len(fake.chamadas_funcao) == -(-len(nao_esgotados) // 50)

    antes = len(fake.t["garimpo_cotacao"])
    r = run.invoke(cli.app, ["nuvem", "cotar", "--forcar", "--lote", "100"])
    assert len(fake.t["garimpo_cotacao"]) == antes + len(nao_esgotados), r.output

    r = run.invoke(cli.app, ["nuvem", "oportunidades", "--todas", "--top", "5"])
    assert r.exit_code == 0 and "unidade" in r.output, r.output
    r = run.invoke(cli.app, ["nuvem", "status"])
    assert "conta ML: conectada" in r.output and "catalogo  lido=1" in r.output, r.output


def test_achar_prospect_por_whatsapp(ambiente):
    _, _, fake = ambiente
    import garimpo.nuvem as nuvem
    from garimpo.supa import Supa

    sb = Supa("https://x.supabase.co", "chave", EMP, httpx.MockTransport(fake.handler))
    fake.t["garimpo_prospect"].append({"id": "p1", "empresa_id": EMP, "nome": "Pelúcias Y", "dominio": "pelucias.com",
                                       "emails": [], "whatsapps": ["5511987654321"], "status": "contatado"})
    assert nuvem.achar_prospect(sb, "5511987654321")["id"] == "p1"
    assert nuvem.achar_prospect(sb, "contato@pelucias.com")["id"] == "p1"
    assert nuvem.achar_prospect(sb, "pelúcias y")["id"] == "p1"
    nuvem.anotar(sb, fake.t["garimpo_prospect"][0], "whats: oi", "contatado", "respondeu")
    assert fake.t["garimpo_prospect"][0]["status"] == "respondeu"


@pytest.mark.skipif(not PDF.exists(), reason="sem PDF de exemplo")
def test_autopiloto(ambiente, monkeypatch):
    """Uma rodada sem ninguém: acha 2 fornecedores, baixa o catálogo público de um, pede ao outro,
    lê a resposta por e-mail com link, lê os catálogos, cota e registra a rodada."""
    cli, run, fake = ambiente
    import garimpo.baixar as baixar
    import garimpo.discovery as discovery
    import garimpo.intake as intake
    import garimpo.outreach as outreach
    from garimpo.discovery import Achado

    fake.t["garimpo_config"][0].update({"piloto_automatico": True, "envio_automatico": True, "buscas_por_dia": 2,
                                        "limite_envios_dia": 1, "lembrete_dias": 5, "pontuacao_minima": 3})
    monkeypatch.setenv("BRAVE_KEY", "k")
    monkeypatch.setenv("EMAIL_SENHA", "x")
    monkeypatch.setenv("EMAIL_USUARIO", "compras@loja.com")
    buscas = []

    def fake_desc(consultas, *a, log=print, **k):
        buscas.append(consultas[0])
        if len(buscas) > 1:
            return []
        com_pdf = Achado("Atacado Publica", "publica.com.br", "https://publica.com.br", consultas[0], 6,
                         emails={"vendas@publica.com.br"}, catalogos=["https://publica.com.br/tabela.pdf"])
        sem_pdf = Achado("Pelucias Fechada", "fechada.com.br", "https://fechada.com.br", consultas[0], 5,
                         emails={"comercial@fechada.com.br"}, whatsapps={"5511987654321"})
        return [com_pdf, sem_pdf]

    monkeypatch.setattr(discovery, "descobrir", fake_desc)
    monkeypatch.setattr(discovery, "ler_site", lambda *a, **k: None)
    monkeypatch.setattr(baixar, "baixar", lambda url: ("tabela.pdf", PDF.read_bytes()) if "publica" in url else None)
    enviados = []
    monkeypatch.setattr(outreach, "enviar_email", lambda *a: enviados.append(a[3]))
    monkeypatch.setattr(intake, "iterar_emails", lambda *a, **k: iter([
        ("<m1>", "comercial@fechada.com.br", "Re: pedido", [], "Segue: https://fechada.com.br/lista.pdf"),
        ("<m2>", "banco@x.com", "Boleto", [("boleto.pdf", b"%PDF-1.4 boleto")], ""),
    ]))

    r = run.invoke(cli.app, ["nuvem", "autopiloto"])
    assert r.exit_code == 0, r.output
    assert len(buscas) == 2
    pros = {p["dominio"]: p for p in fake.t["garimpo_prospect"]}
    # catálogo público baixado: não recebe pedido
    assert pros["publica.com.br"]["status"] == "catalogo_recebido"
    assert not [m for m in fake.t["garimpo_mensagem"] if m["prospect_id"] == pros["publica.com.br"]["id"]]
    # o outro recebe pedido por e-mail (enviado sozinho) e o WhatsApp fica para tocar na tela
    msgs = {m["canal"]: m for m in fake.t["garimpo_mensagem"] if m["prospect_id"] == pros["fechada.com.br"]["id"]}
    assert enviados == ["comercial@fechada.com.br"] and msgs["email"]["status"] in ("enviado", "respondido")
    assert msgs["whatsapp"]["status"] in ("pendente", "cancelado")
    # resposta com link (o fake só baixa links do "publica", então ficou como respondeu) e boleto ignorado
    assert pros["fechada.com.br"]["status"] == "respondeu"
    assert len(fake.t["garimpo_catalogo"]) == 1 and len(fake.t["garimpo_email_lido"]) == 2
    rod = fake.t["garimpo_rodada"][0]
    assert rod["fim"] and rod["resumo"]["fornecedores_novos"] == 2 and rod["resumo"]["catalogos_site"] == 1
    assert rod["resumo"]["itens_lidos"] > 100 and rod["resumo"]["cotados"] > 0, rod
    assert rod["resumo"]["enviados"] == 1 and not rod["erros"], rod

    # 2ª rodada: e-mails já lidos não são processados de novo; buscas seguem o rodízio
    r = run.invoke(cli.app, ["nuvem", "autopiloto"])
    assert r.exit_code == 0, r.output
    assert len(fake.t["garimpo_email_lido"]) == 2 and len(fake.t["garimpo_rodada"]) == 2
    assert len(set(buscas)) == 4


def test_autopiloto_desligado(ambiente):
    cli, run, fake = ambiente
    r = run.invoke(cli.app, ["nuvem", "autopiloto"])
    assert "desligado" in r.output and not fake.t["garimpo_rodada"]
