import { supabase } from './supabase'

/** Garimpo de fornecedores: tipos, textos dos pedidos de catálogo e chamada da cotação. */

export type StatusProspect = 'novo' | 'contatado' | 'respondeu' | 'catalogo_recebido' | 'analisado' | 'aprovado' | 'descartado'
export type Prospect = {
  id: string; nome: string; dominio: string | null; site: string | null; nicho: string | null; fonte: string | null
  pontuacao: number; status: StatusProspect; emails: string[]; whatsapps: string[]; telefones: string[]
  exige_cnpj: boolean | null; pedido_minimo: string | null; notas: string | null; created_at: string
}
export type StatusMensagem = 'pendente' | 'aprovado' | 'enviado' | 'falhou' | 'respondido' | 'cancelado'
export type Mensagem = {
  id: string; prospect_id: string; canal: 'email' | 'whatsapp'; destino: string; assunto: string | null; corpo: string
  status: StatusMensagem; erro: string | null; created_at: string; enviado_em: string | null; tipo: 'pedido' | 'lembrete'
  garimpo_prospect: { nome: string; site: string | null } | null
}
export type Catalogo = {
  id: string; prospect_id: string | null; arquivo_path: string; nome_original: string | null; origem: string; url_origem: string | null
  status: 'pendente' | 'lendo' | 'lido' | 'erro'; metodo: string | null; erro: string | null; total_itens: number | null; recebido_em: string
  garimpo_prospect: { nome: string } | null
}
export type Oportunidade = {
  item_id: string; catalogo_id: string; fornecedor_nome: string | null; nome: string; ref: string | null; marca: string | null
  esgotado: boolean; preco_catalogo: number; pacote: number; formato: string | null; custo: number | null; preco_ml: number | null
  lucro: number | null; margem: number | null; custo_max_alvo: number | null; desconto_necessario: number | null
  oportunidade: boolean | null; score: number | null; n_anuncios: number | null; anuncio_titulo: string | null
  anuncio_link: string | null; observacao: string | null; consultado_em: string | null
}
export type GarimpoConfig = {
  empresa_id?: string; margem_alvo: number; score_minimo: number; dias_validade_cotacao: number
  razao_social: string | null; nome_fantasia: string | null; cnpj: string | null
  contato_nome: string | null; contato_email: string | null; contato_whatsapp: string | null; cidade: string | null; canais_venda: string | null
  piloto_automatico: boolean; envio_automatico: boolean; limite_envios_dia: number; buscas_por_dia: number
  lembrete_dias: number; pontuacao_minima: number
}
export type Rodada = { id: string; inicio: string; fim: string | null; resumo: Record<string, number>; erros: string[] }

export const STATUS_PROSPECT: Record<StatusProspect, { nome: string; tom: 'neutral' | 'good' | 'bad' | 'warn' | 'led' }> = {
  novo: { nome: 'Novo', tom: 'neutral' },
  contatado: { nome: 'Contatado', tom: 'led' },
  respondeu: { nome: 'Respondeu', tom: 'warn' },
  catalogo_recebido: { nome: 'Catálogo recebido', tom: 'warn' },
  analisado: { nome: 'Analisado', tom: 'led' },
  aprovado: { nome: 'Aprovado', tom: 'good' },
  descartado: { nome: 'Descartado', tom: 'bad' },
}

/* ---------- Textos (iguais aos do worker garimpo/outreach.py) ---------- */
type Ident = Record<'razao_social' | 'nome_fantasia' | 'cnpj' | 'contato_nome' | 'email' | 'whatsapp' | 'cidade' | 'canais_venda', string>

export function identidade(c: GarimpoConfig | null, nomeEmpresa: string): Ident {
  const fantasia = c?.nome_fantasia || nomeEmpresa
  return {
    razao_social: c?.razao_social || fantasia, nome_fantasia: fantasia, cnpj: c?.cnpj ?? '',
    contato_nome: c?.contato_nome ?? '', email: c?.contato_email ?? '', whatsapp: c?.contato_whatsapp ?? '',
    cidade: c?.cidade ?? '', canais_venda: c?.canais_venda || 'Mercado Livre e Shopee',
  }
}
export const faltaIdentidade = (i: Ident) =>
  (['contato_nome', 'cnpj', 'cidade'] as const).filter((k) => !i[k]).map((k) => ({ contato_nome: 'seu nome', cnpj: 'CNPJ', cidade: 'cidade' })[k])

export const assuntoEmail = (i: Ident) => `Cadastro de lojista e pedido de catálogo - ${i.nome_fantasia}`
export const corpoEmail = (i: Ident, fornecedor: string) => `Olá, equipe ${fornecedor}!

Meu nome é ${i.contato_nome}, da ${i.razao_social} (CNPJ ${i.cnpj}), de ${i.cidade}.
Vendemos brinquedos e pelúcias pela internet (${i.canais_venda}) e estamos ampliando nosso mix de fornecedores.

Gostaria de abrir cadastro como lojista e receber:
1. Catálogo ou tabela de preços atualizada (PDF ou planilha);
2. Pedido mínimo e condições de pagamento;
3. Prazo e custo de frete para ${i.cidade};
4. Se há restrição para revenda em marketplaces;
5. Confirmação de que os itens têm certificação Inmetro e saem com nota fiscal.

Pode responder por aqui${i.whatsapp ? ` ou pelo WhatsApp ${i.whatsapp}` : ''}.

Obrigado!
${i.contato_nome}
${i.razao_social}${i.email ? ` | ${i.email}` : ''}
`
export const corpoWhats = (i: Ident) =>
  `Olá! Aqui é ${i.contato_nome}, da ${i.nome_fantasia} (CNPJ ${i.cnpj}), de ${i.cidade}. ` +
  'Vendemos brinquedos e pelúcias online e queremos abrir cadastro como lojista. ' +
  'Vocês podem me enviar o catálogo/tabela de preços, o pedido mínimo e as condições de pagamento e frete? Obrigado!'

export const linkWhats = (numero: string, texto: string) => `https://wa.me/${numero.replace(/\D/g, '')}?text=${encodeURIComponent(texto)}`
/** Número só com dígitos e com 55 na frente. */
export const numeroWhats = (v: string) => { const d = v.replace(/\D/g, ''); return d ? (d.startsWith('55') && d.length > 11 ? d : '55' + d) : '' }
export const dominioDe = (url: string) => {
  try { return new URL(/^https?:\/\//.test(url) ? url : 'https://' + url).hostname.toLowerCase().replace(/^www\./, '') } catch { return null }
}

/* ---------- Arquivos ---------- */
export const TIPOS_CATALOGO: Record<string, string> = {
  pdf: 'application/pdf', csv: 'text/csv',
  xlsx: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  xlsm: 'application/vnd.ms-excel.sheet.macroEnabled.12',
}
export async function sha256(buf: ArrayBuffer) {
  const h = await crypto.subtle.digest('SHA-256', buf)
  return [...new Uint8Array(h)].map((b) => b.toString(16).padStart(2, '0')).join('')
}
export const slug = (s: string) => s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().replace(/[^\w-]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 60) || 'catalogo'

/* ---------- Cotação no ML (edge function garimpo-cotar) ---------- */
export type ResumoCotacao = { cotados: number; match_fraco: number; sem_resultado: number; erros: string[]; restantes: number }
export async function cotar(corpo: { catalogo_id?: string; item_ids?: string[]; limite?: number; forcar?: boolean }): Promise<ResumoCotacao> {
  const { data, error } = await supabase.functions.invoke('garimpo-cotar', { body: corpo })
  if (error) {
    const ctx = (error as { context?: Response }).context
    const r = ctx ? await ctx.json().catch(() => null) : null
    throw new Error(r?.erro ?? error.message)
  }
  if (data?.erro) throw new Error(data.erro)
  return data as ResumoCotacao
}
