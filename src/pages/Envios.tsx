import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertTriangle, Hammer, Package, RefreshCw } from 'lucide-react'
import { chamar } from '../components/MercadoLivre'
import { erroMsg } from '../lib/supabase'
import { dataBR, hoje, somaDias } from '../lib/fmt'
import { Badge, Button, Empty, ErrorBox, PageHeader, Panel } from '../components/ui'

/** Um envio do Mercado Livre ainda não postado (ação 'envios' da função ml-sync). */
type Item = { titulo: string; mlb: string; qtd: number; variacao: string | null; produto: string | null; unidades: number }
type Envio = {
  envio: number; pedidos: number[]; comprador: string | null; status: string; substatus: string | null
  etapa: 'fabricando' | 'aguardando' | 'etiqueta' | 'impressa'
  enviar_em: string | null; postar_ate: string | null; pronto_ate: string | null; entrega_prevista: string | null
  logistica: string | null; itens: Item[]
}

const ETAPA: Record<Envio['etapa'], { nome: string; tom: 'neutral' | 'good' | 'warn' | 'led' }> = {
  fabricando: { nome: 'Em fabricação', tom: 'warn' },
  aguardando: { nome: 'Etiqueta sai no dia', tom: 'neutral' },
  etiqueta: { nome: 'Etiqueta pronta', tom: 'led' },
  impressa: { nome: 'Etiqueta impressa', tom: 'good' },
}

const diaBR = (iso: string) => new Date(iso + 'T12:00:00')
const nomeDia = (iso: string) => {
  const s = diaBR(iso).toLocaleDateString('pt-BR', { weekday: 'long' })
  return s.charAt(0).toUpperCase() + s.slice(1)
}
const curtoDia = (iso: string) => diaBR(iso).toLocaleDateString('pt-BR', { weekday: 'short' }).replace('.', '')
const ddmm = (iso: string) => dataBR(iso).slice(0, 5)
const hora = (iso: string) => new Date(iso).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit', timeZone: 'America/Sao_Paulo' })
const diaDe = (iso: string) => new Date(iso).toLocaleDateString('en-CA', { timeZone: 'America/Sao_Paulo' })
const relativo = (iso: string, h: string) => (iso === h ? 'hoje' : iso === somaDias(h, 1) ? 'amanhã' : null)

/** Soma o que precisa embalar/fabricar: pelo produto ligado ao anúncio, senão pelo título do anúncio. */
function somar(envios: Envio[]) {
  const m = new Map<string, number>()
  for (const e of envios) for (const i of e.itens) {
    const nome = i.produto ?? (i.variacao ? `${i.titulo} (${i.variacao})` : i.titulo)
    m.set(nome, (m.get(nome) ?? 0) + (i.produto ? i.unidades : i.qtd))
  }
  return [...m.entries()].sort((a, b) => b[1] - a[1])
}

export default function Envios() {
  const [envios, setEnvios] = useState<Envio[] | null>(null)
  const [geradoEm, setGeradoEm] = useState<string | null>(null)
  const [erro, setErro] = useState<string | null>(null)
  const [carregando, setCarregando] = useState(false)

  const carregar = useCallback(async () => {
    setCarregando(true); setErro(null)
    try {
      const r = await chamar('envios')
      setEnvios(r.envios ?? []); setGeradoEm(r.gerado_em ?? null)
    } catch (e) { setErro(erroMsg(e)) } finally { setCarregando(false) }
  }, [])
  useEffect(() => { carregar() }, [carregar])

  const h = hoje()
  const { atrasados, dias } = useMemo(() => {
    const lista = envios ?? []
    const atrasados = lista.filter((e) => e.enviar_em && e.enviar_em < h && e.etapa !== 'fabricando')
    const prontoDia = (e: Envio) => (e.pronto_ate ? diaDe(e.pronto_ate) : null)
    const datas = new Set<string>()
    for (let i = 0; i < 7; i++) datas.add(somaDias(h, i))
    for (const e of lista) {
      if (e.enviar_em && e.enviar_em >= h) datas.add(e.enviar_em)
      const p = prontoDia(e); if (p && p >= h) datas.add(p)
    }
    const dias = [...datas].sort().map((d) => ({
      dia: d,
      enviar: lista.filter((e) => e.enviar_em === d),
      prontos: lista.filter((e) => prontoDia(e) === d || (d === h && prontoDia(e) != null && prontoDia(e)! < h && e.etapa === 'fabricando')),
    }))
    return { atrasados, dias }
  }, [envios, h])

  const naoConectado = erro?.includes('não conectado')

  return (
    <div>
      <PageHeader title="Envios" sub="O que embalar e o que deixar pronto em cada dia, direto do Mercado Livre."
        actions={!naoConectado && <div className="flex items-center gap-3">
          {geradoEm && <span className="hidden text-xs text-muted sm:inline">Atualizado às {hora(geradoEm)}</span>}
          <Button size="sm" onClick={carregar} disabled={carregando}><RefreshCw size={15} className={carregando ? 'animate-spin' : ''} /> Atualizar</Button>
        </div>} />

      {naoConectado ? (
        <Panel><Empty title="Conecte o Mercado Livre para ver os envios">Em <Link to="/config" className="underline">Configurações → Mercado Livre</Link>.</Empty></Panel>
      ) : erro ? <ErrorBox msg={erro} /> : !envios ? (
        <Panel className="flex items-center gap-3 p-6 text-sm text-muted"><RefreshCw size={16} className="animate-spin" /> Buscando os envios no Mercado Livre…</Panel>
      ) : (
        <>
          {/* Faixa da semana: quanto tem em cada dia */}
          <nav aria-label="Dias" className="-mx-4 mb-4 flex gap-2 overflow-x-auto px-4 pb-1 md:mx-0 md:px-0">
            {dias.map(({ dia, enviar, prontos }) => {
              const rel = relativo(dia, h)
              return (
                <a key={dia} href={`#dia-${dia}`}
                  className={`flex min-w-[92px] shrink-0 flex-col rounded-box border px-3 py-2 text-sm hover:border-ink/40 ${dia === h ? 'border-ink bg-panel' : 'border-line bg-panel'}`}>
                  <span className="font-semibold capitalize">{rel ?? curtoDia(dia)}</span>
                  <span className="num text-xs text-muted">{ddmm(dia)}</span>
                  <span className="mt-1.5 flex flex-col gap-0.5 text-xs">
                    <span className={enviar.length ? 'font-medium text-ink' : 'text-muted'}><Package size={12} className="mr-1 inline" />{enviar.length} enviar</span>
                    <span className={prontos.length ? 'font-medium text-warn' : 'text-muted'}><Hammer size={12} className="mr-1 inline" />{prontos.length} pronto{prontos.length === 1 ? '' : 's'}</span>
                  </span>
                </a>
              )
            })}
          </nav>

          {atrasados.length > 0 && (
            <Panel className="mb-4 border-bad/40" title={<span className="flex items-center gap-2 text-bad"><AlertTriangle size={17} /> Atrasados: já era para ter postado ({atrasados.length})</span>}>
              <div className="p-4"><Lista envios={atrasados} mostrar="atrasado" /></div>
            </Panel>
          )}

          <div className="flex flex-col gap-4">
            {dias.map(({ dia, enviar, prontos }) => {
              const rel = relativo(dia, h)
              const vazio = !enviar.length && !prontos.length
              if (vazio && dia > somaDias(h, 1)) return null
              const corte = enviar.map((e) => e.postar_ate).filter(Boolean).sort()[0]
              return (
                <Panel key={dia} className="scroll-mt-4" title={<span id={`dia-${dia}`} className="scroll-mt-4">{nomeDia(dia)}, {ddmm(dia)}{rel && <span className="ml-2 font-normal text-muted">({rel})</span>}</span>}>
                  {vazio ? <p className="px-4 py-3 text-sm text-muted">Nada para enviar nem para deixar pronto.</p> : (
                    <div className="grid divide-y divide-line md:grid-cols-2 md:divide-x md:divide-y-0">
                      <Bloco icone={<Package size={16} />} titulo={`Enviar (${enviar.length})`} detalhe={corte ? `postar até ${hora(corte)}` : null} envios={enviar} mostrar="enviar"
                        vazio="Nenhum envio neste dia." />
                      <Bloco icone={<Hammer size={16} />} titulo={`Deixar pronto (${prontos.length})`} detalhe={prontos.length ? 'itens com prazo de fabricação' : null} envios={prontos} mostrar="pronto"
                        vazio="Nada para terminar neste dia." tom="warn" />
                    </div>
                  )}
                </Panel>
              )
            })}
          </div>
          {!envios.length && <p className="mt-4 text-sm text-muted">Nenhum envio pendente no Mercado Livre agora.</p>}
          <p className="mt-4 text-xs text-muted">As datas vêm do Mercado Livre: “Enviar” é o dia em que a etiqueta sai e você precisa postar; “Deixar pronto” é o fim do prazo de fabricação que você informou no anúncio. Vendas Full não aparecem aqui.</p>
        </>
      )}
    </div>
  )
}

function Bloco({ icone, titulo, detalhe, envios, mostrar, vazio, tom }: { icone: React.ReactNode; titulo: string; detalhe: string | null; envios: Envio[]; mostrar: 'enviar' | 'pronto'; vazio: string; tom?: 'warn' }) {
  const soma = somar(envios)
  return (
    <div className="min-w-0 p-4">
      <h3 className={`mb-2 flex flex-wrap items-center gap-x-2 font-semibold ${tom === 'warn' ? 'text-warn' : ''}`}>{icone}{titulo}{detalhe && <span className="text-sm font-normal text-muted">· {detalhe}</span>}</h3>
      {!envios.length ? <p className="text-sm text-muted">{vazio}</p> : (
        <>
          <div className="mb-3 rounded-box bg-line/30 px-3 py-2 text-sm">
            <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">{mostrar === 'pronto' ? 'Total para terminar' : 'Total para separar'}</p>
            <ul>{soma.map(([nome, n]) => <li key={nome} className="flex gap-2"><span className="num w-8 shrink-0 font-semibold">{n}×</span><span className="min-w-0">{nome}</span></li>)}</ul>
          </div>
          <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">Pedidos</p>
          <Lista envios={envios} mostrar={mostrar} />
        </>
      )}
    </div>
  )
}

function Lista({ envios, mostrar }: { envios: Envio[]; mostrar: 'enviar' | 'pronto' | 'atrasado' }) {
  return (
    <ul className="divide-y divide-line text-sm">
      {envios.map((e) => (
        <li key={e.envio} className="py-2 first:pt-0 last:pb-0">
          <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1">
            <div className="min-w-0">
              {e.itens.map((i, k) => (
                <p key={k} className="min-w-0"><span className="num font-medium">{i.qtd}×</span> {i.titulo}{i.variacao && <span className="text-muted"> · {i.variacao}</span>}</p>
              ))}
            </div>
            {e.etapa !== 'aguardando' && <Badge tone={ETAPA[e.etapa].tom}>{ETAPA[e.etapa].nome}</Badge>}
          </div>
          <p className="mt-0.5 text-xs text-muted">
            {[
              mostrar === 'pronto'
                ? (e.enviar_em ? <>Envia em <b className="text-ink">{ddmm(e.enviar_em)}</b></> : 'Dia de envio: o ML define quando ficar pronto')
                : e.pronto_ate && e.etapa === 'fabricando' ? <>Fica pronto em {ddmm(diaDe(e.pronto_ate))}</>
                : mostrar === 'atrasado' && e.enviar_em ? <>Era para postar em {ddmm(e.enviar_em)}</>
                : e.postar_ate ? <>Postar até {hora(e.postar_ate)}</> : null,
              e.logistica, e.comprador,
              <a href={`https://www.mercadolivre.com.br/vendas/${e.pedidos[0]}/detalhe`} target="_blank" rel="noreferrer" className="underline">pedido {e.pedidos[0]}</a>,
            ].filter(Boolean).map((t, k) => <span key={k}>{k > 0 && ' · '}{t}</span>)}
          </p>
        </li>
      ))}
    </ul>
  )
}
