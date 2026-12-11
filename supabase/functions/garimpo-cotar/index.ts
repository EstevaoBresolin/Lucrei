// Garimpo: cota no Mercado Livre os itens de catálogos de fornecedores.
// Chamada pelo sistema (usuário logado, empresa atual) ou pelo worker com a service_role
// (nesse caso o corpo traz empresa_id). Usa o token da conta do ML já conectada (ml_conta).
import { createClient } from 'npm:@supabase/supabase-js@2'
import { admin, cors, json, ml } from '../_shared/ml.ts'
import { avaliar, montarBusca } from './match.ts'

const SERVICE_KEY = Deno.env.get('SUPABASE_SERVICE_ROLE_KEY') ?? ''

async function empresaDaChamada(req: Request, corpo: any): Promise<string | null> {
  const auth = req.headers.get('Authorization') ?? ''
  if (SERVICE_KEY && auth === `Bearer ${SERVICE_KEY}`) return corpo.empresa_id ?? null
  const user = createClient(Deno.env.get('SUPABASE_URL')!, Deno.env.get('SUPABASE_ANON_KEY')!, {
    global: { headers: { Authorization: auth } }, auth: { persistSession: false },
  })
  const [{ data: empresa }, { data: membro }] = await Promise.all([user.rpc('empresa_atual'), user.rpc('is_membro')])
  return empresa && membro ? empresa : null
}

Deno.serve(async (req) => {
  if (req.method === 'OPTIONS') return new Response('ok', { headers: cors })
  try {
    const corpo = await req.json().catch(() => ({}))
    const empresa = await empresaDaChamada(req, corpo)
    if (!empresa) return json({ erro: 'Sem permissão' }, 403)
    const db = admin()

    const { data: conta } = await db.from('ml_conta').select('ml_user_id').eq('empresa_id', empresa).maybeSingle()
    if (!conta?.ml_user_id) return json({ erro: 'Conecte o Mercado Livre em Configurações antes de cotar.' }, 400)

    const { data: cfg } = await db.from('garimpo_config').select('score_minimo, dias_validade_cotacao').eq('empresa_id', empresa).maybeSingle()
    const scoreMin = Number(cfg?.score_minimo ?? 62)
    const validade = Number(cfg?.dias_validade_cotacao ?? 7)
    const limite = Math.min(Math.max(Number(corpo.limite ?? 40), 1), 100)

    // Itens a cotar: os pedidos, ou do catálogo, ou todos os pendentes da empresa
    let q = db.from('garimpo_item').select('id, nome, marca, ref').eq('empresa_id', empresa)
    if (Array.isArray(corpo.item_ids) && corpo.item_ids.length) q = q.in('id', corpo.item_ids.slice(0, 500))
    if (corpo.catalogo_id) q = q.eq('catalogo_id', corpo.catalogo_id)
    if (!corpo.incluir_esgotados) q = q.eq('esgotado', false)
    const { data: candidatos, error } = await q.order('created_at').limit(2000)
    if (error) throw error

    let fila = candidatos ?? []
    if (!corpo.forcar && fila.length) {
      const desde = new Date(Date.now() - validade * 864e5).toISOString()
      const recentes = new Set<string>()
      for (let i = 0; i < fila.length; i += 200) {
        const { data } = await db.from('garimpo_cotacao').select('item_id').eq('empresa_id', empresa)
          .in('item_id', fila.slice(i, i + 200).map((x) => x.id)).gte('consultado_em', desde)
        for (const r of data ?? []) recentes.add(r.item_id)
      }
      fila = fila.filter((x) => !recentes.has(x.id))
    }
    const total = fila.length
    fila = fila.slice(0, limite)

    const resumo = { cotados: 0, match_fraco: 0, sem_resultado: 0, erros: [] as string[] }
    const linhas: Record<string, unknown>[] = []
    for (let i = 0; i < fila.length; i += 4) {
      await Promise.all(fila.slice(i, i + 4).map(async (it) => {
        const busca = montarBusca(it.nome, it.marca)
        try {
          const r = await ml(db, empresa, `/sites/MLB/search?q=${encodeURIComponent(busca)}&limit=20`)
          const anuncios = (r.results ?? []).filter((a: any) => (a.condition ?? 'new') === 'new' && a.price)
          const c = avaliar(it.nome, it.marca, it.ref, anuncios, scoreMin)
          linhas.push({ empresa_id: empresa, item_id: it.id, busca, ...c })
          if (c.preco_ref == null) resumo.sem_resultado++
          else if (c.observacao) resumo.match_fraco++
          else resumo.cotados++
        } catch (e) {
          resumo.erros.push(`${it.nome}: ${(e as Error).message}`)
        }
      }))
    }
    if (linhas.length) {
      const { error: e2 } = await db.from('garimpo_cotacao').insert(linhas)
      if (e2) throw e2
    }
    return json({ ...resumo, restantes: Math.max(0, total - fila.length) })
  } catch (e) {
    return json({ erro: String((e as Error).message ?? e) }, 500)
  }
})
