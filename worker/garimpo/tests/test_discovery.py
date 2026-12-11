from garimpo.discovery import Achado, extrair_contatos

HTML = """
<a href="mailto:vendas@brinqatacado.com.br">e-mail</a>
<a href="https://wa.me/5511987654321">Whats</a>
<p>Atendimento ao lojista: (11) 3315-2500 | (11) 94462-3108</p>
<img src="logo@2x.png">
"""


def test_extrai_contatos():
    a = Achado("X", "brinqatacado.com.br", "https://brinqatacado.com.br", "teste")
    texto = "Atendimento ao lojista: (11) 3315-2500 | (11) 94462-3108 vendas@brinqatacado.com.br logo@2x.png"
    extrair_contatos(HTML, texto, a)
    assert a.emails == {"vendas@brinqatacado.com.br"}
    assert {"5511987654321", "5511944623108"} <= a.whatsapps
    assert "(11) 3315-2500" in a.telefones
