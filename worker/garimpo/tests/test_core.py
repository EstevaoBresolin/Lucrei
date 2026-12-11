from pathlib import Path

import pytest

from garimpo.matching import montar_busca, unidades_no_titulo
from garimpo.mercadolivre import avaliar_resultados
from garimpo.parsing.tabular import parse_table
from garimpo.pricing import Regras, custo_maximo, desconto_necessario, margem, preco_minimo

R = Regras()
FIXTURES = Path(__file__).parent / "fixtures"


def test_margem_abaixo_de_79_tem_tarifa_fixa():
    res = margem(40.0, 20.0, R)
    assert res.fixo == 6.0
    assert res.lucro == pytest.approx(40 - 4.4 - 6 - 20)


def test_margem_acima_de_79_tem_frete():
    res = margem(100.0, 50.0, R)
    assert res.fixo == 22.0
    assert res.lucro == pytest.approx(100 - 11 - 22 - 50)


def test_preco_minimo_atinge_alvo():
    for custo in (5, 20, 45, 60, 90):
        p = preco_minimo(custo, R)
        assert margem(p, custo, R).margem >= 0.2 - 1e-9


def test_custo_maximo_e_desconto():
    assert margem(50, custo_maximo(50, R), R).margem == pytest.approx(0.2)
    assert desconto_necessario(10, 50, R) == 0
    assert 0 < desconto_necessario(40, 50, R) < 1


def test_unidades_no_titulo():
    assert unidades_no_titulo("Kit 12 Bolinha De Sabão Lembrancinha") == 12
    assert unidades_no_titulo("2 Baralho Copag 139 Jogo Cartas") == 2
    assert unidades_no_titulo("Bloco de montar 128 peças") == 1
    assert unidades_no_titulo("Massinha 6 potes") == 1
    assert unidades_no_titulo("Caixa C/12 Miniatura Fusca 1/32") == 12


def test_montar_busca_tira_ruido():
    q = montar_busca("Caminhão caçamba Kendy rede", "Kendy")
    assert "rede" not in q.lower() and "Kendy" in q


def test_avaliar_converte_kit_para_unidade():
    res = [
        {"title": "Diver New Born Bebê Faz Xixi Divertoys Ref 8046", "price": 78.0, "permalink": "a"},
        {"title": "Boneca New Born Faz Xixi Divertoys", "price": 80.0, "permalink": "b"},
        {"title": "Kit 2 Boneca New Born Faz Xixi Divertoys", "price": 150.0, "permalink": "c"},
        {"title": "Carrinho controle remoto", "price": 300.0, "permalink": "d"},
    ]
    c = avaliar_resultados("q", "Boneca Diver 8046 N. Born faz xixi vinil", "Divertoys", "8046", res, 55)
    assert c.preco_ref == pytest.approx(78.0)
    assert c.preco_max <= 80.0
    assert c.link == "a"


def test_tabela_csv(tmp_path):
    f = tmp_path / "tabela.csv"
    f.write_text("Código;Descrição;Embalagem;Preço Unit.\n10;Boneca X;6;R$ 12,50\n11;Carrinho Y;1;8,90\n", encoding="utf-8")
    itens = parse_table(f)
    assert [(i.ref, i.nome, i.pacote, i.preco) for i in itens] == [("10", "Boneca X", 6, 12.5), ("11", "Carrinho Y", 1, 8.9)]


@pytest.mark.skipif(not (FIXTURES / "bcl_bonecas.pdf").exists(), reason="sem PDF de exemplo")
def test_pdf_bcl_bonecas():
    from garimpo.parsing.heuristic import parse_pdf

    itens = parse_pdf(FIXTURES / "bcl_bonecas.pdf")
    assert 125 <= len(itens) <= 145
    nomes = {i.nome for i in itens}
    assert "Bichinhos M. Little Friends Puff - Capivara" in nomes
    maite = next(i for i in itens if i.ref == "718")
    assert maite.esgotado and maite.preco == 76.95
    display = next(i for i in itens if i.ref == "8236")
    assert display.pacote == 8 and display.custo_unit == pytest.approx(18.49, abs=0.01)
