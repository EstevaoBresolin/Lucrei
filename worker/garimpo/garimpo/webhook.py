"""Webhook da WhatsApp Cloud API: guarda catálogos (PDF/planilha) que fornecedores mandarem.

Rode com: uvicorn garimpo.webhook:app --port 8000
e cadastre https://SEU_DOMINIO/webhook no app da Meta (precisa de HTTPS público,
ex.: Cloudflare Tunnel ou ngrok).

Se [supabase] empresa_id estiver preenchido, grava no Supabase do Apura; senão, no SQLite local.
"""
from __future__ import annotations

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse

from .config import load_config

cfg = load_config()
NUVEM = bool(cfg.section("supabase").get("empresa_id"))
app = FastAPI()
GRAPH = f"https://graph.facebook.com/{cfg.section('whatsapp').get('api_versao', 'v21.0')}"

if NUVEM:
    from .nuvem import achar_prospect, anotar, registrar_catalogo
    from .supa import conectar

    sb = conectar(cfg)
else:
    from .db import DB, now
    from .intake import registrar_arquivo

    db = DB(cfg.data_dir / "garimpo.db")


@app.get("/webhook")
def verificar(request: Request):
    p = request.query_params
    if p.get("hub.verify_token") == cfg.secret("WHATSAPP_VERIFY_TOKEN"):
        return PlainTextResponse(p.get("hub.challenge", ""))
    raise HTTPException(403)


def _guardar(numero: str, conteudo: bytes | None, nome: str | None, texto: str) -> None:
    if NUVEM:
        p = achar_prospect(sb, numero)
        if conteudo is not None:
            registrar_catalogo(sb, conteudo, nome or "catalogo.pdf", p, "whatsapp")
        elif p:
            anotar(sb, p, f"whats: {texto}", "contatado", "respondeu")
        return
    row = db.one("SELECT fornecedor_id FROM contatos WHERE tipo='whatsapp' AND valor = ?", (numero,))
    fid = row["fornecedor_id"] if row else None
    if conteudo is not None:
        registrar_arquivo(db, cfg.data_dir, conteudo, nome or "catalogo.pdf", fid, "whatsapp")
    elif fid:
        db.run("UPDATE fornecedores SET status = CASE WHEN status='contatado' THEN 'respondeu' ELSE status END, "
               "notas = coalesce(notas,'') || ? WHERE id = ?", (f"\n[{now()}] whats: {texto}", fid))


@app.post("/webhook")
async def receber(request: Request):
    body = await request.json()
    token = cfg.secret("WHATSAPP_TOKEN", True)
    for entry in body.get("entry", []):
        for change in entry.get("changes", []):
            for msg in change.get("value", {}).get("messages", []):
                numero = msg.get("from", "")
                if msg.get("type") == "document":
                    doc = msg["document"]
                    async with httpx.AsyncClient(timeout=60) as http:
                        meta = (await http.get(f"{GRAPH}/{doc['id']}",
                                               headers={"Authorization": f"Bearer {token}"})).json()
                        arq = await http.get(meta["url"], headers={"Authorization": f"Bearer {token}"})
                    try:
                        _guardar(numero, arq.content, doc.get("filename"), "")
                    except Exception:  # noqa: BLE001 - formato não suportado etc.; a Meta reenviaria em loop
                        pass
                else:
                    _guardar(numero, None, None, msg.get("text", {}).get("body", "")[:300])
    return {"ok": True}
