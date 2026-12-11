// Robô do garimpo. O pg_cron chama esta função a cada 10 minutos (7h–22h); cada chamada faz um pedaço
// do trabalho de cada empresa com o piloto automático ligado e soma no resumo do dia (garimpo_rodada):
// lê catálogos (Claude), lê o Gmail, cria pedidos e lembretes, cota no ML, busca fornecedores na web,
// envia os e-mails aprovados e revisita sites atrás de catálogos novos.
// Também pode ser chamada pela tela ("Rodar agora"), só para a empresa atual do usuário.
import { createClient, type SupabaseClient } from 'npm:@supabase/supabase-js@2'
import { baixar, buscarWeb, dominio, IGNORAR, lerSite, linksNoTexto, tipoDe } from './web.ts'
import { type Credencial, enviarEmail, lerCaixa, transportador } from './email.ts'
import { enviarParaLeitura, resultadoLeitura } from './leitura.ts'
import {
  assuntoEmail, assuntoLembrete, corpoEmail, corpoLembrete, corpoWhats, faltaIdentidade, identidade, type Ident, MARCAS, NICHOS_PADRAO,
} from './textos.ts'

const URL_SB = Deno.env.get('SUPABASE_URL')!
const SERVICE = Deno.env.get('SUPABASE_SERVICE_ROLE_KEY')!
const BRAVE = Deno.env.get('BRAVE_KEY') ?? ''
const ORCAMENTO_MS = Number(Deno.env.get('GARIMPO_ORCAMENTO_MS') ?? 115_000) // a função tem 150 s no plano grátis
const CATALOGO_RE = /cat[aá]logo|tabela|lista de pre[cç]o|pre[cç]os|price/i
const cors = { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': 'authorization, x-client-info, apikey, content-type, x-garimpo-token' }
const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status, headers: { ...cors, 'Content-Type': 'application/json' } })
const dormir = (ms: number) => new Promise((r) => setTimeout(r, ms))

type Ctx = {
  db: SupabaseClient; emp: string; gc: Record<string, any>; ident: Ident; cred: Credencial | null
  resumo: Record<string, number>; erros: string[]; fim: number
}
const resta = (c: Ctx) => c.fim - Date.now()
const somar = (c: Ctx, k: string, n: number) => { if (n) c.resumo[k] = (c.resumo[k] ?? 0) + n }
const agora = () => new Date().toISOString()
/** 00:00 de hoje em Brasília (UTC-3), em ISO. */
const inicioDia = () => new Date(new Date(Date.now() - 3 * 36e5).toISOString().slice(0, 10) + 'T03:00:00Z').toISOString()
const semAcento = (s: string) => s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()
const marcaDe = (nome: string) => MARCAS.find((m) => new RegExp(`\\b${semAcento(m).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\b`).test(semAcento(nome))) ?? null
const slug = (s: string) => semAcento(s).replace(/[^\w-]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 60) || 'catalogo'
async function sha256(b: Uint8Array) {
  return [...new Uint8Array(await crypto.subtle.digest('SHA-256', b as BufferSource))].map((x) => x.toString(16).padStart(2, '0')).join('')
}
function erro(c: Ctx, msg: string) { if (!c.erros.includes(msg)) c.erros.push(msg) }

/* ---------------- fornecedores e catálogos ---------------- */
async function prospectPorEmail(c: Ctx, email: string) {
  const { data } = await c.db.from('garimpo_prospect').select('*').eq('empresa_id', c.emp).contains('emails', [email]).limit(1)
  if (data?.[0]) return data[0]
  const { data: d2 } = await c.db.from('garimpo_prospect').select('*').eq('empresa_id', c.emp).eq('dominio', email.split('@')[1] ?? '').limit(1)
  return d2?.[0] ?? null
}

async function registrarCatalogo(c: Ctx, bytes: Uint8Array, nome: string, p: any | null, origem: string, url: string | null = null) {
  const tipo = tipoDe(nome)
  if (!tipo) return false
  const hash = await sha256(bytes)
  const { data: existe } = await c.db.from('garimpo_catalogo').select('id').eq('empresa_id', c.emp).eq('sha256', hash).limit(1)
  if (existe?.length) return false
  const ext = nome.match(/\.[^.]+$/)![0].toLowerCase()
  const caminho = `${c.emp}/${p?.id ?? 'sem_fornecedor'}/${agora().replace(/\D/g, '').slice(0, 14)}_${slug(nome.replace(/\.[^.]+$/, ''))}${ext}`
  const up = await c.db.storage.from('garimpo-catalogos').upload(caminho, bytes, { contentType: tipo, upsert: true })
  if (up.error) throw new Error(`storage: ${up.error.message}`)
  const { error } = await c.db.from('garimpo_catalogo').insert({
    empresa_id: c.emp, arquivo_path: caminho, nome_original: nome, sha256: hash, origem, url_origem: url,
    prospect_id: p?.id ?? null, fornecedor_id: p?.fornecedor_id ?? null,
  })
  if (error) { await c.db.storage.from('garimpo-catalogos').remove([caminho]); if (error.code === '23505') return false; throw error }
  if (p) {
    if (!['analisado', 'aprovado', 'descartado'].includes(p.status)) {
      await c.db.from('garimpo_prospect').update({ status: 'catalogo_recebido' }).eq('id', p.id)
      p.status = 'catalogo_recebido'
    }
    await c.db.from('garimpo_mensagem').update({ status: 'respondido' }).eq('prospect_id', p.id).eq('status', 'enviado')
    // quem mandou ou publicou o catálogo não precisa de pedido nem lembrete
    await c.db.from('garimpo_mensagem').update({ status: 'cancelado', erro: 'catálogo já recebido' }).eq('prospect_id', p.id).in('status', ['pendente', 'aprovado'])
  }
  return true
}

async function baixarERegistrar(c: Ctx, urls: string[], p: any | null, origem: string, max = 2) {
  let n = 0
  for (const url of urls.slice(0, max * 3)) {
    if (n >= max || resta(c) < 20_000) break
    const arq = await baixar(url)
    if (arq && await registrarCatalogo(c, arq.bytes, arq.nome, p, origem, url)) n++
  }
  return n
}

/* ---------------- passos ---------------- */
async function passoLer(c: Ctx) {
  if (!Deno.env.get('ANTHROPIC_API_KEY')) return erro(c, 'leitura de catálogos: falta o segredo ANTHROPIC_API_KEY no Supabase')
  const { data: lendo } = await c.db.from('garimpo_catalogo').select('id, lote_llm').eq('empresa_id', c.emp).eq('status', 'lendo').limit(5)
  for (const cat of lendo ?? []) {
    if (resta(c) < 30_000) return
    const r = await resultadoLeitura(cat.lote_llm)
    if (!r) continue
    if ('erro' in r) { await c.db.from('garimpo_catalogo').update({ status: 'erro', erro: r.erro }).eq('id', cat.id); continue }
    const linhas = r.itens.filter((i) => Number(i.preco) > 0 && i.nome?.trim()).map((i) => {
      const pacote = Math.max(1, Math.round(Number(i.pacote) || 1))
      return {
        empresa_id: c.emp, catalogo_id: cat.id, nome: i.nome.trim().slice(0, 300), ref: i.ref || null, marca: i.marca || marcaDe(i.nome),
        categoria: i.categoria || null, preco: Math.round(Number(i.preco) * 100) / 100, pacote,
        custo_unit: Math.round((Number(i.preco) / pacote) * 10000) / 10000, esgotado: !!i.esgotado, pagina: i.pagina ?? null,
      }
    })
    for (let k = 0; k < linhas.length; k += 500) {
      const { error } = await c.db.from('garimpo_item').insert(linhas.slice(k, k + 500))
      if (error) throw error
    }
    await c.db.from('garimpo_catalogo').update({
      status: linhas.length ? 'lido' : 'erro', metodo: 'claude', total_itens: linhas.length,
      erro: linhas.length ? (r.observacao?.slice(0, 500) || null) : 'nenhum produto com preço (pode ser catálogo sem preços)',
    }).eq('id', cat.id)
    somar(c, 'catalogos_lidos', 1); somar(c, 'itens_lidos', linhas.length)
  }
  const { data: pendentes } = await c.db.from('garimpo_catalogo').select('id, arquivo_path, nome_original').eq('empresa_id', c.emp).eq('status', 'pendente').order('recebido_em').limit(2)
  for (const cat of pendentes ?? []) {
    if (resta(c) < 40_000) return
    try {
      const { data: arq, error } = await c.db.storage.from('garimpo-catalogos').download(cat.arquivo_path)
      if (error || !arq) throw new Error(error?.message ?? 'arquivo não encontrado')
      const lote = await enviarParaLeitura(cat.id, cat.nome_original ?? cat.arquivo_path, new Uint8Array(await arq.arrayBuffer()))
      await c.db.from('garimpo_catalogo').update({ status: 'lendo', lote_llm: lote, erro: null }).eq('id', cat.id)
    } catch (e) {
      await c.db.from('garimpo_catalogo').update({ status: 'erro', erro: String((e as Error).message ?? e).slice(0, 500) }).eq('id', cat.id)
    }
  }
}

async function passoReceber(c: Ctx) {
  if (!c.cred) return
  const jaLidos = async (ids: string[]) => {
    const lidos = new Set<string>()
    for (let k = 0; k < ids.length; k += 200) {
      const { data } = await c.db.from('garimpo_email_lido').select('message_id').eq('empresa_id', c.emp).in('message_id', ids.slice(k, k + 200))
      for (const r of data ?? []) lidos.add(r.message_id)
    }
    return lidos
  }
  const msgs = await lerCaixa(c.cred, 10, jaLidos, 15, c.fim - 25_000)
  for (const m of msgs) {
    if (m.remetente && m.remetente !== c.cred.usuario.toLowerCase()) {
      const p = await prospectPorEmail(c, m.remetente)
      let n = 0
      for (const a of m.anexos) {
        // de quem não é fornecedor conhecido, só entra o que parece catálogo (evita notas, boletos…)
        if (!p && !CATALOGO_RE.test(`${m.assunto} ${a.nome}`)) continue
        if (await registrarCatalogo(c, a.bytes, a.nome, p, 'email')) n++
      }
      if (p && !n) n += await baixarERegistrar(c, linksNoTexto(m.texto), p, 'email')
      if (p && !n) {
        const notas = `${p.notas ?? ''}\n[${agora().slice(0, 16)}] e-mail: ${m.assunto}`.trim()
        await c.db.from('garimpo_prospect').update({ notas, ...(p.status === 'contatado' ? { status: 'respondeu' } : {}) }).eq('id', p.id)
        await c.db.from('garimpo_mensagem').update({ status: 'cancelado', erro: 'fornecedor respondeu' }).eq('prospect_id', p.id).eq('tipo', 'lembrete').in('status', ['pendente', 'aprovado'])
      }
      somar(c, 'catalogos_email', n)
    }
    await c.db.from('garimpo_email_lido').upsert({ empresa_id: c.emp, message_id: m.id }, { onConflict: 'empresa_id,message_id', ignoreDuplicates: true })
  }
}

async function passoPedidos(c: Ctx) {
  const falta = faltaIdentidade(c.ident)
  if (falta.length) return erro(c, `pedidos de catálogo parados: preencha ${falta.join(', ')} em Garimpo → Ajustes`)
  const auto = !!c.gc.envio_automatico && !!c.cred
  const { data: novos } = await c.db.from('garimpo_prospect').select('id, nome, emails, whatsapps').eq('empresa_id', c.emp).eq('status', 'novo')
    .gte('pontuacao', Number(c.gc.pontuacao_minima ?? 3)).order('pontuacao', { ascending: false }).limit(50)
  const linhas: Record<string, unknown>[] = []
  for (const p of novos ?? []) {
    if (p.emails?.[0]) linhas.push({ empresa_id: c.emp, prospect_id: p.id, canal: 'email', tipo: 'pedido', destino: p.emails[0], assunto: assuntoEmail(c.ident), corpo: corpoEmail(c.ident, p.nome), status: auto ? 'aprovado' : 'pendente' })
    // WhatsApp fica na fila: sai pelo WhatsApp Web do lojista (com o Claude no Chrome) ou pelo botão da tela
    if (p.whatsapps?.[0]) linhas.push({ empresa_id: c.emp, prospect_id: p.id, canal: 'whatsapp', tipo: 'pedido', destino: p.whatsapps[0], assunto: null, corpo: corpoWhats(c.ident), status: 'pendente' })
  }
  const dias = Number(c.gc.lembrete_dias ?? 5)
  if (dias > 0) {
    const corte = new Date(Date.now() - dias * 864e5).toISOString()
    const { data: enviados } = await c.db.from('garimpo_mensagem').select('prospect_id, destino, garimpo_prospect(nome, status)').eq('empresa_id', c.emp)
      .eq('tipo', 'pedido').eq('canal', 'email').eq('status', 'enviado').lt('enviado_em', corte).limit(100)
    for (const m of enviados ?? []) {
      const p = m.garimpo_prospect as unknown as { nome: string; status: string } | null
      if (p?.status !== 'contatado') continue
      linhas.push({ empresa_id: c.emp, prospect_id: m.prospect_id, canal: 'email', tipo: 'lembrete', destino: m.destino, assunto: assuntoLembrete(c.ident), corpo: corpoLembrete(c.ident, p.nome), status: auto ? 'aprovado' : 'pendente' })
    }
  }
  if (!linhas.length) return
  const { data, error } = await c.db.from('garimpo_mensagem').upsert(linhas, { onConflict: 'prospect_id,canal,destino,tipo', ignoreDuplicates: true }).select('tipo')
  if (error) throw error
  somar(c, 'pedidos_criados', (data ?? []).filter((d) => d.tipo === 'pedido').length)
  somar(c, 'lembretes_criados', (data ?? []).filter((d) => d.tipo === 'lembrete').length)
}

async function passoCotar(c: Ctx) {
  const { data: conta } = await c.db.from('ml_conta').select('ml_user_id').eq('empresa_id', c.emp).maybeSingle()
  if (!conta?.ml_user_id) return erro(c, 'cotação parada: conecte o Mercado Livre em Configurações')
  for (let i = 0; i < 3 && resta(c) > 45_000; i++) {
    const r = await fetch(`${URL_SB}/functions/v1/garimpo-cotar`, {
      method: 'POST', headers: { Authorization: `Bearer ${SERVICE}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ empresa_id: c.emp, limite: 40 }), signal: AbortSignal.timeout(Math.max(10_000, resta(c) - 20_000)),
    })
    const j = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(`cotação: ${j.erro ?? r.status}`)
    somar(c, 'cotados', Number(j.cotados ?? 0) + Number(j.match_fraco ?? 0))
    if (!j.restantes) break
  }
}

async function passoDescobrir(c: Ctx) {
  if (!BRAVE) return erro(c, 'busca de fornecedores parada: falta o segredo BRAVE_KEY no Supabase')
  const limite = Number(c.gc.buscas_por_dia ?? 6)
  const { count } = await c.db.from('garimpo_busca').select('consulta', { count: 'exact', head: true }).eq('empresa_id', c.emp).gte('executada_em', inicioDia())
  if ((count ?? 0) >= limite || resta(c) < 50_000) return
  const proprios = Object.entries((c.gc.nichos ?? {}) as Record<string, { consultas?: string[] }>).filter(([, v]) => v?.consultas?.length)
  const nichos: [string, string[]][] = proprios.length ? proprios.map(([k, v]) => [k, v.consultas!]) : Object.entries(NICHOS_PADRAO)
  const { data: feitas } = await c.db.from('garimpo_busca').select('consulta, executada_em').eq('empresa_id', c.emp)
  const quando = new Map<string, string>((feitas ?? []).map((f: { consulta: string; executada_em: string }) => [f.consulta, f.executada_em]))
  const todas = nichos.flatMap(([n, qs]) => qs.map((q) => ({ nicho: n, q }))).sort((a, b) => (quando.get(a.q) ?? '').localeCompare(quando.get(b.q) ?? '') || Math.random() - 0.5)
  const alvo = todas[0]
  if (!alvo) return
  const resultados = await buscarWeb(alvo.q, 10, BRAVE)
  const { data: conhecidos } = await c.db.from('garimpo_prospect').select('dominio').eq('empresa_id', c.emp).not('dominio', 'is', null)
  const vistos = new Set((conhecidos ?? []).map((r) => r.dominio))
  const urls = resultados.map((r) => r.url).filter((u) => {
    const d = dominio(u)
    if (!d || vistos.has(d) || IGNORAR.some((i) => d === i || d.endsWith('.' + i))) return false
    vistos.add(d); return true
  })
  const achados = []
  for (let k = 0; k < urls.length && resta(c) > 30_000; k += 5) {
    achados.push(...(await Promise.all(urls.slice(k, k + 5).map((u) => lerSite(u, alvo.q)))).filter(Boolean))
  }
  const linhas = achados.map((a) => ({
    empresa_id: c.emp, nome: a!.nome, dominio: a!.dominio, site: a!.site, nicho: alvo.nicho, fonte: alvo.q, pontuacao: a!.pontuacao,
    emails: [...a!.emails].sort(), whatsapps: [...a!.whatsapps].sort(), telefones: [...a!.telefones].sort(), catalogos_site_em: agora(),
  }))
  let criados: any[] = []
  if (linhas.length) {
    const r = await c.db.from('garimpo_prospect').upsert(linhas, { onConflict: 'empresa_id,dominio', ignoreDuplicates: true }).select('*')
    if (r.error) throw r.error
    criados = r.data ?? []
  }
  somar(c, 'fornecedores_novos', criados.length)
  for (const p of criados) {
    const a = achados.find((x) => x!.dominio === p.dominio)
    if (a?.catalogos.length) somar(c, 'catalogos_site', await baixarERegistrar(c, a.catalogos, p, 'site'))
  }
  await c.db.from('garimpo_busca').upsert({ empresa_id: c.emp, consulta: alvo.q, nicho: alvo.nicho, executada_em: agora(), resultados: achados.length, novos: criados.length }, { onConflict: 'empresa_id,consulta' })
}

async function passoEnviar(c: Ctx) {
  if (!c.cred) return
  const { data: hoje } = await c.db.from('garimpo_mensagem').select('erro').eq('empresa_id', c.emp).eq('canal', 'email').in('status', ['enviado', 'respondido']).gte('enviado_em', inicioDia())
  const restante = Number(c.gc.limite_envios_dia ?? 20) - (hoje ?? []).filter((m) => !(m.erro ?? '').startsWith('envio manual')).length
  if (restante <= 0) return
  const { data: fila } = await c.db.from('garimpo_mensagem').select('*').eq('empresa_id', c.emp).eq('canal', 'email').eq('status', 'aprovado').order('created_at').limit(Math.min(restante, 4))
  if (!fila?.length) return
  const t = transportador(c.cred)
  const de = { nome: [c.ident.contato_nome, c.ident.nome_fantasia].filter(Boolean).join(' - '), email: c.cred.usuario }
  try {
    for (const [i, m] of fila.entries()) {
      if (resta(c) < 30_000) break
      try {
        await enviarEmail(t, de, m.destino, m.assunto ?? assuntoEmail(c.ident), m.corpo)
        await c.db.from('garimpo_mensagem').update({ status: 'enviado', enviado_em: agora(), erro: null }).eq('id', m.id)
        await c.db.from('garimpo_prospect').update({ status: 'contatado' }).eq('id', m.prospect_id).eq('status', 'novo')
        somar(c, 'enviados', 1)
      } catch (e) {
        const msg = String((e as Error).message ?? e)
        if (/535|Invalid login|Username and Password not accepted|EAUTH/i.test(msg)) {
          erro(c, 'o Gmail recusou o login: confira o e-mail e a senha de app em Garimpo → Ajustes')
          break // não marca a mensagem como falha: tenta de novo quando a senha for corrigida
        }
        await c.db.from('garimpo_mensagem').update({ status: 'falhou', erro: msg.slice(0, 500) }).eq('id', m.id)
      }
      if (i < fila.length - 1 && resta(c) > 55_000) await dormir(15_000 + Math.random() * 10_000) // espaça os envios
    }
  } finally { t.close() }
}

async function passoRevisitar(c: Ctx) {
  if (resta(c) < 40_000) return
  const corte = new Date(Date.now() - 30 * 864e5).toISOString()
  const { data } = await c.db.from('garimpo_prospect').select('*').eq('empresa_id', c.emp).not('site', 'is', null)
    .in('status', ['novo', 'contatado', 'respondeu']).or(`catalogos_site_em.is.null,catalogos_site_em.lt.${corte}`)
    .order('pontuacao', { ascending: false }).limit(3)
  for (const p of data ?? []) {
    if (resta(c) < 30_000) break
    const a = await lerSite(p.site, 'revisita')
    const valores: Record<string, unknown> = { catalogos_site_em: agora() }
    if (a) {
      const e = [...a.emails].filter((x) => !p.emails.includes(x)), w = [...a.whatsapps].filter((x) => !p.whatsapps.includes(x))
      if (e.length) valores.emails = [...p.emails, ...e]
      if (w.length) valores.whatsapps = [...p.whatsapps, ...w]
    }
    await c.db.from('garimpo_prospect').update(valores).eq('id', p.id)
    if (a?.catalogos.length) somar(c, 'catalogos_revisitados', await baixarERegistrar(c, a.catalogos, p, 'site'))
  }
}

/* ---------------- rodada ---------------- */
async function rodarEmpresa(db: SupabaseClient, emp: string, fim: number) {
  const [{ data: gc }, { data: empresa }, { data: cred }] = await Promise.all([
    db.from('garimpo_config').select('*').eq('empresa_id', emp).maybeSingle(),
    db.from('empresa').select('nome').eq('id', emp).maybeSingle(),
    db.rpc('garimpo_credencial_email', { p_empresa: emp }),
  ])
  const c: Ctx = {
    db, emp, gc: gc ?? {}, ident: identidade(gc, empresa?.nome ?? ''), cred: (cred as Credencial[] | null)?.[0] ?? null,
    resumo: {}, erros: [], fim,
  }
  if (!c.cred) erro(c, 'e-mail do robô não configurado (Garimpo → Ajustes): sem envio de pedidos nem leitura de respostas')
  const passos: [string, (c: Ctx) => Promise<unknown>][] = [
    ['leitura', passoLer], ['e-mail', passoReceber], ['pedidos', passoPedidos], ['cotação', passoCotar],
    ['busca', passoDescobrir], ['envio', passoEnviar], ['revisita', passoRevisitar],
  ]
  for (const [nome, fn] of passos) {
    if (resta(c) < 15_000) break
    try { await fn(c) } catch (e) { erro(c, `${nome}: ${String((e as Error).message ?? e).slice(0, 250)}`) }
  }
  const { count } = await db.from('garimpo_oportunidade').select('item_id', { count: 'exact', head: true }).eq('empresa_id', emp).eq('oportunidade', true)
  const { data: rod } = await db.from('garimpo_rodada').select('id, resumo').eq('empresa_id', emp).gte('inicio', inicioDia()).order('inicio', { ascending: false }).limit(1).maybeSingle()
  const resumo: Record<string, number> = { ...(rod?.resumo ?? {}) }
  for (const [k, v] of Object.entries(c.resumo)) resumo[k] = (resumo[k] ?? 0) + v
  resumo.oportunidades = count ?? 0
  if (rod) await db.from('garimpo_rodada').update({ resumo, erros: c.erros, fim: agora() }).eq('id', rod.id)
  else await db.from('garimpo_rodada').insert({ empresa_id: emp, inicio: agora(), fim: agora(), resumo, erros: c.erros })
  return { resumo: c.resumo, erros: c.erros }
}

Deno.serve(async (req) => {
  if (req.method === 'OPTIONS') return new Response('ok', { headers: cors })
  const db = createClient(URL_SB, SERVICE, { auth: { persistSession: false } })
  let empresas: string[] = []
  const recebido = req.headers.get('x-garimpo-token')
  // o token do cron fica no Vault (garimpo_token_cron), igual ao que o pg_cron envia
  const token = recebido ? (await db.rpc('garimpo_token_cron')).data as string | null : null
  if (recebido && token && recebido === token) {
    const { data } = await db.from('garimpo_config').select('empresa_id').eq('piloto_automatico', true)
    empresas = (data ?? []).map((r) => r.empresa_id)
  } else {
    const user = createClient(URL_SB, Deno.env.get('SUPABASE_ANON_KEY')!, {
      global: { headers: { Authorization: req.headers.get('Authorization') ?? '' } }, auth: { persistSession: false },
    })
    const [{ data: emp }, { data: membro }] = await Promise.all([user.rpc('empresa_atual'), user.rpc('is_membro')])
    if (!emp || !membro) return json({ erro: 'Sem permissão' }, 403)
    empresas = [emp as string]
  }
  const fim = Date.now() + ORCAMENTO_MS
  const trabalho = (async () => {
    for (const [i, emp] of empresas.entries()) {
      const fatia = (fim - Date.now()) / (empresas.length - i)
      try { await rodarEmpresa(db, emp, Date.now() + fatia) } catch (e) { console.error('garimpo-robo', emp, e) }
    }
  })()
  // responde já (o cron não espera) e continua trabalhando em segundo plano
  // deno-lint-ignore no-explicit-any
  const rt = (globalThis as any).EdgeRuntime
  if (rt?.waitUntil) { rt.waitUntil(trabalho); return json({ ok: true, empresas: empresas.length }, 202) }
  await trabalho
  return json({ ok: true, empresas: empresas.length })
})
