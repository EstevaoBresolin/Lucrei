// Montagem da busca e comparação entre o item do catálogo e os anúncios do ML.

const RUIDO = [
  /\bsolapa\b/gi, /\bna (?:cx|caixa|rede|solapa)\b/gi, /\brede\b/gi, /\bindiv\.?\b/gi, /\bsortid[oa]s?\b/gi,
  /\b(?:cx|caixa|display|pacote|pct)\s*c\/\s*\d+\b/gi, /\bc\/\s*\d+\s*(?:pçs|pcs|pecas|peças)?\b/gi,
  /\bref\.?\s*\S+/gi, /\bpeq\b/gi, /\bgde\b/gi, /[|·•]/g,
]
const VAZIAS = new Set(['de', 'da', 'do', 'das', 'dos', 'e', 'com', 'para', 'p', 'c', 'a', 'o', 'em', 'na', 'no'])

export const norm = (s: string) =>
  (s ?? '').normalize('NFKD').replace(/[̀-ͯ]/g, '').toLowerCase()
    .replace(/[^\w\s/]/g, ' ').replace(/\s+/g, ' ').trim()

export function montarBusca(nome: string, marca?: string | null, maxPalavras = 9) {
  let t = nome
  for (const r of RUIDO) t = t.replace(r, ' ')
  const palavras = t.split(/\s+/).filter(Boolean)
  if (marca && !norm(t).includes(norm(marca))) palavras.push(marca)
  return palavras.slice(0, maxPalavras).join(' ').trim()
}

const tokens = (s: string) => new Set(norm(s).split(' ').filter((w) => w.length > 1 && !VAZIAS.has(w)))

/** 0-100: cobertura das palavras do item no título + semelhança geral (Dice). */
export function score(nome: string, titulo: string, marca?: string | null, ref?: string | null) {
  const a = tokens(montarBusca(nome, null, 20)), b = tokens(titulo)
  if (!a.size || !b.size) return 0
  let comum = 0
  for (const w of a) if (b.has(w) || [...b].some((x) => x.length > 3 && (x.startsWith(w) || w.startsWith(x)))) comum++
  const cobertura = comum / a.size
  const dice = (2 * comum) / (a.size + b.size)
  let s = 100 * (0.65 * cobertura + 0.35 * dice)
  const nt = norm(titulo)
  if (marca && nt.includes(norm(marca))) s += 8
  if (ref && ref.length >= 3 && new RegExp(`\\b${norm(ref).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\b`).test(nt)) s += 12
  return Math.min(100, s)
}

const UNIDADES = [
  /\b(?:kit|combo|lote|caixa|cx|display|pacote|pct)\s*(?:c\/|com|de)?\s*(\d{1,3})\b/i,
  /\b(\d{1,3})\s*(?:unidades|unid\.?|un\.?)(?:\s|$)/i,
  /^\s*(\d{1,2})\s+(?!anos|cm|mm|ml|g\b|kg|pe[cç]as|pcs|pçs|notas|cores)[a-zà-ú]/i,
]
export function unidadesNoTitulo(titulo: string) {
  for (const r of UNIDADES) {
    const m = titulo.match(r)
    if (m) { const n = Number(m[1]); if (n >= 2 && n <= 500) return n }
  }
  return 1
}

const mediana = (v: number[]) => { const s = [...v].sort((x, y) => x - y), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2 }
const r2 = (n: number) => Math.round(n * 100) / 100

/** Separa os anúncios parecidos, converte kits para preço por unidade e tira a mediana dos melhores. */
export function avaliar(nome: string, marca: string | null, ref: string | null, anuncios: any[], scoreMin: number) {
  const av = anuncios.map((a) => {
    const un = unidadesNoTitulo(a.title ?? '')
    return { score: score(nome, a.title ?? '', marca, ref), unit: Number(a.price) / un, un, titulo: a.title, link: a.permalink }
  })
  if (!av.length) return { preco_ref: null, preco_min: null, preco_max: null, n_anuncios: 0, score: 0, titulo: null, link: null, unidades_anuncio: 1, observacao: 'sem resultados' }
  let bons = av.filter((a) => a.score >= scoreMin), observacao: string | null = null
  if (!bons.length) { bons = [...av].sort((x, y) => y.score - x.score).slice(0, 3); observacao = 'match fraco' }
  bons.sort((x, y) => y.score - x.score)
  const top = bons.slice(0, 7), precos = top.map((a) => a.unit), m = top[0]
  return {
    preco_ref: r2(mediana(precos)), preco_min: r2(Math.min(...precos)), preco_max: r2(Math.max(...precos)),
    n_anuncios: bons.length, score: Math.round(m.score * 10) / 10, titulo: m.titulo, link: m.link,
    unidades_anuncio: m.un, observacao,
  }
}
