"""Relatório em Excel: resumo por fornecedor, oportunidades e todos os produtos."""
from __future__ import annotations

import statistics
from collections import defaultdict
from pathlib import Path

from openpyxl import Workbook
from openpyxl.formatting.rule import ColorScaleRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .analysis import Linha
from .db import DB

HEAD_FILL = PatternFill("solid", fgColor="1F2937")
HEAD_FONT = Font(color="FFFFFF", bold=True)
MOEDA = 'R$ #,##0.00'
PCT = '0.0%'

COLUNAS = [
    ("Fornecedor", "fornecedor", 22, None), ("Produto", "produto", 42, None), ("Ref", "ref", 10, None),
    ("Esgotado", "esgotado", 9, None), ("Formato", "formato", 10, None), ("Custo", "custo_venda", 11, MOEDA),
    ("Preço ML", "preco_ml", 11, MOEDA), ("Lucro", "lucro", 10, MOEDA), ("Margem", "margem", 9, PCT),
    ("Custo máx. p/ alvo", "custo_max", 14, MOEDA), ("Desconto necessário", "desconto", 12, PCT),
    ("Preço mín. p/ alvo", "preco_min_alvo", 13, MOEDA), ("Match", "score", 7, "0"),
    ("Anúncios", "n_anuncios", 9, "0"), ("Anúncio de referência", "titulo_ml", 45, None),
    ("Obs.", "observacao", 14, None),
]


def _cabecalho(ws, nomes: list[tuple[str, int]]) -> None:
    for i, (nome, largura) in enumerate(nomes, start=1):
        c = ws.cell(row=1, column=i, value=nome)
        c.fill, c.font = HEAD_FILL, HEAD_FONT
        c.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = largura
    ws.freeze_panes = "A2"


def _aba_produtos(ws, linhas: list[Linha]) -> None:
    _cabecalho(ws, [(n, w) for n, _, w, _ in COLUNAS])
    for r, ln in enumerate(linhas, start=2):
        for c, (_, attr, _, fmt) in enumerate(COLUNAS, start=1):
            v = getattr(ln, attr)
            if attr == "esgotado":
                v = "sim" if v else ""
            cell = ws.cell(row=r, column=c, value=v)
            if fmt:
                cell.number_format = fmt
            if attr == "titulo_ml" and ln.link_ml:
                cell.hyperlink = ln.link_ml
                cell.font = Font(color="2563EB", underline="single")
    if linhas:
        col = get_column_letter(9)
        ws.conditional_formatting.add(
            f"{col}2:{col}{len(linhas) + 1}",
            ColorScaleRule(start_type="num", start_value=-0.3, start_color="F87171",
                           mid_type="num", mid_value=0.1, mid_color="FDE68A",
                           end_type="num", end_value=0.35, end_color="4ADE80"))
        ws.auto_filter.ref = f"A1:{get_column_letter(len(COLUNAS))}{len(linhas) + 1}"


def gerar(db: DB, linhas: list[Linha], alvo: float, score_min: float, destino: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Resumo"
    por_f: dict[str, list[Linha]] = defaultdict(list)
    for ln in linhas:
        por_f[ln.fornecedor].append(ln)
    _cabecalho(ws, [("Fornecedor", 28), ("Produtos", 10), ("Cotados", 10), ("Acima do alvo", 13),
                    ("Margem mediana", 14), ("Desconto mediano p/ alvo", 18), ("Veredito", 30)])
    for r, (forn, ls) in enumerate(sorted(por_f.items()), start=2):
        cot = [l for l in ls if l.margem is not None and (l.score or 0) >= score_min]
        acima = [l for l in cot if l.margem >= alvo and not l.esgotado]
        med = statistics.median([l.margem for l in cot]) if cot else None
        desc = statistics.median([l.desconto for l in cot]) if cot else None
        if not cot:
            veredito = "sem cotações confiáveis"
        elif len(acima) >= max(5, 0.1 * len(cot)):
            veredito = "vale testar"
        elif desc is not None and desc <= 0.15:
            veredito = "negociar desconto"
        else:
            veredito = "não compensa"
        for c, v in enumerate([forn, len(ls), len(cot), len(acima), med, desc, veredito], start=1):
            cell = ws.cell(row=r, column=c, value=v)
            if c in (5, 6) and v is not None:
                cell.number_format = PCT
    ws.cell(row=len(por_f) + 3, column=1,
            value=f"Alvo de margem: {alvo:.0%} | Match mínimo para contar: {score_min:.0f}").font = Font(italic=True)

    ops = sorted([l for l in linhas if l.margem is not None and l.margem >= alvo and not l.esgotado
                  and (l.score or 0) >= score_min], key=lambda l: -l.margem)
    _aba_produtos(wb.create_sheet("Oportunidades"), ops)
    _aba_produtos(wb.create_sheet("Todos"), sorted(linhas, key=lambda l: (l.fornecedor, -(l.margem or -9))))

    wf = wb.create_sheet("Fornecedores")
    _cabecalho(wf, [("Nome", 28), ("Site", 30), ("Nicho", 16), ("Pontos", 8), ("Status", 18),
                    ("E-mails", 34), ("WhatsApp", 22), ("Telefones", 22), ("Notas", 40)])
    for r, f in enumerate(db.q("SELECT * FROM fornecedores ORDER BY pontuacao DESC"), start=2):
        cont = defaultdict(list)
        for c in db.q("SELECT tipo, valor FROM contatos WHERE fornecedor_id=?", (f["id"],)):
            cont[c["tipo"]].append(c["valor"])
        vals = [f["nome"], f["site"], f["nicho"], f["pontuacao"], f["status"], ", ".join(cont["email"]),
                ", ".join(cont["whatsapp"]), ", ".join(cont["telefone"]), (f["notas"] or "").strip()]
        for c, v in enumerate(vals, start=1):
            wf.cell(row=r, column=c, value=v)

    destino.parent.mkdir(parents=True, exist_ok=True)
    wb.save(destino)
    return destino
