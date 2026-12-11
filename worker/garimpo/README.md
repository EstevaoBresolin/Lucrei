# garimpo

Pipeline para achar fornecedores, pedir catálogo, ler a tabela de preços e
comparar cada produto com o Mercado Livre. O resultado é um Excel com a margem
de cada item, quais passam do alvo e quanto de desconto pedir nos demais.

```
descobrir ──► contatar ──► aprovar ──► enviar ──► receber/importar ──► ler ──► cotar ──► relatório
 (busca web)   (fila)      (você)     (e-mail/   (IMAP, WhatsApp,    (PDF,    (API ML)   (Excel)
                                        Whats)    manual)              XLSX)
```

## Instalação

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[llm]"        # [llm] é opcional; [webhook] para WhatsApp Cloud API
garimpo init                   # cria config.toml e .env
```

Preencha `config.toml` (seção `[empresa]` e o nicho) e o `.env`.

### Credenciais

| O quê | Para quê | Onde pegar |
|---|---|---|
| `ML_CLIENT_SECRET` + `client_id` | cotar preços | developers.mercadolivre.com.br, em "Minhas aplicações". Crie um app só do Mercado Livre e use a mesma `redirect_uri` do config. Depois rode `garimpo ml-login` uma vez; o token renova sozinho. |
| `SERPAPI_KEY` ou `BRAVE_KEY` | descobrir fornecedores | serpapi.com ou api.search.brave.com (ambos têm plano gratuito) |
| `EMAIL_SENHA` | enviar e ler e-mails | No Gmail: Conta Google, "Segurança", "Senhas de app" (precisa de verificação em 2 etapas) |
| `WHATSAPP_TOKEN` | só no modo `cloud_api` | Meta for Developers, WhatsApp, "API Setup" |
| `ANTHROPIC_API_KEY` | só para catálogos que o leitor não entende | console.anthropic.com |

## Uso

```bash
# 1. achar fornecedores (nichos em config.toml: brinquedos_selo, pelucias)
garimpo descobrir --nicho brinquedos_selo
garimpo descobrir --nicho pelucias
garimpo fornecedores                    # lista com pontuação e contatos
garimpo adicionar "Nipo Center" --whatsapp "11 94462-3108" --site https://www.atacadonipocenter.com.br

# 2. pedir catálogo
garimpo contatar --min-pontos 3         # cria a fila (e-mail + WhatsApp)
garimpo aprovar                         # revisa uma a uma: s / n / p
garimpo enviar

# 3. receber e analisar
garimpo receber                         # baixa anexos PDF/XLSX/CSV da caixa de e-mail
garimpo importar catalogo.pdf --fornecedor "Nipo Center"   # recebeu pelo WhatsApp
garimpo ler
garimpo cotar
garimpo relatorio

# tudo do passo 3 de uma vez (bom para agendar)
garimpo rodar

# calculadora rápida
garimpo margem 20.83 44.90
```

### Agendar

```cron
# todo dia às 7h: recebe catálogos, lê, cota e gera relatório
0 7 * * * cd /caminho/garimpo && .venv/bin/garimpo rodar >> data/rodar.log 2>&1
```

## Piloto automático (sem você ir atrás)

> No Apura, o piloto automático roda no próprio Supabase (edge function `garimpo-robo` + pg_cron).
> O comando abaixo é a versão local, útil para testar ou rodar numa máquina sua.

`garimpo nuvem autopiloto` faz a rodada inteira sozinho. Em cada rodada:

1. **Busca fornecedores** na web (rodízio das consultas dos nichos: as feitas há mais tempo primeiro).
2. **Baixa catálogos publicados** nos sites (PDF/planilha/Google Drive com cara de catálogo ou tabela).
   Quem publica o catálogo não recebe pedido.
3. **Revisita sites** de fornecedores sem catálogo (a cada 30 dias) atrás de catálogo novo e contatos.
4. **Pede o catálogo** por e-mail a quem não publica. Com "Enviar sozinho" ligado, vai direto,
   até o limite diário; desligado, fica para você aprovar. WhatsApp vai sozinho só com a API oficial;
   sem ela, fica pronto na tela para um toque.
5. **Cobra quem não respondeu** com um lembrete por e-mail depois de N dias (um só).
6. **Lê a caixa**: anexos e links de catálogo (site, Google Drive) nas respostas. De remetentes
   desconhecidos só entra o que parece catálogo.
7. **Lê os catálogos**, **cota no Mercado Livre** e registra o resumo da rodada (aparece no Apura).

Liga/desliga e limites ficam no Apura (Garimpo → Ajustes). Sem `config.toml`, tudo vem das
variáveis de ambiente (`GARIMPO_EMPRESA_ID`, `SUPABASE_SERVICE_ROLE_KEY`, `BRAVE_KEY`/`SERPAPI_KEY`,
`EMAIL_USUARIO`, `EMAIL_SENHA`).

## Modo nuvem (Apura / Supabase)

Os comandos `garimpo nuvem ...` fazem o mesmo fluxo, mas gravam no Supabase do Apura:
prospects, fila de mensagens, catálogos (bucket `garimpo-catalogos`), itens e cotações.
A cotação roda na edge function `garimpo-cotar`, com a conta do Mercado Livre já conectada no Apura,
então não precisa de `ml-login` nem de client secret do ML aqui.

Configuração:

1. No `config.toml`, preencha `[supabase] empresa_id` (id da empresa no Apura).
2. No `.env`, coloque `SUPABASE_SERVICE_ROLE_KEY` (a chave service_role em formato JWT, começando com `eyJ`).
   Essa chave ignora o RLS: deixe só na máquina do worker, nunca no front nem no git.
3. Os dados das mensagens (nome, CNPJ, cidade, contato) vêm de `empresa` e `garimpo_config` no Apura;
   o que estiver vazio lá é completado pelo `[empresa]` do config.toml.

```bash
garimpo nuvem status                          # resumo + se a conta ML está conectada
garimpo nuvem descobrir --nicho pelucias
garimpo nuvem adicionar "Nipo Center" --whatsapp "11 94462-3108"
garimpo nuvem contatar                        # cria a fila (pendente)
garimpo nuvem aprovar                         # ou aprove na tela do Apura
garimpo nuvem enviar
garimpo nuvem importar catalogo.pdf --fornecedor "11 94462-3108"
garimpo nuvem ler                             # lê pendentes, inclusive os enviados pela tela
garimpo nuvem cotar                           # --forcar para recotar tudo
garimpo nuvem oportunidades --todas --top 30
garimpo nuvem rodar                           # receber -> ler -> cotar (para o cron)
```

No modo nuvem, a margem vem da view `garimpo_oportunidade`, que usa as taxas do canal Mercado Livre
cadastradas na empresa (`canal_taxa`) e o imposto da empresa; o `[margem]` do config.toml não é usado.
O webhook do WhatsApp grava no Supabase automaticamente quando `empresa_id` está preenchido.

## WhatsApp

Dois modos (`[whatsapp] modo`):

- **`link` (padrão, sem custo nem cadastro):** o `enviar` gera `data/whatsapp_links.html`.
  Abra no celular e toque em cada fornecedor: o WhatsApp abre com a mensagem pronta e você
  só aperta enviar. Os catálogos que chegarem você baixa e passa no `garimpo importar`.
- **`cloud_api` (automático):** usa a API oficial da Meta. Para iniciar conversa, a Meta
  exige um template aprovado (categoria Marketing, cobrado por mensagem). Template sugerido,
  com nome `pedido_catalogo`:

  > Olá! Aqui é {{1}}, da {{2}} (CNPJ {{3}}). Queremos abrir cadastro como lojista.
  > Pode nos enviar catálogo, pedido mínimo e condições de pagamento?

  Para receber os PDFs automaticamente, suba o webhook
  (`uvicorn garimpo.webhook:app --port 8000`) atrás de um HTTPS público (Cloudflare Tunnel
  ou ngrok) e cadastre `https://.../webhook` no app da Meta.

Evite bibliotecas não oficiais (que automatizam o WhatsApp Web): o número pode ser banido.

## Como a margem é calculada

Com os valores de `[margem]`:

- preço abaixo de R$ 79: `lucro = preço − 11% − R$ 6 − custo`
- preço de R$ 79 para cima: `lucro = preço − 11% − R$ 22 de frete − custo`

O preço de referência do ML é a mediana dos anúncios novos mais parecidos com o item
(nota de "match" de 0 a 100). Anúncios de kit são convertidos para preço por unidade.
Para itens vendidos em pacote no catálogo, o relatório compara vender a unidade com vender
o pacote fechado como kit e mostra o melhor formato.

Colunas que ajudam a negociar:

- **Custo máx. p/ alvo:** quanto você pode pagar para ter 20%.
- **Desconto necessário:** quanto pedir de desconto ao fornecedor.
- **Preço mín. p/ alvo:** a que preço precisaria vender.

## Leitura de catálogos

- **PDF:** leitor heurístico que entende cartões em colunas (nome, REF, R$, "pacote c/N ·
  R$ x cada"), variantes ("Capivara · REF. 171"), selo "ESGOTADO" e tabelas com nome e preço
  na mesma linha. Nos catálogos da BCL ele leu 332 de 337, 134 de 134 e 149 de 149 produtos.
- **XLSX/CSV:** detecta sozinho as colunas de descrição, código, preço e embalagem.
- **Fallback com IA:** se o PDF render menos de 5 produtos e `[llm] habilitado = true`,
  manda o texto das páginas para o Claude extrair.

## Boas práticas

- Use o e-mail da empresa (domínio próprio passa mais no filtro de spam). O envio espera
  20 a 45 s entre e-mails, para não parecer disparo em massa.
- Brinquedo para menores de 14 anos precisa de selo Inmetro. Na resposta do fornecedor,
  confira se os itens são certificados.
- Revise sempre os itens com "match fraco" antes de comprar: a busca pode ter comparado com
  um produto parecido, mas não igual.

## Testes

```bash
pip install -e ".[dev]"
pytest
```

O teste de PDF usa `tests/fixtures/bcl_bonecas.pdf`. Coloque lá qualquer catálogo da BCL
para rodá-lo; sem o arquivo, esse teste é pulado.

## Estrutura

```
garimpo/
  cli.py           comandos
  config.py        config.toml + .env
  db.py            SQLite (fornecedores, contatos, mensagens, catálogos, produtos, cotações)
  discovery.py     busca web + extração de e-mail/WhatsApp dos sites
  outreach.py      mensagens, fila de aprovação, SMTP, WhatsApp (link/Cloud API)
  intake.py        IMAP e importação manual
  webhook.py       recebimento de documentos pela WhatsApp Cloud API
  parsing/         leitores de PDF, planilha e fallback com IA
  matching.py      montagem da busca e nota de semelhança
  mercadolivre.py  OAuth + busca + preço de referência
  pricing.py       margem, custo máximo, preço mínimo, desconto necessário
  analysis.py      junta tudo e escolhe o melhor formato (unidade ou kit)
  report.py        Excel
```
