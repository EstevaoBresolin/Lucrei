"""Linha de comando do garimpo.

Fluxo típico:
  garimpo init
  garimpo descobrir --nicho brinquedos_selo
  garimpo contatar            # cria a fila de mensagens
  garimpo aprovar             # você revisa
  garimpo enviar
  garimpo rodar               # recebe e-mails, lê catálogos, cota no ML e gera o relatório

Com o Apura (Supabase), use os mesmos passos com o prefixo `nuvem`:
  garimpo nuvem descobrir --nicho pelucias
  garimpo nuvem contatar && garimpo nuvem aprovar && garimpo nuvem enviar
  garimpo nuvem rodar
"""
from __future__ import annotations

import shutil
from datetime import datetime, timedelta
from pathlib import Path

import typer

from .config import Config, load_config
from .db import DB, now

app = typer.Typer(add_completion=False, help="Garimpo de fornecedores para o Mercado Livre")


def _registrar_nuvem() -> None:
    from .nuvem import app as nuvem_app

    app.add_typer(nuvem_app, name="nuvem", help="Mesmo fluxo gravando no Supabase do Apura")


_registrar_nuvem()
CFG_OPT = typer.Option("config.toml", "--config", "-c", help="Arquivo de configuração")


def _ctx(config: str) -> tuple[Config, DB]:
    cfg = load_config(config)
    return cfg, DB(cfg.data_dir / "garimpo.db")


def _regras(cfg: Config):
    from .pricing import Regras

    return Regras.from_config(cfg.margem)


@app.command()
def init():
    """Cria config.toml e .env a partir dos exemplos."""
    raiz = Path(__file__).resolve().parent.parent
    for origem, destino in (("config.example.toml", "config.toml"), (".env.example", ".env")):
        if Path(destino).exists():
            typer.echo(f"{destino} já existe, mantido.")
        elif (raiz / origem).exists():
            shutil.copy(raiz / origem, destino)
            typer.echo(f"criado {destino}")
    typer.echo("Preencha [empresa], as chaves no .env e rode `garimpo ml-login`.")


@app.command("ml-login")
def ml_login(config: str = CFG_OPT):
    """Autoriza o app do Mercado Livre (uma vez; o token renova sozinho)."""
    cfg, _ = _ctx(config)
    ml = _ml(cfg)
    typer.echo("1) Abra no navegador e autorize:\n" + ml.url_autorizacao())
    url = typer.prompt("2) Cole aqui a URL para onde você foi redirecionado (ou só o code=...)")
    code = url.split("code=")[-1].split("&")[0]
    ml.trocar_codigo(code)
    typer.echo("Token salvo.")


def _ml(cfg: Config):
    from .mercadolivre import MercadoLivre

    m = cfg.section("mercadolivre")
    return MercadoLivre(m.get("client_id", ""), cfg.secret("ML_CLIENT_SECRET", True), m.get("redirect_uri", ""),
                        cfg.data_dir / "ml_token.json", int(m.get("resultados_por_busca", 20)),
                        float(m.get("score_minimo_match", 62)))


@app.command()
def descobrir(nicho: str = typer.Option(..., help="Chave em [nichos.*] do config"),
              config: str = CFG_OPT):
    """Busca fornecedores na web e extrai e-mail/WhatsApp dos sites."""
    from .discovery import descobrir as _desc

    cfg, db = _ctx(config)
    n = cfg.nichos.get(nicho)
    if not n:
        raise typer.BadParameter(f"nicho '{nicho}' não existe. Opções: {', '.join(cfg.nichos)}")
    b = cfg.section("busca")
    conhecidos = {r["dominio"] for r in db.q("SELECT dominio FROM fornecedores WHERE dominio IS NOT NULL")}
    achados = _desc(n["consultas"], b.get("provider", "serpapi"), int(b.get("resultados_por_consulta", 10)),
                    b.get("ignorar_dominios", []), conhecidos, cfg.secret("SERPAPI_KEY"), cfg.secret("BRAVE_KEY"),
                    log=typer.echo)
    for a in achados:
        fid = db.upsert_fornecedor(a.nome, a.dominio, a.site, nicho, a.fonte, a.pontuacao)
        for e in a.emails:
            db.add_contato(fid, "email", e)
        for w in a.whatsapps:
            db.add_contato(fid, "whatsapp", w)
        for t in a.telefones:
            db.add_contato(fid, "telefone", t)
    typer.echo(f"{len(achados)} fornecedores novos salvos.")


@app.command()
def fornecedores(status: str = typer.Option(None), config: str = CFG_OPT):
    """Lista fornecedores e contatos."""
    _, db = _ctx(config)
    sql = "SELECT * FROM fornecedores" + (" WHERE status = ?" if status else "") + " ORDER BY pontuacao DESC"
    for f in db.q(sql, (status,) if status else ()):
        cont = db.q("SELECT tipo, valor FROM contatos WHERE fornecedor_id=?", (f["id"],))
        c = "; ".join(f"{x['tipo']}:{x['valor']}" for x in cont[:4])
        typer.echo(f"[{f['id']:>3}] {f['pontuacao']:>4.1f}  {f['status']:<18} {f['nome'][:35]:<35} {c}")


@app.command("adicionar")
def adicionar(nome: str, email: str = typer.Option(None), whatsapp: str = typer.Option(None),
              site: str = typer.Option(None), nicho: str = typer.Option(None), config: str = CFG_OPT):
    """Cadastra um fornecedor manualmente (ex.: indicação, feira, Instagram)."""
    from .discovery import dominio

    _, db = _ctx(config)
    fid = db.upsert_fornecedor(nome, dominio(site) if site else None, site, nicho, "manual", 10)
    if email:
        db.add_contato(fid, "email", email.lower())
    if whatsapp:
        num = "".join(ch for ch in whatsapp if ch.isdigit())
        db.add_contato(fid, "whatsapp", num if num.startswith("55") else "55" + num)
    typer.echo(f"fornecedor {fid} cadastrado.")


@app.command()
def contatar(canal: list[str] = typer.Option(["email", "whatsapp"]),
             min_pontos: float = typer.Option(3.0, help="Só sites com sinais de atacado"),
             limite: int = typer.Option(30), config: str = CFG_OPT):
    """Cria mensagens de pedido de catálogo (ficam pendentes até você aprovar)."""
    from .outreach import enfileirar

    cfg, db = _ctx(config)
    n = enfileirar(db, cfg.empresa, canal, min_pontos, limite)
    typer.echo(f"{n} mensagens na fila. Revise com `garimpo aprovar`.")


@app.command()
def aprovar(todos: bool = typer.Option(False, "--todos", help="Aprova tudo sem perguntar"),
            config: str = CFG_OPT):
    """Revisa a fila de mensagens: [s]im, [n]ão, [p]ular."""
    _, db = _ctx(config)
    rows = db.q("SELECT ce.*, f.nome, f.site FROM contatos_enviados ce JOIN fornecedores f "
                "ON f.id = ce.fornecedor_id WHERE ce.status='pendente' ORDER BY f.pontuacao DESC")
    for r in rows:
        if todos:
            db.run("UPDATE contatos_enviados SET status='aprovado' WHERE id=?", (r["id"],))
            continue
        typer.echo(f"\n=== {r['nome']} ({r['site']}) via {r['canal']} -> {r['destino']}")
        typer.echo((r["assunto"] + "\n" if r["assunto"] else "") + r["mensagem"][:600])
        resp = typer.prompt("Enviar? [s/n/p]", default="p").lower()
        if resp == "s":
            db.run("UPDATE contatos_enviados SET status='aprovado' WHERE id=?", (r["id"],))
        elif resp == "n":
            db.run("UPDATE contatos_enviados SET status='cancelado' WHERE id=?", (r["id"],))
    typer.echo("Pronto. Rode `garimpo enviar`.")


@app.command()
def enviar(config: str = CFG_OPT):
    """Envia as mensagens aprovadas (e-mail via SMTP, WhatsApp via link ou Cloud API)."""
    from .outreach import enviar_aprovados

    cfg, db = _ctx(config)
    enviar_aprovados(db, cfg, log=typer.echo)


@app.command()
def receber(dias: int = typer.Option(14), config: str = CFG_OPT):
    """Lê a caixa de e-mail e salva catálogos anexados."""
    from .intake import ler_caixa

    cfg, db = _ctx(config)
    e = cfg.section("email")
    if not e.get("habilitado", True):
        typer.echo("e-mail desabilitado no config.")
        return
    n = ler_caixa(db, e, cfg.secret("EMAIL_SENHA", True), cfg.data_dir, dias, log=typer.echo)
    typer.echo(f"{n} catálogos novos.")


@app.command()
def importar(arquivo: Path, fornecedor: str = typer.Option(None, help="Nome, id ou domínio"),
             config: str = CFG_OPT):
    """Importa um catálogo recebido por WhatsApp ou outro meio."""
    from .intake import importar_manual

    cfg, db = _ctx(config)
    cid = importar_manual(db, cfg.data_dir, arquivo, fornecedor)
    typer.echo(f"catálogo {cid} registrado." if cid else "arquivo já importado antes.")


@app.command()
def ler(config: str = CFG_OPT):
    """Lê os catálogos pendentes e grava os produtos."""
    from .matching import detectar_marca
    from .parsing import read_catalog

    cfg, db = _ctx(config)
    for c in db.q("SELECT * FROM catalogos WHERE status='pendente'"):
        try:
            itens, metodo = read_catalog(c["arquivo"], cfg.section("llm"), cfg.secret("ANTHROPIC_API_KEY"))
        except Exception as exc:  # noqa: BLE001
            db.run("UPDATE catalogos SET status='erro', erro=? WHERE id=?", (str(exc)[:500], c["id"]))
            typer.echo(f"erro em {c['arquivo']}: {exc}")
            continue
        with db.tx() as conn:
            for it in itens:
                conn.execute(
                    "INSERT INTO produtos (catalogo_id, nome, ref, marca, categoria, preco, pacote, custo_unit, esgotado, pagina) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (c["id"], it.nome, it.ref, detectar_marca(it.nome), it.categoria, it.preco, it.pacote,
                     it.custo_unit, int(it.esgotado), it.pagina))
            conn.execute("UPDATE catalogos SET status=?, metodo=? WHERE id=?",
                         ("lido" if itens else "erro", metodo, c["id"]))
        typer.echo(f"{Path(c['arquivo']).name}: {len(itens)} produtos ({metodo})")


@app.command()
def cotar(catalogo: int = typer.Option(None), incluir_esgotados: bool = False,
          max_produtos: int = typer.Option(500), config: str = CFG_OPT):
    """Consulta preços no Mercado Livre para produtos sem cotação recente."""
    cfg, db = _ctx(config)
    ml = _ml(cfg)
    validade = int(cfg.margem.get("dias_validade_cotacao", 7))
    limite = (datetime.now() - timedelta(days=validade)).isoformat()
    sql = ("SELECT p.* FROM produtos p WHERE NOT EXISTS (SELECT 1 FROM cotacoes q WHERE q.produto_id = p.id "
           "AND q.consultado_em >= ?)")
    params: list = [limite]
    if not incluir_esgotados:
        sql += " AND p.esgotado = 0"
    if catalogo:
        sql += " AND p.catalogo_id = ?"
        params.append(catalogo)
    rows = db.q(sql + " LIMIT ?", (*params, max_produtos))
    with typer.progressbar(rows, label="cotando no ML") as barra:
        for p in barra:
            try:
                q = ml.cotar(p["nome"], p["marca"], p["ref"])
            except Exception as exc:  # noqa: BLE001
                typer.echo(f"\nerro em {p['nome']}: {exc}")
                continue
            db.run("INSERT INTO cotacoes (produto_id, consultado_em, busca, preco_ref, preco_min, preco_max, n_anuncios, "
                   "score, titulo, link, unidades_anuncio, observacao) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   (p["id"], now(), q.busca, q.preco_ref, q.preco_min, q.preco_max, q.n_anuncios, q.score,
                    q.titulo, q.link, q.unidades_anuncio, q.observacao))


@app.command()
def relatorio(saida: Path = typer.Option(None), config: str = CFG_OPT):
    """Gera o Excel com resumo por fornecedor e oportunidades."""
    from .analysis import analisar
    from .report import gerar

    cfg, db = _ctx(config)
    r = _regras(cfg)
    linhas = analisar(db, r)
    saida = saida or cfg.data_dir / f"relatorio_{datetime.now():%Y%m%d_%H%M}.xlsx"
    score_min = float(cfg.section("mercadolivre").get("score_minimo_match", 62))
    gerar(db, linhas, r.margem_alvo, score_min, saida)
    ops = [l for l in linhas if l.margem is not None and l.margem >= r.margem_alvo and not l.esgotado
           and (l.score or 0) >= score_min]
    typer.echo(f"relatório: {saida}  ({len(ops)} produtos acima de {r.margem_alvo:.0%})")
    for l in sorted(ops, key=lambda x: -x.margem)[:10]:
        typer.echo(f"  {l.margem:>6.1%}  {l.fornecedor[:20]:<20} {l.produto[:45]}  custo {l.custo_venda:.2f} -> ML {l.preco_ml:.2f}")


@app.command()
def rodar(config: str = CFG_OPT):
    """Rotina para agendar (cron): receber -> ler -> cotar -> relatório."""
    cfg, _ = _ctx(config)
    if cfg.section("email").get("habilitado", True) and cfg.secret("EMAIL_SENHA"):
        receber(14, config)
    ler(config)
    cotar(None, False, 500, config)
    relatorio(None, config)


@app.command()
def margem(custo: float, preco: float, config: str = CFG_OPT):
    """Calculadora rápida: margem de um item no ML."""
    from .pricing import custo_maximo, margem as calc, preco_minimo

    cfg, _ = _ctx(config)
    r = _regras(cfg)
    res = calc(preco, custo, r)
    typer.echo(f"comissão {res.comissao:.2f} | fixo/frete {res.fixo:.2f} | lucro {res.lucro:.2f} | margem {res.margem:.1%}")
    typer.echo(f"custo máx. p/ {r.margem_alvo:.0%}: {custo_maximo(preco, r):.2f} | preço mín.: {preco_minimo(custo, r):.2f}")


if __name__ == "__main__":
    app()
