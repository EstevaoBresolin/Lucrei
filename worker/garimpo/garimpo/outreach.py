"""Pedido de catálogo por e-mail e WhatsApp, sempre com fila de aprovação."""
from __future__ import annotations

import html
import random
import smtplib
import time
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path
from urllib.parse import quote

import httpx

from .db import DB, now

ASSUNTO = "Cadastro de lojista e pedido de catálogo - {nome_fantasia}"

EMAIL = """Olá, equipe {fornecedor}!

Meu nome é {contato_nome}, da {razao_social} (CNPJ {cnpj}), de {cidade}.
Vendemos brinquedos e pelúcias pela internet ({canais_venda}) e estamos ampliando nosso mix de fornecedores.

Gostaria de abrir cadastro como lojista e receber:
1. Catálogo ou tabela de preços atualizada (PDF ou planilha);
2. Pedido mínimo e condições de pagamento;
3. Prazo e custo de frete para {cidade};
4. Se há restrição para revenda em marketplaces;
5. Confirmação de que os itens têm certificação Inmetro e saem com nota fiscal.

Pode responder por aqui ou pelo WhatsApp {whatsapp}.

Obrigado!
{contato_nome}
{razao_social} | {email}
"""

ASSUNTO_LEMBRETE = "Re: Cadastro de lojista e pedido de catálogo - {nome_fantasia}"

LEMBRETE = """Olá, equipe {fornecedor}!

Escrevi há alguns dias pedindo o catálogo e as condições para lojistas e queria saber se conseguem me enviar.
Somos a {razao_social} (CNPJ {cnpj}), de {cidade}, e vendemos pela internet ({canais_venda}).

Se preferirem, a tabela pode vir por aqui mesmo, em PDF ou planilha, ou pelo WhatsApp {whatsapp}.

Obrigado!
{contato_nome}
{razao_social} | {email}
"""

WHATSAPP = (
    "Olá! Aqui é {contato_nome}, da {nome_fantasia} (CNPJ {cnpj}), de {cidade}. "
    "Vendemos brinquedos e pelúcias online e queremos abrir cadastro como lojista. "
    "Vocês podem me enviar o catálogo/tabela de preços, o pedido mínimo e as condições de pagamento e frete? Obrigado!"
)


def _ctx(empresa: dict, fornecedor: str) -> dict:
    return {**{k: str(v) for k, v in empresa.items()}, "fornecedor": fornecedor}


def enfileirar(db: DB, empresa: dict, canais: list[str], min_pontos: float = 0, limite: int = 50) -> int:
    """Cria mensagens pendentes para fornecedores 'novo' com contato disponível."""
    rows = db.q(
        "SELECT * FROM fornecedores WHERE status = 'novo' AND pontuacao >= ? ORDER BY pontuacao DESC LIMIT ?",
        (min_pontos, limite),
    )
    criados = 0
    for f in rows:
        ctx = _ctx(empresa, f["nome"])
        for canal in canais:
            tipo = "email" if canal == "email" else "whatsapp"
            contato = db.one("SELECT valor FROM contatos WHERE fornecedor_id = ? AND tipo = ? LIMIT 1", (f["id"], tipo))
            if not contato:
                continue
            assunto = ASSUNTO.format(**ctx) if canal == "email" else None
            corpo = (EMAIL if canal == "email" else WHATSAPP).format(**ctx)
            cur = db.conn.execute(
                "INSERT OR IGNORE INTO contatos_enviados (fornecedor_id, canal, destino, assunto, mensagem) VALUES (?,?,?,?,?)",
                (f["id"], canal, contato["valor"], assunto, corpo),
            )
            criados += cur.rowcount
    db.conn.commit()
    return criados


# --- envio ------------------------------------------------------------------
def enviar_email(cfg_email: dict, senha: str, empresa: dict, destino: str, assunto: str, corpo: str) -> None:
    msg = EmailMessage()
    msg["From"] = formataddr((f"{empresa.get('contato_nome')} - {empresa.get('nome_fantasia')}", cfg_email["usuario"]))
    msg["To"] = destino
    msg["Subject"] = assunto
    msg["Message-ID"] = make_msgid()
    msg.set_content(corpo)
    with smtplib.SMTP(cfg_email["smtp_host"], int(cfg_email.get("smtp_port", 587)), timeout=30) as s:
        s.starttls()
        s.login(cfg_email["usuario"], senha)
        s.send_message(msg)


def enviar_whatsapp_api(cfg_wa: dict, token: str, numero: str, empresa: dict) -> None:
    """Mensagem iniciada pela empresa: a Meta exige template aprovado.

    Template sugerido (categoria Marketing), com 3 variáveis:
    "Olá! Aqui é {{1}}, da {{2}} (CNPJ {{3}}). Queremos abrir cadastro como lojista.
     Pode nos enviar catálogo, pedido mínimo e condições?"
    """
    url = f"https://graph.facebook.com/{cfg_wa.get('api_versao', 'v21.0')}/{cfg_wa['phone_number_id']}/messages"
    params = [empresa.get("contato_nome", ""), empresa.get("nome_fantasia", ""), empresa.get("cnpj", "")]
    payload = {
        "messaging_product": "whatsapp",
        "to": numero,
        "type": "template",
        "template": {
            "name": cfg_wa["template_nome"],
            "language": {"code": cfg_wa.get("template_idioma", "pt_BR")},
            "components": [{"type": "body", "parameters": [{"type": "text", "text": p} for p in params]}],
        },
    }
    r = httpx.post(url, json=payload, headers={"Authorization": f"Bearer {token}"}, timeout=20)
    r.raise_for_status()


def link_whatsapp(numero: str, texto: str) -> str:
    return f"https://wa.me/{numero}?text={quote(texto)}"


def html_links(itens: list[tuple[str, str, str]], destino: Path) -> Path:
    """HTML com um botão por fornecedor (nome, número, texto): toque e o WhatsApp abre com a mensagem pronta."""
    linhas = [
        f'<li><a href="{html.escape(link_whatsapp(numero, texto))}" target="_blank">{html.escape(nome)}</a>'
        f' <small>+{html.escape(numero)}</small></li>'
        for nome, numero, texto in itens
    ]
    destino.write_text(
        "<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
        "<title>Pedidos de catálogo</title><style>body{font-family:system-ui;padding:16px}"
        "li{margin:12px 0}a{display:inline-block;padding:10px 14px;background:#25D366;color:#fff;"
        "border-radius:8px;text-decoration:none}</style><h2>Toque para abrir no WhatsApp</h2><ol>"
        + "".join(linhas) + "</ol>", encoding="utf-8")
    return destino


def pagina_links(db: DB, ids: list[int], destino: Path) -> Path:
    rows = db.q(
        f"SELECT ce.*, f.nome FROM contatos_enviados ce JOIN fornecedores f ON f.id = ce.fornecedor_id "
        f"WHERE ce.id IN ({','.join('?' * len(ids))})", tuple(ids))
    return html_links([(r["nome"], r["destino"], r["mensagem"]) for r in rows], destino)


def enviar_aprovados(db: DB, cfg, log=print) -> None:
    empresa = cfg.empresa
    cfg_email, cfg_wa = cfg.section("email"), cfg.section("whatsapp")
    aprovados = db.q("SELECT * FROM contatos_enviados WHERE status = 'aprovado' ORDER BY id")
    links = []
    for i, row in enumerate(aprovados):
        try:
            if row["canal"] == "email":
                enviar_email(cfg_email, cfg.secret("EMAIL_SENHA", True), empresa,
                             row["destino"], row["assunto"], row["mensagem"])
                if i < len(aprovados) - 1:
                    time.sleep(random.uniform(20, 45))  # evita cara de disparo em massa
            elif cfg_wa.get("modo") == "cloud_api":
                enviar_whatsapp_api(cfg_wa, cfg.secret("WHATSAPP_TOKEN", True), row["destino"], empresa)
            else:
                links.append(row["id"])
                continue
            db.run("UPDATE contatos_enviados SET status='enviado', enviado_em=? WHERE id=?", (now(), row["id"]))
            db.set_status(row["fornecedor_id"], "contatado")
            log(f"enviado: {row['canal']} -> {row['destino']}")
        except Exception as exc:  # noqa: BLE001
            db.run("UPDATE contatos_enviados SET status='falhou', erro=? WHERE id=?", (str(exc)[:500], row["id"]))
            log(f"falhou: {row['destino']}: {exc}")
    if links:
        arq = pagina_links(db, links, cfg.data_dir / "whatsapp_links.html")
        for lid in links:
            row = db.one("SELECT fornecedor_id FROM contatos_enviados WHERE id=?", (lid,))
            db.run("UPDATE contatos_enviados SET status='enviado', enviado_em=?, erro='envio manual via link' WHERE id=?",
                   (now(), lid))
            db.set_status(row["fornecedor_id"], "contatado")
        log(f"{len(links)} mensagens de WhatsApp prontas em {arq} (abra no celular e toque em cada uma)")
