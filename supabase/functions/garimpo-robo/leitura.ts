// Leitura dos catálogos pelo Claude, em lote (Message Batches): a Edge Function só envia e,
// numa próxima rodada, busca o resultado. Assim nenhum PDF grande estoura o tempo da função.
import * as XLSX from 'npm:xlsx@0.18.5'
import { encodeBase64 } from 'jsr:@std/encoding@1/base64'

const API = 'https://api.anthropic.com/v1'
const MODELO = Deno.env.get('GARIMPO_MODELO') ?? 'claude-sonnet-5-5'

export type ItemLido = { nome: string; ref?: string | null; marca?: string | null; categoria?: string | null; preco: number; pacote?: number; esgotado?: boolean; pagina?: number | null }

const FERRAMENTA = {
  name: 'registrar_itens',
  description: 'Registra os produtos do catálogo do fornecedor.',
  input_schema: {
    type: 'object',
    properties: {
      itens: {
        type: 'array',
        items: {
          type: 'object',
          properties: {
            nome: { type: 'string', description: 'Nome do produto como está no catálogo, com a variação (cor, tamanho, modelo) quando houver' },
            ref: { type: ['string', 'null'], description: 'Código/REF/SKU do fornecedor' },
            marca: { type: ['string', 'null'] },
            categoria: { type: ['string', 'null'] },
            preco: { type: 'number', description: 'Valor cobrado pelo fornecedor, em reais' },
            pacote: { type: 'integer', description: 'Quantas unidades esse preço compra (1 se o preço é por unidade; 12 se for "caixa com 12" cobrada inteira)' },
            esgotado: { type: 'boolean' },
            pagina: { type: ['integer', 'null'] },
          },
          required: ['nome', 'preco'],
        },
      },
      observacao: { type: 'string', description: 'Algo importante sobre os preços (ex.: preço com ou sem impostos, pedido mínimo)' },
    },
    required: ['itens'],
  },
}

const INSTRUCAO = `Este é o catálogo ou tabela de preços de um fornecedor atacadista. Extraia TODOS os produtos que têm preço.
- Um produto com várias cores/modelos e REFs diferentes vira um item por REF.
- Se o preço é de uma caixa/pacote/display com N unidades e o catálogo cobra a caixa inteira, informe preco = valor da caixa e pacote = N.
  Se o catálogo mostra o preço por unidade (mesmo vendendo em caixa), informe o preço unitário e pacote = 1.
- Marque esgotado quando o catálogo indicar (carimbo, "esgotado", "indisponível").
- Ignore itens sem preço. Não invente nada.
Responda chamando registrar_itens.`

function chave() {
  const k = Deno.env.get('ANTHROPIC_API_KEY')
  if (!k) throw new Error('falta o segredo ANTHROPIC_API_KEY no Supabase (Edge Functions → Secrets)')
  return k
}
const cabecalhos = () => ({ 'x-api-key': chave(), 'anthropic-version': '2023-06-01', 'content-type': 'application/json' })

function planilhaComoTexto(bytes: Uint8Array) {
  const wb = XLSX.read(bytes, { type: 'array', sheetRows: 3000 })
  return wb.SheetNames.slice(0, 3).map((n) => `### ${n}\n${XLSX.utils.sheet_to_csv(wb.Sheets[n])}`).join('\n\n').slice(0, 350_000)
}

/** Manda o catálogo para leitura em lote. Devolve o id do lote. */
export async function enviarParaLeitura(catalogoId: string, nome: string, bytes: Uint8Array): Promise<string> {
  const ext = (nome.match(/\.[^.]+$/)?.[0] ?? '').toLowerCase()
  const conteudo = ext === '.pdf'
    ? [{ type: 'document', source: { type: 'base64', media_type: 'application/pdf', data: encodeBase64(bytes) } }, { type: 'text', text: INSTRUCAO }]
    : [{ type: 'text', text: `${INSTRUCAO}\n\nConteúdo da planilha (${nome}):\n\n${ext === '.csv' ? new TextDecoder().decode(bytes).slice(0, 350_000) : planilhaComoTexto(bytes)}` }]
  const r = await fetch(`${API}/messages/batches`, {
    method: 'POST', headers: cabecalhos(),
    body: JSON.stringify({ requests: [{ custom_id: catalogoId, params: {
      model: MODELO, max_tokens: 32000, tools: [FERRAMENTA], tool_choice: { type: 'tool', name: FERRAMENTA.name },
      messages: [{ role: 'user', content: conteudo }],
    } }] }),
  })
  if (!r.ok) throw new Error(`Claude (enviar lote): ${r.status} ${(await r.text()).slice(0, 300)}`)
  return (await r.json()).id
}

/** null = ainda processando. */
export async function resultadoLeitura(lote: string): Promise<{ itens: ItemLido[]; observacao?: string } | { erro: string } | null> {
  const r = await fetch(`${API}/messages/batches/${lote}`, { headers: cabecalhos() })
  if (!r.ok) throw new Error(`Claude (consultar lote): ${r.status} ${(await r.text()).slice(0, 300)}`)
  const b = await r.json()
  if (b.processing_status !== 'ended') return null
  if (!b.results_url) return { erro: 'lote terminou sem resultado' }
  const res = await fetch(b.results_url, { headers: cabecalhos() })
  const linha = (await res.text()).split('\n').find((l) => l.trim())
  if (!linha) return { erro: 'resultado vazio' }
  const item = JSON.parse(linha).result
  if (item?.type !== 'succeeded') return { erro: `leitura ${item?.type ?? 'falhou'}: ${JSON.stringify(item?.error ?? '').slice(0, 300)}` }
  const msg = item.message
  const uso = msg.content?.find((c: any) => c.type === 'tool_use')
  if (!uso) return { erro: 'o Claude não devolveu os itens' }
  if (msg.stop_reason === 'max_tokens') return { erro: 'catálogo grande demais para uma leitura; divida o arquivo' }
  return { itens: uso.input?.itens ?? [], observacao: uso.input?.observacao }
}
