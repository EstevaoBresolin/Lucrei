"""Fluxo completo com o ML simulado: importar -> ler -> cotar -> relatório."""
from pathlib import Path

import pytest
from typer.testing import CliRunner

FIXTURES = Path(__file__).parent / "fixtures"
PDF = FIXTURES / "bcl_bonecas.pdf"


@pytest.mark.skipif(not PDF.exists(), reason="sem PDF de exemplo")
def test_fluxo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GARIMPO_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("ML_CLIENT_SECRET", "x")
    import importlib

    import garimpo.config as config
    importlib.reload(config)
    import garimpo.cli as cli
    importlib.reload(cli)
    from garimpo import mercadolivre

    def fake_buscar(self, q):
        # finge que o ML vende tudo 40% acima do custo-base de R$ 30
        return [{"title": q + " original", "price": 49.9, "permalink": "https://ml/x", "condition": "new"},
                {"title": q, "price": 52.0, "permalink": "https://ml/y", "condition": "new"}]

    monkeypatch.setattr(mercadolivre.MercadoLivre, "buscar", fake_buscar)
    run = CliRunner()
    assert run.invoke(cli.app, ["init"]).exit_code == 0
    r = run.invoke(cli.app, ["importar", str(PDF), "--fornecedor", "BCL"])
    assert r.exit_code == 0, r.output
    r = run.invoke(cli.app, ["ler"])
    assert "produtos" in r.output, r.output
    r = run.invoke(cli.app, ["cotar", "--max-produtos", "20"])
    assert r.exit_code == 0, r.output
    r = run.invoke(cli.app, ["relatorio", "--saida", "rel.xlsx"])
    assert r.exit_code == 0, r.output
    assert (tmp_path / "rel.xlsx").exists()
    from openpyxl import load_workbook

    wb = load_workbook(tmp_path / "rel.xlsx")
    assert wb.sheetnames == ["Resumo", "Oportunidades", "Todos", "Fornecedores"]
    assert wb["Todos"].max_row > 100
