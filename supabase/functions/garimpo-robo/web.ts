// Busca de fornecedores na web, leitura dos sites (contatos e links de catálogo) e download de catálogos.
// Tudo com regex leve: a Edge Function tem só 2 s de CPU por chamada (esperar a rede não conta).

const UA = 'Mozilla/5.0 (compatible; garimpo/0.2; +pesquisa de fornecedores para lojista)'
const EMAIL_RE = /[\w.+-]+@[\w-]+(?:\.[\w-]+)+/g
const WA_LINK_RE = /(?:wa\.me\/|api\.whatsapp\.com\/send\?phone=|whatsapp\.com\/send\/?\?phone=)\+?(\d{10,13})/g
const CEL_RE = /\(?\b(\d{2})\)?[\s.-]?(9\d{4})[\s.-]?(\d{4})\b/g
const FIXO_RE = /\(?\b(\d{2})\)?[\s.-]?([2-5]\d{3})[\s.-]?(\d{4})\b/g
const EMAIL_LIXO = ['example.', 'sentry', 'wixpress', '@2x', '.png', '.jpg', '.webp', 'domain.com', 'seuemail', 'email@', 'exemplo']
const LINKS_CONTATO = /contato|fale|atendimento|sobre|quem-somos|revend|lojista|atacado|cadastro|cat[aá]logo|tabela/i
const ARQ_RE = /\.(pdf|xlsx|xlsm|csv)(\?|#|$)/i
const DRIVE_RE = /(?:drive|docs)\.google\.com\/(?:file\/d\/|open\?id=|uc\?(?:export=download&)?id=)([\w-]{20,})/
const TEXTO_CAT_RE = /cat[aá]logo|tabela|lista de pre[cç]o|pre[cç]os|lan[cç]amentos|price/i
const NAO_CAT_RE = /pol[ií]tica|privacidade|termo|manual|garantia|certificado|contrato|regulamento|nota[-_ ]?fiscal|boleto|curr[ií]culo/i
const SINAIS: Record<string, number> = {
  atacado: 2, lojista: 2, revenda: 1.5, revendedor: 1.5, cnpj: 1.5, distribuidora: 1.5, importadora: 2,
  'pedido mínimo': 2, 'pedido minimo': 2, 'catálogo': 1, catalogo: 1, inmetro: 1, brinquedo: 1, 'pelúcia': 1, pelucia: 1,
  'tabela de preços': 1,
}
export const IGNORAR = [
  'mercadolivre.com.br', 'mercadolibre.com', 'shopee.com.br', 'amazon.com.br', 'magazineluiza.com.br', 'americanas.com.br',
  'casasbahia.com.br', 'aliexpress.com', 'shein.com', 'temu.com', 'facebook.com', 'instagram.com', 'youtube.com', 'tiktok.com',
  'reclameaqui.com.br', 'wikipedia.org', 'cnpja.com', 'econodata.com.br', 'jusbrasil.com.br', 'linkedin.com', 'gov.br',
  'olx.com.br', 'elo7.com.br', 'pinterest.com', 'twitter.com', 'x.com', 'kwai.com', 'google.com',
]
export const LIMITE_BYTES = 40 * 1024 * 1024

export type Achado = {
  nome: string; dominio: string; site: string; fonte: string; pontuacao: number
  emails: Set<string>; whatsapps: Set<string>; telefones: Set<string>; catalogos: string[]
}

export function dominio(url: string) {
  try { return new URL(url).hostname.toLowerCase().replace(/^www\./, '') } catch { return '' }
}

export async function buscarWeb(q: string, n: number, chave: string): Promise<{ titulo: string; url: string }[]> {
  const u = new URL('https://api.search.brave.com/res/v1/web/search')
  u.search = new URLSearchParams({ q, country: 'BR', search_lang: 'pt-br', count: String(n) }).toString()
  const r = await fetch(u, { headers: { 'X-Subscription-Token': chave, Accept: 'application/json' }, signal: AbortSignal.timeout(20000) })
  if (!r.ok) throw new Error(`busca na web: ${r.status} ${(await r.text()).slice(0, 200)}`)
  const j = await r.json()
  return (j?.web?.results ?? []).map((o: any) => ({ titulo: o.title ?? '', url: o.url ?? '' }))
}

async function pagina(url: string, ms = 12000): Promise<{ html: string; url: string } | null> {
  try {
    const r = await fetch(url, { headers: { 'User-Agent': UA, Accept: 'text/html' }, redirect: 'follow', signal: AbortSignal.timeout(ms) })
    if (!r.ok || !(r.headers.get('content-type') ?? '').includes('text/html')) { await r.body?.cancel(); return null }
    const html = await r.text()
    return { html: html.slice(0, 1_500_000), url: r.url || url }
  } catch { return null }
}

const decodificar = (s: string) => s.replace(/&amp;/g, '&').replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&nbsp;/g, ' ')
export function textoDoHtml(html: string) {
  return decodificar(html.replace(/<script[\s\S]*?<\/script>|<style[\s\S]*?<\/style>|<noscript[\s\S]*?<\/noscript>/gi, ' ')
    .replace(/<[^>]+>/g, ' ')).replace(/\s+/g, ' ')
}
function links(html: string, base: string): { href: string; texto: string }[] {
  const out: { href: string; texto: string }[] = []
  for (const m of html.matchAll(/<a\b([^>]*)>([\s\S]{0,400}?)<\/a>/gi)) {
    const href = /href\s*=\s*["']([^"']+)["']/i.exec(m[1])?.[1]
    if (!href || href.startsWith('#') || /^(mailto|tel|javascript):/i.test(href)) continue
    try {
      const title = /title\s*=\s*["']([^"']*)["']/i.exec(m[1])?.[1] ?? ''
      out.push({ href: new URL(decodificar(href.trim()), base).toString(), texto: `${textoDoHtml(m[2])} ${title}`.trim() })
    } catch { /* link inválido */ }
  }
  return out
}

export function extrairContatos(html: string, texto: string, a: Achado) {
  const mailtos = [...html.matchAll(/mailto:([^"'?>\s]+)/gi)].map((m) => m[1])
  for (let e of [...(texto.match(EMAIL_RE) ?? []), ...mailtos]) {
    e = decodeURIComponent(e).replace(/^\.+|\.+$/g, '').toLowerCase()
    if (!EMAIL_LIXO.some((x) => e.includes(x)) && e.length < 80) a.emails.add(e)
  }
  for (const m of html.matchAll(WA_LINK_RE)) a.whatsapps.add(m[1].startsWith('55') ? m[1] : '55' + m[1])
  for (const m of texto.matchAll(CEL_RE)) a.whatsapps.add(`55${m[1]}${m[2]}${m[3]}`)
  for (const m of texto.matchAll(FIXO_RE)) a.telefones.add(`(${m[1]}) ${m[2]}-${m[3]}`)
}

/** Links de PDF/planilha (ou Google Drive) com cara de catálogo; os que dizem "catálogo/tabela" vêm primeiro. */
export function linksCatalogo(html: string, base: string): string[] {
  const achados: [number, string][] = []
  for (const { href, texto } of links(html, base)) {
    const t = `${texto} ${href.split('/').pop()}`
    if (NAO_CAT_RE.test(t)) continue
    if (ARQ_RE.test(href) || DRIVE_RE.test(href)) achados.push([TEXTO_CAT_RE.test(t) ? 0 : 1, href])
  }
  return [...new Map(achados.map(([p, h]) => [h, p])).entries()].sort((a, b) => a[1] - b[1]).map(([h]) => h)
}
export function linksNoTexto(texto: string): string[] {
  const urls = (texto.match(/https?:\/\/[^\s<>"')\]]+/g) ?? []).map((u) => decodificar(u).replace(/[.,;]+$/, ''))
  return [...new Set(urls.filter((u) => ARQ_RE.test(u) || DRIVE_RE.test(u)))]
}

/** Lê a home e algumas páginas de contato/catálogo do site. */
export async function lerSite(url: string, fonte: string, maxPaginas = 5): Promise<Achado | null> {
  let base: string
  try { base = new URL(url).origin } catch { return null }
  const home = await pagina(base)
  if (!home) return null
  const dom = dominio(home.url) || dominio(base)
  const og = /<meta[^>]+property=["']og:site_name["'][^>]+content=["']([^"']+)/i.exec(home.html)?.[1]
  const titulo = og ?? /<title[^>]*>([^<]{1,200})<\/title>/i.exec(home.html)?.[1] ?? dom
  const nome = decodificar(titulo).trim().split(/\s[|\-–—]\s/)[0].slice(0, 80) || dom
  const a: Achado = { nome, dominio: dom, site: new URL(home.url).origin, fonte, pontuacao: 0, emails: new Set(), whatsapps: new Set(), telefones: new Set(), catalogos: [] }
  const internos = [...new Set(links(home.html, home.url)
    .filter((l) => dominio(l.href) === dom && LINKS_CONTATO.test(`${l.href} ${l.texto}`) && !ARQ_RE.test(l.href))
    .map((l) => l.href.split('#')[0]))].slice(0, maxPaginas - 1)
  const outras = (await Promise.all(internos.map((h) => pagina(h, 10000)))).filter(Boolean) as { html: string; url: string }[]
  let textoTotal = ''
  for (const p of [home, ...outras]) {
    const texto = textoDoHtml(p.html)
    textoTotal += ' ' + texto.toLowerCase()
    extrairContatos(p.html, texto, a)
    for (const l of linksCatalogo(p.html, p.url)) if (!a.catalogos.includes(l)) a.catalogos.push(l)
  }
  a.pontuacao = Object.entries(SINAIS).reduce((s, [sinal, peso]) => s + (textoTotal.includes(sinal) ? peso : 0), 0)
  return a
}

const TIPOS: Record<string, string> = {
  '.pdf': 'application/pdf', '.csv': 'text/csv',
  '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', '.xlsm': 'application/vnd.ms-excel.sheet.macroEnabled.12',
}
export const tipoDe = (nome: string) => TIPOS[(nome.match(/\.[^.]+$/)?.[0] ?? '').toLowerCase()]

/** Baixa o arquivo se for PDF, planilha ou CSV (confere os primeiros bytes); senão null. */
export async function baixar(url: string): Promise<{ nome: string; bytes: Uint8Array } | null> {
  const drive = DRIVE_RE.exec(url)
  const alvo = drive ? `https://drive.google.com/uc?export=download&id=${drive[1]}` : url
  try {
    const r = await fetch(alvo, { headers: { 'User-Agent': UA }, redirect: 'follow', signal: AbortSignal.timeout(45000) })
    if (!r.ok || Number(r.headers.get('content-length') ?? 0) > LIMITE_BYTES) { await r.body?.cancel(); return null }
    const buf = new Uint8Array(await r.arrayBuffer())
    if (buf.length < 2000 || buf.length > LIMITE_BYTES) return null
    const ini = new TextDecoder().decode(buf.slice(0, 5))
    const tipo = (r.headers.get('content-type') ?? '').toLowerCase()
    const ext = ini.startsWith('%PDF') ? '.pdf' : ini.startsWith('PK\u0003\u0004') ? '.xlsx'
      : (tipo.includes('csv') || /\.csv(\?|$)/i.test(alvo)) && !new TextDecoder().decode(buf.slice(0, 500)).toLowerCase().includes('<html') ? '.csv' : null
    if (!ext) return null
    const cd = r.headers.get('content-disposition') ?? ''
    let nome = decodeURIComponent(/filename\*?=(?:UTF-8'')?"?([^";]+)/i.exec(cd)?.[1] ?? (drive ? 'catalogo' : new URL(url).pathname.split('/').pop() ?? 'catalogo')).trim() || 'catalogo'
    if (!/\.(pdf|xlsx|xlsm|csv)$/i.test(nome)) nome = nome.replace(/\.[^.]*$/, '') + ext
    return { nome, bytes: buf }
  } catch { return null }
}
