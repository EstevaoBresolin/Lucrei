from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS fornecedores (
    id INTEGER PRIMARY KEY,
    nome TEXT NOT NULL,
    dominio TEXT UNIQUE,
    site TEXT,
    nicho TEXT,
    fonte TEXT,
    pontuacao REAL DEFAULT 0,
    status TEXT DEFAULT 'novo',          -- novo, contatado, respondeu, catalogo_recebido, analisado, descartado
    exige_cnpj INTEGER,
    pedido_minimo TEXT,
    notas TEXT,
    criado_em TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS contatos (
    id INTEGER PRIMARY KEY,
    fornecedor_id INTEGER NOT NULL REFERENCES fornecedores(id),
    tipo TEXT NOT NULL,                  -- email, whatsapp, telefone
    valor TEXT NOT NULL,
    UNIQUE (fornecedor_id, tipo, valor)
);
CREATE TABLE IF NOT EXISTS contatos_enviados (
    id INTEGER PRIMARY KEY,
    fornecedor_id INTEGER NOT NULL REFERENCES fornecedores(id),
    canal TEXT NOT NULL,                 -- email, whatsapp
    destino TEXT NOT NULL,
    assunto TEXT,
    mensagem TEXT NOT NULL,
    status TEXT DEFAULT 'pendente',      -- pendente, aprovado, enviado, falhou, respondido, cancelado
    erro TEXT,
    criado_em TEXT DEFAULT CURRENT_TIMESTAMP,
    enviado_em TEXT,
    UNIQUE (fornecedor_id, canal, destino)
);
CREATE TABLE IF NOT EXISTS catalogos (
    id INTEGER PRIMARY KEY,
    fornecedor_id INTEGER REFERENCES fornecedores(id),
    arquivo TEXT NOT NULL,
    sha256 TEXT UNIQUE,
    origem TEXT,                         -- email, whatsapp, manual
    status TEXT DEFAULT 'pendente',      -- pendente, lido, erro
    metodo TEXT,                         -- heuristica, tabela, llm
    erro TEXT,
    recebido_em TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS produtos (
    id INTEGER PRIMARY KEY,
    catalogo_id INTEGER NOT NULL REFERENCES catalogos(id),
    nome TEXT NOT NULL,
    ref TEXT,
    marca TEXT,
    categoria TEXT,
    preco REAL NOT NULL,
    pacote INTEGER DEFAULT 1,
    custo_unit REAL NOT NULL,
    esgotado INTEGER DEFAULT 0,
    pagina INTEGER
);
CREATE TABLE IF NOT EXISTS cotacoes (
    id INTEGER PRIMARY KEY,
    produto_id INTEGER NOT NULL REFERENCES produtos(id),
    consultado_em TEXT NOT NULL,
    busca TEXT,
    preco_ref REAL,
    preco_min REAL,
    preco_max REAL,
    n_anuncios INTEGER,
    score REAL,
    titulo TEXT,
    link TEXT,
    unidades_anuncio INTEGER DEFAULT 1,
    observacao TEXT
);
CREATE INDEX IF NOT EXISTS idx_cot_prod ON cotacoes(produto_id, consultado_em);
"""


class DB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def q(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, params).fetchall()

    def one(self, sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
        return self.conn.execute(sql, params).fetchone()

    def run(self, sql: str, params: tuple | dict = ()) -> int:
        cur = self.conn.execute(sql, params)
        self.conn.commit()
        return cur.lastrowid

    # --- fornecedores -------------------------------------------------------
    def upsert_fornecedor(self, nome: str, dominio: str | None, site: str | None,
                          nicho: str | None, fonte: str | None, pontuacao: float = 0) -> int:
        if dominio:
            row = self.one("SELECT id FROM fornecedores WHERE dominio = ?", (dominio,))
            if row:
                return row["id"]
        return self.run(
            "INSERT INTO fornecedores (nome, dominio, site, nicho, fonte, pontuacao) VALUES (?,?,?,?,?,?)",
            (nome, dominio, site, nicho, fonte, pontuacao),
        )

    def add_contato(self, fornecedor_id: int, tipo: str, valor: str) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO contatos (fornecedor_id, tipo, valor) VALUES (?,?,?)",
            (fornecedor_id, tipo, valor),
        )
        self.conn.commit()

    def set_status(self, fornecedor_id: int, status: str) -> None:
        self.run("UPDATE fornecedores SET status = ? WHERE id = ?", (status, fornecedor_id))


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")
