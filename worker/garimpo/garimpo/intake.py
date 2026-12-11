"""Recebimento de catálogos: caixa de e-mail (IMAP), arquivo manual e webhook do WhatsApp."""
from __future__ import annotations

import email
import hashlib
import imaplib
import re
import shutil
from datetime import datetime, timedelta
from email.header import decode_header, make_header
from email.utils import parseaddr
from pathlib import Path

from .db import DB, now

EXTENSOES = (".pdf", ".xlsx", ".xlsm", ".csv")


def _slug(s: str) -> str:
    return re.sub(r"[^\w\-]+", "_", s.lower()).strip("_")[:60] or "sem_nome"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def registrar_arquivo(db: DB, data_dir: Path, conteudo: bytes, nome_arquivo: str,
                      fornecedor_id: int | None, origem: str) -> int | None:
    """Salva o arquivo e cria o registro do catálogo (ignora duplicados)."""
    sha = _sha(conteudo)
    if db.one("SELECT id FROM catalogos WHERE sha256 = ?", (sha,)):
        return None
    pasta = data_dir / "catalogos" / (str(fornecedor_id) if fornecedor_id else "sem_fornecedor")
    pasta.mkdir(parents=True, exist_ok=True)
    destino = pasta / f"{datetime.now():%Y%m%d}_{_slug(Path(nome_arquivo).stem)}{Path(nome_arquivo).suffix.lower()}"
    destino.write_bytes(conteudo)
    cid = db.run("INSERT INTO catalogos (fornecedor_id, arquivo, sha256, origem) VALUES (?,?,?,?)",
                 (fornecedor_id, str(destino), sha, origem))
    if fornecedor_id:
        db.set_status(fornecedor_id, "catalogo_recebido")
        db.run("UPDATE contatos_enviados SET status='respondido' WHERE fornecedor_id=? AND status='enviado'",
               (fornecedor_id,))
    return cid


def importar_manual(db: DB, data_dir: Path, caminho: Path, fornecedor: str | None) -> int | None:
    fid = None
    if fornecedor:
        row = db.one("SELECT id FROM fornecedores WHERE id = ? OR lower(nome) = lower(?) OR dominio = ?",
                     (fornecedor if fornecedor.isdigit() else -1, fornecedor, fornecedor))
        fid = row["id"] if row else db.upsert_fornecedor(fornecedor, None, None, None, "manual")
    return registrar_arquivo(db, data_dir, caminho.read_bytes(), caminho.name, fid, "manual")


def _achar_fornecedor(db: DB, remetente: str) -> int | None:
    remetente = remetente.lower()
    row = db.one("SELECT fornecedor_id FROM contatos WHERE tipo='email' AND lower(valor)=?", (remetente,))
    if row:
        return row["fornecedor_id"]
    dom = remetente.split("@")[-1]
    row = db.one("SELECT id FROM fornecedores WHERE dominio = ?", (dom,))
    return row["id"] if row else None


def iterar_emails(cfg_email: dict, senha: str, dias: int = 14):
    """Percorre a caixa (só leitura) e devolve (message_id, remetente, assunto, [(nome, bytes)], texto)."""
    desde = (datetime.now() - timedelta(days=dias)).strftime("%d-%b-%Y")
    with imaplib.IMAP4_SSL(cfg_email["imap_host"]) as imap:
        imap.login(cfg_email["usuario"], senha)
        imap.select(cfg_email.get("pasta_imap", "INBOX"), readonly=True)
        _, ids = imap.search(None, f'(SINCE "{desde}")')
        for num in ids[0].split():
            _, data = imap.fetch(num, "(RFC822)")
            msg = email.message_from_bytes(data[0][1])
            mid = msg.get("Message-ID") or f"{msg.get('From')}-{msg.get('Date')}"
            remetente = parseaddr(msg.get("From", ""))[1].lower()
            assunto = str(make_header(decode_header(msg.get("Subject", ""))))
            anexos, texto = [], ""
            for part in msg.walk():
                nome = part.get_filename()
                if not nome:
                    if part.get_content_type() in ("text/plain", "text/html") and len(texto) < 200_000:
                        try:
                            texto += (part.get_payload(decode=True) or b"").decode(part.get_content_charset() or "utf-8", "replace")
                        except LookupError:
                            pass
                    continue
                nome = str(make_header(decode_header(nome)))
                if nome.lower().endswith(EXTENSOES):
                    anexos.append((nome, part.get_payload(decode=True) or b""))
            yield mid, remetente, assunto, anexos, texto


def ler_caixa(db: DB, cfg_email: dict, senha: str, data_dir: Path, dias: int = 14, log=print) -> int:
    db.conn.execute("CREATE TABLE IF NOT EXISTS emails_lidos (message_id TEXT PRIMARY KEY, lido_em TEXT)")
    novos = 0
    for mid, remetente, assunto, anexos, _texto in iterar_emails(cfg_email, senha, dias):
        if db.one("SELECT 1 FROM emails_lidos WHERE message_id = ?", (mid,)):
            continue
        fid = _achar_fornecedor(db, remetente)
        n = 0
        for nome, conteudo in anexos:
            if registrar_arquivo(db, data_dir, conteudo, nome, fid, "email"):
                n += 1
                log(f"catálogo recebido de {remetente}: {nome}")
        if fid and not n:
            # respondeu sem anexo: guarda o assunto para você ler
            db.run("UPDATE fornecedores SET status = CASE WHEN status='contatado' THEN 'respondeu' ELSE status END, "
                   "notas = coalesce(notas,'') || ? WHERE id = ?", (f"\n[{now()}] e-mail: {assunto}", fid))
        novos += n
        db.run("INSERT OR IGNORE INTO emails_lidos VALUES (?, ?)", (mid, now()))
    return novos


def copiar_para(destino: Path, origem: Path) -> Path:
    destino.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(origem, destino)
    return destino
