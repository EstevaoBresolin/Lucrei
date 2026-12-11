"""Comandos `garimpo nuvem ...`: o fluxo gravando no Supabase do Apura.

Tabelas garimpo_*, bucket garimpo-catalogos e edge function garimpo-cotar.
`garimpo nuvem autopiloto` faz tudo sozinho (feito para rodar agendado todo dia):
busca fornecedores, baixa catálogos públicos dos sites, pede catálogo a quem não publica,
cobra quem não respondeu, lê a caixa de e-mail, lê os catálogos e cota no Mercado Livre.
"""
from __future__ import annotations

import hashlib
import random
import re
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import typer

from .config import Config, load_config
from .supa import TIPOS, Supa, conectar

app = typer.Typer(add_completion=False, help="Fluxo gravando no Supabase (Apura)")
CFG_OPT = typer.Option("config.toml", "--config", "-c", help="Arquivo de configuração")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
CATALOGO_RE = re.compile(r"cat[aá]logo|tabela|lista de pre[cç]o|pre[cç]os|price", re.I)
CONFIG_PADRAO = {
    "margem_alvo": 0.2, "score_minimo": 62, "dias_validade_cotacao": 7, "piloto_automatico": False,
    "envio_automatico": False, "limite_envios_dia": 20, "buscas_por_dia": 6, "lembrete_dias": 5,
    "pontuacao_minima": 3, "nichos": {},
}


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def _iso(d: datetime) -> str:
    return d.isoformat(timespec="seconds")


def _ctx(config: str) -> tuple[Config, Supa]:
    cfg = load_config(config)
    return cfg, conectar(cfg)


def _slug(s: str) -> str:
    return re.sub(r"[^\w\-]+", "_", s.lower(), flags=re.ASCII).strip("_")[:60] or "catalogo"


def config_garimpo(sb: Supa) -> dict:
    return {**CONFIG_PADRAO, **{k: v for k, v in (sb.um("garimpo_config", {}) or {}).items() if v is not None}}


# --- identidade usada nas mensagens ---------------------------------------------
def identidade(cfg: Config, sb: Supa) -> dict:
    """[empresa] do config.toml (sem os valores de exemplo), sobrescrito pelo que estiver no Apura."""
    ident = {k: str(v) for k, v in cfg.empresa.items() if "00.000.000" not in str(v) and "Sua " not in str(v)
             and "sualoja" not in str(v) and "90000-0000" not in str(v)}
    emp = sb.http.get("/rest/v1/empresa", params={"id": f"eq.{sb.empresa_id}", "select": "nome,documento"})
    emp = (emp.json() or [{}])[0] if emp.status_code < 400 else {}
    gc = sb.um("garimpo_config", {}) or {}
    pares = {
        "nome_fantasia": gc.get("nome_fantasia") or emp.get("nome"), "razao_social": gc.get("razao_social"),
        "cnpj": gc.get("cnpj") or emp.get("documento"),
        "contato_nome": gc.get("contato_nome"), "email": gc.get("contato_email"),
        "whatsapp": gc.get("contato_whatsapp"), "cidade": gc.get("cidade"), "canais_venda": gc.get("canais_venda"),
    }
    for k, v in pares.items():
        if v:
            ident[k] = str(v)
    ident.setdefault("razao_social", ident.get("nome_fantasia", ""))
    ident.setdefault("canais_venda", "Mercado Livre e Shopee")
    for k in ("email", "whatsapp"):
        ident.setdefault(k, "")
    return ident


def falta_identidade(ident: dict) -> list[str]:
    return [k for k in ("contato_nome", "nome_fantasia", "cnpj", "cidade") if not ident.get(k)]


def _nichos(cfg: Config, gc: dict) -> dict:
    return {**cfg.nichos, **(gc.get("nichos") or {})}


# --- prospects --------------------------------------------------------------------
def achar_prospect(sb: Supa, ref: str) -> dict | None:
    """Por id, domínio, e-mail, WhatsApp ou nome."""
    ref = ref.strip()
    if UUID_RE.match(ref):
        return sb.um("garimpo_prospect", {"id": f"eq.{ref}"})
    if "@" in ref:
        p = sb.um("garimpo_prospect", {"emails": f'cs.{{"{ref.lower()}"}}'})
        return p or sb.um("garimpo_prospect", {"dominio": f"eq.{ref.split('@')[-1].lower()}"})
    digitos = re.sub(r"\D", "", ref)
    if len(digitos) >= 10 and len(digitos) == len(ref.replace("+", "").replace(" ", "").replace("-", "")):
        num = digitos if digitos.startswith("55") else "55" + digitos
        return sb.um("garimpo_prospect", {"whatsapps": f'cs.{{"{num}"}}'})
    if "." in ref and " " not in ref:
        p = sb.um("garimpo_prospect", {"dominio": f"eq.{ref.lower().removeprefix('www.')}"})
        if p:
            return p
    return sb.um("garimpo_prospect", {"nome": f"ilike.{ref}"})


def anotar(sb: Supa, prospect: dict, nota: str, status_de: str | None = None, status_para: str | None = None) -> None:
    valores = {"notas": ((prospect.get("notas") or "") + f"\n[{_iso(_agora())[:16]}] {nota}").strip()}
    if status_para and (status_de is None or prospect.get("status") == status_de):
        valores["status"] = status_para
    sb.update("garimpo_prospect", {"id": f"eq.{prospect['id']}"}, valores)


# --- catálogos --------------------------------------------------------------------
def registrar_catalogo(sb: Supa, conteudo: bytes, nome_arquivo: str, prospect: dict | None,
                       origem: str, url_origem: str | None = None) -> dict | None:
    """Sobe o arquivo para o bucket e cria o catálogo pendente. None se já existia."""
    ext = Path(nome_arquivo).suffix.lower()
    if ext not in TIPOS:
        raise typer.BadParameter(f"formato não suportado: {ext} (use PDF, XLSX ou CSV)")
    sha = hashlib.sha256(conteudo).hexdigest()
    if sb.um("garimpo_catalogo", {"sha256": f"eq.{sha}"}, "id"):
        return None
    pasta = prospect["id"] if prospect else "sem_fornecedor"
    caminho = f"{sb.empresa_id}/{pasta}/{datetime.now():%Y%m%d_%H%M%S}_{_slug(Path(nome_arquivo).stem)}{ext}"
    sb.upload(caminho, conteudo, TIPOS[ext])
    linha = {"arquivo_path": caminho, "nome_original": nome_arquivo, "sha256": sha, "origem": origem,
             "url_origem": url_origem, "prospect_id": prospect["id"] if prospect else None,
             "fornecedor_id": prospect.get("fornecedor_id") if prospect else None}
    criado = sb.insert("garimpo_catalogo", linha, ignorar_duplicados=True, on_conflict="empresa_id,sha256")
    if prospect and criado:
        if prospect.get("status") not in ("analisado", "aprovado", "descartado"):
            sb.update("garimpo_prospect", {"id": f"eq.{prospect['id']}"}, {"status": "catalogo_recebido"})
            prospect["status"] = "catalogo_recebido"
        sb.update("garimpo_mensagem", {"prospect_id": f"eq.{prospect['id']}", "status": "eq.enviado"},
                  {"status": "respondido"})
        # quem já mandou (ou publicou) catálogo não precisa receber pedido nem lembrete
        sb.update("garimpo_mensagem", {"prospect_id": f"eq.{prospect['id']}", "status": "in.(pendente,aprovado)"},
                  {"status": "cancelado", "erro": "catálogo já recebido"})
    return criado[0] if criado else None


def baixar_e_registrar(sb: Supa, urls: list[str], prospect: dict | None, origem: str, maximo: int = 3,
                       log=typer.echo) -> int:
    from .baixar import baixar

    n = 0
    for url in urls[: maximo * 3]:
        if n >= maximo:
            break
        arq = baixar(url)
        if not arq:
            continue
        nome, conteudo = arq
        if registrar_catalogo(sb, conteudo, nome, prospect, origem, url):
            n += 1
            log(f"  catálogo baixado: {nome} ({(prospect or {}).get('nome', 'sem fornecedor')})")
    return n


def ler_catalogo(sb: Supa, cat: dict, cfg_llm: dict, chave_llm: str) -> tuple[int, str]:
    from .matching import detectar_marca
    from .parsing import read_catalog

    ext = Path(cat["arquivo_path"]).suffix.lower()
    with tempfile.TemporaryDirectory() as tmp:
        arq = Path(tmp) / f"catalogo{ext}"
        arq.write_bytes(sb.download(cat["arquivo_path"]))
        itens, metodo = read_catalog(arq, cfg_llm, chave_llm)
    linhas = [{
        "catalogo_id": cat["id"], "nome": it.nome[:300], "ref": it.ref, "marca": detectar_marca(it.nome),
        "categoria": it.categoria, "preco": round(it.preco, 2), "pacote": max(int(it.pacote), 1),
        "custo_unit": round(it.custo_unit, 4), "esgotado": bool(it.esgotado), "pagina": it.pagina,
    } for it in itens if it.preco and it.preco > 0]
    for i in range(0, len(linhas), 500):
        sb.insert("garimpo_item", linhas[i:i + 500])
    sb.update("garimpo_catalogo", {"id": f"eq.{cat['id']}"},
              {"status": "lido" if linhas else "erro", "metodo": metodo, "total_itens": len(linhas),
               "erro": None if linhas else "nenhum produto com preço encontrado (pode ser catálogo sem preços)"})
    return len(linhas), metodo


# --- etapas (usadas pelos comandos e pelo autopiloto) ------------------------------
def etapa_descobrir(cfg: Config, sb: Supa, consultas: list[tuple[str, str]], log=typer.echo) -> dict:
    """consultas = [(nicho, consulta)]. Grava prospects novos e baixa catálogos públicos dos sites."""
    from .discovery import descobrir as _desc

    b = cfg.section("busca")
    provider = b.get("provider", "serpapi")
    if not cfg.secret("SERPAPI_KEY" if provider == "serpapi" else "BRAVE_KEY"):
        raise RuntimeError("sem chave de busca na web: defina BRAVE_KEY ou SERPAPI_KEY")
    conhecidos = {r["dominio"] for r in sb.select("garimpo_prospect", {"dominio": "not.is.null"}, "dominio")}
    novos, cats = 0, 0
    for nicho, consulta in consultas:
        achados = _desc([consulta], provider, int(b.get("resultados_por_consulta", 10)),
                        b.get("ignorar_dominios", []), conhecidos, cfg.secret("SERPAPI_KEY"), cfg.secret("BRAVE_KEY"),
                        log=log)
        conhecidos |= {a.dominio for a in achados}
        linhas = [{"nome": a.nome, "dominio": a.dominio, "site": a.site, "nicho": nicho, "fonte": a.fonte,
                   "pontuacao": a.pontuacao, "emails": sorted(a.emails), "whatsapps": sorted(a.whatsapps),
                   "telefones": sorted(a.telefones), "catalogos_site_em": _iso(_agora())} for a in achados]
        criados = sb.insert("garimpo_prospect", linhas, ignorar_duplicados=True, on_conflict="empresa_id,dominio")
        novos += len(criados)
        por_dominio = {p["dominio"]: p for p in criados}
        for a in achados:
            if a.catalogos and a.dominio in por_dominio:
                cats += baixar_e_registrar(sb, a.catalogos, por_dominio[a.dominio], "site", log=log)
        sb.insert("garimpo_busca", {"consulta": consulta, "nicho": nicho, "executada_em": _iso(_agora()),
                                    "resultados": len(achados), "novos": len(criados)},
                  mesclar=True, on_conflict="empresa_id,consulta")
    return {"fornecedores_novos": novos, "catalogos_site": cats}


def proximas_consultas(cfg: Config, sb: Supa, gc: dict, n: int) -> list[tuple[str, str]]:
    """As n consultas feitas há mais tempo (as nunca feitas primeiro)."""
    feitas = {r["consulta"]: r["executada_em"] for r in sb.select("garimpo_busca", colunas="consulta,executada_em")}
    todas = [(nicho, q) for nicho, cfg_n in _nichos(cfg, gc).items() for q in cfg_n.get("consultas", [])]
    todas.sort(key=lambda x: (feitas.get(x[1]) or "", random.random()))
    return todas[:n]


def etapa_catalogos_sites(sb: Supa, limite: int = 15, dias: int = 30, log=typer.echo) -> int:
    """Revisita sites de fornecedores sem catálogo procurando PDF/planilha publicada."""
    from .discovery import ler_site

    corte = _iso(_agora() - timedelta(days=dias))
    alvos = [p for p in sb.select("garimpo_prospect", {"site": "not.is.null", "status": "in.(novo,contatado,respondeu)"},
                                  ordem="pontuacao.desc", limite=200)
             if not p.get("catalogos_site_em") or p["catalogos_site_em"] < corte][:limite]
    n = 0
    for p in alvos:
        a = ler_site(p["site"], fonte="revisita")
        valores: dict = {"catalogos_site_em": _iso(_agora())}
        if a:
            novos_e = sorted(set(a.emails) - set(p["emails"]))
            novos_w = sorted(set(a.whatsapps) - set(p["whatsapps"]))
            if novos_e:
                valores["emails"] = p["emails"] + novos_e
            if novos_w:
                valores["whatsapps"] = p["whatsapps"] + novos_w
            n += baixar_e_registrar(sb, a.catalogos, p, "site", log=log)
        sb.update("garimpo_prospect", {"id": f"eq.{p['id']}"}, valores)
    return n


def etapa_pedidos(cfg: Config, sb: Supa, ident: dict, canais: list[str], min_pontos: float, limite: int,
                  aprovar: bool) -> int:
    """Cria pedidos de catálogo para fornecedores novos com contato. aprovar=True já deixa na fila de envio."""
    from .outreach import ASSUNTO, EMAIL, WHATSAPP

    prospects = sb.select("garimpo_prospect", {"status": "eq.novo", "pontuacao": f"gte.{min_pontos}"},
                          ordem="pontuacao.desc", limite=limite)
    wa_api = cfg.section("whatsapp").get("modo") == "cloud_api"
    linhas = []
    for p in prospects:
        ctx = {**ident, "fornecedor": p["nome"]}
        for c in canais:
            destinos = p["emails"] if c == "email" else p["whatsapps"]
            if not destinos:
                continue
            auto = aprovar and (c == "email" or wa_api)  # WhatsApp sem API fica para você tocar em "Abrir no WhatsApp"
            linhas.append({"prospect_id": p["id"], "canal": c, "destino": destinos[0], "tipo": "pedido",
                           "assunto": ASSUNTO.format(**ctx) if c == "email" else None,
                           "corpo": (EMAIL if c == "email" else WHATSAPP).format(**ctx),
                           "status": "aprovado" if auto else "pendente"})
    return len(sb.insert("garimpo_mensagem", linhas, ignorar_duplicados=True,
                         on_conflict="prospect_id,canal,destino,tipo"))


def etapa_lembretes(sb: Supa, ident: dict, dias: int, aprovar: bool) -> int:
    """Um lembrete por e-mail para quem recebeu o pedido há `dias` dias e não respondeu."""
    from .outreach import ASSUNTO_LEMBRETE, LEMBRETE

    if dias <= 0:
        return 0
    corte = _iso(_agora() - timedelta(days=dias))
    enviados = sb.select("garimpo_mensagem", {"tipo": "eq.pedido", "canal": "eq.email", "status": "eq.enviado",
                                              "enviado_em": f"lt.{corte}"}, "*,garimpo_prospect(nome,status)")
    linhas = []
    for m in enviados:
        p = m.get("garimpo_prospect") or {}
        if p.get("status") != "contatado":
            continue
        ctx = {**ident, "fornecedor": p.get("nome", "")}
        linhas.append({"prospect_id": m["prospect_id"], "canal": "email", "destino": m["destino"], "tipo": "lembrete",
                       "assunto": ASSUNTO_LEMBRETE.format(**ctx), "corpo": LEMBRETE.format(**ctx),
                       "status": "aprovado" if aprovar else "pendente"})
    return len(sb.insert("garimpo_mensagem", linhas, ignorar_duplicados=True,
                         on_conflict="prospect_id,canal,destino,tipo"))


def enviados_hoje(sb: Supa) -> int:
    inicio = datetime.now(timezone(timedelta(hours=-3))).replace(hour=0, minute=0, second=0, microsecond=0)
    rows = sb.select("garimpo_mensagem", {"status": "in.(enviado,respondido)", "enviado_em": f"gte.{_iso(inicio)}"},
                     "id,erro")
    return sum(1 for r in rows if not (r.get("erro") or "").startswith("envio manual"))


def etapa_enviar(cfg: Config, sb: Supa, ident: dict, limite: int | None = None, pausa: bool = True,
                 log=typer.echo) -> dict:
    """Envia as aprovadas (e-mail via SMTP; WhatsApp via Cloud API). Respeita o limite diário."""
    from .outreach import enviar_email, enviar_whatsapp_api, html_links

    cfg_email, cfg_wa = cfg.section("email"), cfg.section("whatsapp")
    msgs = sb.select("garimpo_mensagem", {"status": "eq.aprovado"}, "*,garimpo_prospect(nome)", ordem="created_at")
    res = {"enviados": 0, "falhas": 0}

    def marcar(m: dict, erro: str | None = None) -> None:
        sb.update("garimpo_mensagem", {"id": f"eq.{m['id']}"},
                  {"status": "enviado", "enviado_em": _iso(_agora()), "erro": erro})
        sb.update("garimpo_prospect", {"id": f"eq.{m['prospect_id']}", "status": "eq.novo"}, {"status": "contatado"})

    fila = [m for m in msgs if m["canal"] == "email" or cfg_wa.get("modo") == "cloud_api"]
    links = [m for m in msgs if m not in fila]
    if limite is not None:
        fila = fila[: max(0, limite - enviados_hoje(sb))]
    for i, m in enumerate(fila):
        try:
            if m["canal"] == "email":
                enviar_email(cfg_email, cfg.secret("EMAIL_SENHA", True), ident, m["destino"], m["assunto"], m["corpo"])
                if pausa and i < len(fila) - 1:
                    time.sleep(random.uniform(20, 45))  # evita cara de disparo em massa
            else:
                enviar_whatsapp_api(cfg_wa, cfg.secret("WHATSAPP_TOKEN", True), m["destino"], ident)
            marcar(m)
            res["enviados"] += 1
            log(f"enviado: {m['canal']} -> {m['destino']}")
        except Exception as exc:  # noqa: BLE001
            sb.update("garimpo_mensagem", {"id": f"eq.{m['id']}"}, {"status": "falhou", "erro": str(exc)[:500]})
            res["falhas"] += 1
            log(f"falhou: {m['destino']}: {exc}")
    if links and limite is None:  # só no comando manual: no automático o WhatsApp fica para a tela
        arq = html_links([((m.get("garimpo_prospect") or {}).get("nome", ""), m["destino"], m["corpo"]) for m in links],
                         cfg.data_dir / "whatsapp_links.html")
        for m in links:
            marcar(m, "envio manual via link")
        log(f"{len(links)} mensagens de WhatsApp prontas em {arq} (abra no celular e toque em cada uma)")
    return res


def etapa_receber(cfg: Config, sb: Supa, dias: int = 14, log=typer.echo) -> int:
    """Lê a caixa: anexos de catálogo e links de catálogo (site, Google Drive) na mensagem."""
    from .discovery import links_no_texto
    from .intake import iterar_emails

    e = cfg.section("email")
    novos = 0
    for mid, remetente, assunto, anexos, texto in iterar_emails(e, cfg.secret("EMAIL_SENHA", True), dias):
        if sb.um("garimpo_email_lido", {"message_id": f"eq.{mid}"}, "message_id"):
            continue
        p = None
        if remetente and remetente != str(e.get("usuario", "")).lower():
            p = achar_prospect(sb, remetente)
            n = 0
            for nome, conteudo in anexos:
                # de quem não é fornecedor conhecido, só entra o que parece catálogo (evita notas, boletos…)
                if not p and not CATALOGO_RE.search(f"{assunto} {nome}"):
                    continue
                if registrar_catalogo(sb, conteudo, nome, p, "email"):
                    n += 1
                    log(f"catálogo recebido de {remetente}: {nome}")
            if p and not n:
                n += baixar_e_registrar(sb, links_no_texto(texto), p, "email", log=log)
            if p and not n:
                anotar(sb, p, f"e-mail: {assunto}", "contatado", "respondeu")
                sb.update("garimpo_mensagem", {"prospect_id": f"eq.{p['id']}", "status": "in.(pendente,aprovado)",
                                               "tipo": "eq.lembrete"},
                          {"status": "cancelado", "erro": "fornecedor respondeu"})
            novos += n
        sb.insert("garimpo_email_lido", {"message_id": mid}, ignorar_duplicados=True, on_conflict="empresa_id,message_id")
    return novos


def etapa_ler(cfg: Config, sb: Supa, log=typer.echo) -> dict:
    res = {"catalogos_lidos": 0, "itens_lidos": 0, "erros_leitura": 0}
    for c in sb.select("garimpo_catalogo", {"status": "eq.pendente"}, ordem="recebido_em"):
        nome = c.get("nome_original") or Path(c["arquivo_path"]).name
        try:
            n, metodo = ler_catalogo(sb, c, cfg.section("llm"), cfg.secret("ANTHROPIC_API_KEY"))
            res["catalogos_lidos"] += 1
            res["itens_lidos"] += n
            log(f"{nome}: {n} produtos ({metodo})")
        except Exception as exc:  # noqa: BLE001
            sb.update("garimpo_catalogo", {"id": f"eq.{c['id']}"}, {"status": "erro", "erro": str(exc)[:500]})
            res["erros_leitura"] += 1
            log(f"erro em {nome}: {exc}")
    return res


def etapa_cotar(sb: Supa, catalogo: str | None = None, forcar: bool = False, incluir_esgotados: bool = False,
                lote: int = 40, max_chamadas: int = 50, log=typer.echo) -> dict:
    total = {"cotados": 0, "match_fraco": 0, "sem_resultado": 0, "erros_cotacao": 0}

    def somar(r: dict) -> int:
        for k in ("cotados", "match_fraco", "sem_resultado"):
            total[k] += int(r.get(k, 0))
        erros = r.get("erros") or []
        total["erros_cotacao"] += len(erros)
        for e in erros[:3]:
            log(f"  erro: {e}")
        return sum(int(r.get(k, 0)) for k in ("cotados", "match_fraco", "sem_resultado"))

    if forcar:
        # a função sempre pegaria os mesmos primeiros itens; com --forcar mandamos os ids em lotes
        filtros = {} if incluir_esgotados else {"esgotado": "is.false"}
        if catalogo:
            filtros["catalogo_id"] = f"eq.{catalogo}"
        ids = [r["id"] for r in sb.select("garimpo_item", filtros, "id", ordem="created_at")]
        for i in range(0, min(len(ids), lote * max_chamadas), lote):
            feitos = somar(sb.funcao("garimpo-cotar", {"item_ids": ids[i:i + lote], "forcar": True,
                                                        "limite": lote, "incluir_esgotados": True}))
            log(f"lote: {feitos} cotados, {max(0, len(ids) - i - lote)} restantes")
    else:
        corpo: dict = {"limite": lote, "incluir_esgotados": incluir_esgotados}
        if catalogo:
            corpo["catalogo_id"] = catalogo
        for _ in range(max_chamadas):
            r = sb.funcao("garimpo-cotar", corpo)
            feitos = somar(r)
            log(f"lote: {feitos} cotados, faltam {r.get('restantes', 0)}")
            if not r.get("restantes") or feitos == 0:
                break
    return total


# --- comandos ---------------------------------------------------------------------
@app.command()
def status(config: str = CFG_OPT):
    """Mostra a situação do garimpo no Supabase."""
    _, sb = _ctx(config)
    gc = config_garimpo(sb)
    ml = sb.um("ml_conta", {}, "ml_user_id")
    typer.echo(f"empresa {sb.empresa_id} | conta ML: {'conectada' if ml else 'NÃO conectada (conecte no Apura)'}"
               f" | piloto automático: {'ligado' if gc['piloto_automatico'] else 'desligado'}")
    for tabela, campo in (("garimpo_prospect", "status"), ("garimpo_mensagem", "status"),
                          ("garimpo_catalogo", "status")):
        cont: dict[str, int] = {}
        for r in sb.select(tabela, colunas=campo):
            cont[r[campo]] = cont.get(r[campo], 0) + 1
        typer.echo(f"{tabela.removeprefix('garimpo_'):<9} " + ("  ".join(f"{k}={v}" for k, v in cont.items()) or "-"))
    ops = sb.select("garimpo_oportunidade", {"oportunidade": "is.true"}, "item_id")
    typer.echo(f"oportunidades: {len(ops)}")


@app.command()
def descobrir(nicho: str = typer.Option(None, help="Nicho (padrão: as próximas do rodízio)"),
              quantas: int = typer.Option(6, help="Quantas buscas fazer"), config: str = CFG_OPT):
    """Busca fornecedores na web, grava como prospects e baixa catálogos publicados nos sites."""
    cfg, sb = _ctx(config)
    gc = config_garimpo(sb)
    if nicho:
        n = _nichos(cfg, gc).get(nicho)
        if not n:
            raise typer.BadParameter(f"nicho '{nicho}' não existe. Opções: {', '.join(_nichos(cfg, gc))}")
        consultas = [(nicho, q) for q in n["consultas"]][:quantas]
    else:
        consultas = proximas_consultas(cfg, sb, gc, quantas)
    r = etapa_descobrir(cfg, sb, consultas)
    typer.echo(f"{r['fornecedores_novos']} fornecedores novos, {r['catalogos_site']} catálogos baixados dos sites.")


@app.command("catalogos-sites")
def catalogos_sites(limite: int = typer.Option(15), config: str = CFG_OPT):
    """Revisita os sites dos fornecedores sem catálogo procurando PDF/planilha publicada."""
    _, sb = _ctx(config)
    typer.echo(f"{etapa_catalogos_sites(sb, limite)} catálogos baixados.")


@app.command()
def adicionar(nome: str, email: str = typer.Option(None), whatsapp: str = typer.Option(None),
              site: str = typer.Option(None), nicho: str = typer.Option(None), config: str = CFG_OPT):
    """Cadastra um fornecedor manualmente (indicação, feira, Instagram)."""
    from .discovery import dominio

    _, sb = _ctx(config)
    num = re.sub(r"\D", "", whatsapp or "")
    linha = {"nome": nome, "site": site, "dominio": dominio(site) if site else None, "nicho": nicho,
             "fonte": "manual", "pontuacao": 10, "emails": [email.lower()] if email else [],
             "whatsapps": [num if num.startswith("55") else "55" + num] if num else []}
    criado = sb.insert("garimpo_prospect", linha, ignorar_duplicados=True, on_conflict="empresa_id,dominio")
    typer.echo(f"cadastrado: {criado[0]['id']}" if criado else "já existia um fornecedor com esse site.")


@app.command()
def contatar(canal: list[str] = typer.Option(["email", "whatsapp"]),
             min_pontos: float = typer.Option(3.0, help="Só sites com sinais de atacado"),
             limite: int = typer.Option(30), config: str = CFG_OPT):
    """Cria mensagens de pedido de catálogo, pendentes de aprovação."""
    cfg, sb = _ctx(config)
    ident = identidade(cfg, sb)
    if falta := falta_identidade(ident):
        raise typer.BadParameter(f"preencha {', '.join(falta)} na aba Ajustes do garimpo (ou no config.toml)")
    n = etapa_pedidos(cfg, sb, ident, canal, min_pontos, limite, aprovar=False)
    typer.echo(f"{n} mensagens na fila. Aprove no Apura ou com `garimpo nuvem aprovar`.")


@app.command()
def aprovar(todos: bool = typer.Option(False, "--todos", help="Aprova tudo sem perguntar"),
            config: str = CFG_OPT):
    """Revisa a fila de mensagens: [s]im, [n]ão, [p]ular."""
    _, sb = _ctx(config)
    msgs = sb.select("garimpo_mensagem", {"status": "eq.pendente"},
                     "*,garimpo_prospect(nome,site,pontuacao)", ordem="created_at")
    for m in msgs:
        if not todos:
            p = m.get("garimpo_prospect") or {}
            typer.echo(f"\n=== {p.get('nome')} ({p.get('site')}) via {m['canal']} -> {m['destino']}")
            typer.echo((m["assunto"] + "\n" if m["assunto"] else "") + m["corpo"][:600])
            resp = typer.prompt("Enviar? [s/n/p]", default="p").lower()
            if resp not in ("s", "n"):
                continue
            novo = "aprovado" if resp == "s" else "cancelado"
        else:
            novo = "aprovado"
        sb.update("garimpo_mensagem", {"id": f"eq.{m['id']}", "status": "eq.pendente"}, {"status": novo})
    typer.echo("Pronto. Rode `garimpo nuvem enviar`.")


@app.command()
def enviar(config: str = CFG_OPT):
    """Envia as mensagens aprovadas (e-mail via SMTP; WhatsApp via link ou Cloud API)."""
    cfg, sb = _ctx(config)
    r = etapa_enviar(cfg, sb, identidade(cfg, sb))
    typer.echo(f"{r['enviados']} enviadas, {r['falhas']} falhas.")


@app.command()
def importar(arquivo: Path, fornecedor: str = typer.Option(None, help="id, domínio, e-mail, WhatsApp ou nome"),
             config: str = CFG_OPT):
    """Sobe um catálogo recebido por WhatsApp ou outro meio."""
    _, sb = _ctx(config)
    p = None
    if fornecedor:
        p = achar_prospect(sb, fornecedor)
        if not p:
            p = sb.insert("garimpo_prospect", {"nome": fornecedor, "fonte": "manual", "pontuacao": 10})[0]
            typer.echo(f"fornecedor novo cadastrado: {fornecedor}")
    cat = registrar_catalogo(sb, arquivo.read_bytes(), arquivo.name, p, "manual")
    typer.echo(f"catálogo {cat['id']} registrado." if cat else "arquivo já importado antes.")


@app.command()
def receber(dias: int = typer.Option(14), config: str = CFG_OPT):
    """Lê a caixa de e-mail e sobe os catálogos (anexos ou links)."""
    cfg, sb = _ctx(config)
    if not cfg.section("email").get("habilitado", True):
        typer.echo("e-mail desabilitado no config.")
        return
    typer.echo(f"{etapa_receber(cfg, sb, dias)} catálogos novos.")


@app.command()
def ler(config: str = CFG_OPT):
    """Lê os catálogos pendentes (inclusive os enviados pela tela do Apura) e grava os itens."""
    cfg, sb = _ctx(config)
    r = etapa_ler(cfg, sb)
    if not (r["catalogos_lidos"] or r["erros_leitura"]):
        typer.echo("nenhum catálogo pendente.")


@app.command()
def cotar(catalogo: str = typer.Option(None, help="id do catálogo (padrão: todos)"),
          forcar: bool = typer.Option(False, help="Recota mesmo com cotação recente"),
          incluir_esgotados: bool = False, lote: int = typer.Option(40, max=100),
          max_chamadas: int = typer.Option(50), config: str = CFG_OPT):
    """Cota no Mercado Livre pela edge function garimpo-cotar (usa a conta ML do Apura)."""
    _, sb = _ctx(config)
    total = etapa_cotar(sb, catalogo, forcar, incluir_esgotados, lote, max_chamadas)
    typer.echo("total: " + "  ".join(f"{k}={v}" for k, v in total.items()))


@app.command()
def oportunidades(catalogo: str = typer.Option(None), todas: bool = typer.Option(False, help="Mostra também as abaixo da meta"),
                  top: int = typer.Option(20), config: str = CFG_OPT):
    """Lista os itens pela margem (view garimpo_oportunidade)."""
    _, sb = _ctx(config)
    filtros = {"margem": "not.is.null"}
    if not todas:
        filtros["oportunidade"] = "is.true"
    if catalogo:
        filtros["catalogo_id"] = f"eq.{catalogo}"
    rows = sb.select("garimpo_oportunidade", filtros, ordem="margem.desc", limite=top)
    if not rows:
        typer.echo("nenhum item" + ("" if todas else " acima da meta (use --todas para ver o resto)") + ".")
    for r in rows:
        typer.echo(f"{float(r['margem']):>6.1%}  {(r.get('fornecedor_nome') or '')[:18]:<18} {r['nome'][:42]:<42} "
                   f"{r['formato']:<7} custo {float(r['custo']):>7.2f} -> ML {float(r['preco_ml']):>7.2f}")


@dataclass
class Rodada:
    sb: Supa
    resumo: dict = field(default_factory=dict)
    erros: list[str] = field(default_factory=list)
    id: str | None = None

    def iniciar(self) -> None:
        self.id = self.sb.insert("garimpo_rodada", {"inicio": _iso(_agora())})[0]["id"]

    def passo(self, nome: str, fn) -> None:
        typer.echo(f"\n== {nome}")
        try:
            r = fn()
            if isinstance(r, dict):
                self.resumo.update(r)
            elif r is not None:
                self.resumo[nome] = r
        except Exception as exc:  # noqa: BLE001 - uma etapa com erro não para as outras
            self.erros.append(f"{nome}: {str(exc)[:300]}")
            typer.echo(f"  erro: {exc}")
        self.salvar()

    def salvar(self, fim: bool = False) -> None:
        if self.id:
            valores: dict = {"resumo": self.resumo, "erros": self.erros}
            if fim:
                valores["fim"] = _iso(_agora())
            self.sb.update("garimpo_rodada", {"id": f"eq.{self.id}"}, valores)


@app.command()
def autopiloto(forcar: bool = typer.Option(False, help="Roda mesmo com o piloto desligado no Apura"),
               config: str = CFG_OPT):
    """Rodada completa sem intervenção (agende 1x por dia)."""
    cfg, sb = _ctx(config)
    gc = config_garimpo(sb)
    if not gc["piloto_automatico"] and not forcar:
        typer.echo("Piloto automático desligado (Apura → Garimpo → Ajustes). Nada feito.")
        return
    ident = identidade(cfg, sb)
    tem_email = bool(cfg.secret("EMAIL_SENHA") and cfg.section("email").get("usuario")
                     and "sualoja" not in str(cfg.section("email").get("usuario"))
                     and cfg.section("email").get("habilitado", True))
    rod = Rodada(sb)
    rod.iniciar()

    if int(gc["buscas_por_dia"]) > 0:
        rod.passo("descobrir", lambda: etapa_descobrir(cfg, sb, proximas_consultas(cfg, sb, gc, int(gc["buscas_por_dia"]))))
    rod.passo("catalogos_revisitados", lambda: etapa_catalogos_sites(sb))
    if falta := falta_identidade(ident):
        rod.erros.append(f"pedidos: preencha {', '.join(falta)} em Ajustes para o robô pedir catálogos")
    else:
        auto = bool(gc["envio_automatico"]) and tem_email
        rod.passo("pedidos_criados", lambda: etapa_pedidos(cfg, sb, ident, ["email", "whatsapp"],
                                                           float(gc["pontuacao_minima"]), 50, aprovar=auto))
        rod.passo("lembretes_criados", lambda: etapa_lembretes(sb, ident, int(gc["lembrete_dias"]), aprovar=auto))
        if tem_email:
            rod.passo("enviar", lambda: etapa_enviar(cfg, sb, ident, limite=int(gc["limite_envios_dia"])))
    if tem_email:
        rod.passo("catalogos_email", lambda: etapa_receber(cfg, sb))
    else:
        rod.erros.append("e-mail não configurado: o robô não envia pedidos nem lê respostas (EMAIL_USUARIO/EMAIL_SENHA)")
    rod.passo("ler", lambda: etapa_ler(cfg, sb))
    if sb.um("ml_conta", {}, "ml_user_id"):
        rod.passo("cotar", lambda: etapa_cotar(sb))
    else:
        rod.erros.append("conta do Mercado Livre não conectada: sem cotação")
    rod.passo("oportunidades", lambda: len(sb.select("garimpo_oportunidade", {"oportunidade": "is.true"}, "item_id")))
    rod.salvar(fim=True)
    typer.echo("\nresumo: " + "  ".join(f"{k}={v}" for k, v in rod.resumo.items()))
    for e in rod.erros:
        typer.echo(f"aviso: {e}")


@app.command()
def rodar(config: str = CFG_OPT):
    """Rotina simples (sem buscar nem enviar): receber -> ler -> cotar."""
    cfg, sb = _ctx(config)
    if cfg.section("email").get("habilitado", True) and cfg.secret("EMAIL_SENHA"):
        typer.echo(f"{etapa_receber(cfg, sb)} catálogos novos.")
    etapa_ler(cfg, sb)
    etapa_cotar(sb)
    oportunidades(None, False, 10, config)
