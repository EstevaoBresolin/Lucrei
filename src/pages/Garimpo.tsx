import { useMemo, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { AlertTriangle, Bot, Check, ExternalLink, FileUp, Mail, MessageCircle, Pickaxe, Plus, RefreshCw, X } from 'lucide-react'
import { supabase, erroMsg } from '../lib/supabase'
import { useLoad } from '../lib/useQuery'
import { useAuth } from '../lib/auth'
import { dataBR, dataHoraBR, emailValido, mascaraTel, money, parseNum, percent, telValido } from '../lib/fmt'
import type { TaxaVigente } from '../lib/types'
import {
  assuntoEmail, corpoEmail, corpoWhats, cotar, dominioDe, faltaIdentidade, identidade, linkWhats, numeroWhats, sha256, slug,
  STATUS_PROSPECT, TIPOS_CATALOGO,
  type Catalogo, type GarimpoConfig, type Mensagem, type Oportunidade, type Prospect, type Rodada, type StatusMensagem, type StatusProspect,
} from '../lib/garimpo'
import {
  Badge, BotaoExcluir, Button, Empty, ErrorBox, Field, Input, Loading, Modal, NumInput, PageHeader, Panel, Select, Stat, Table, Textarea,
  useConfirm, useToast,
} from '../components/ui'

type Aba = 'oportunidades' | 'catalogos' | 'fornecedores' | 'mensagens' | 'ajustes'
const ABAS: [Aba, string][] = [
  ['oportunidades', 'Oportunidades'], ['catalogos', 'Catálogos'], ['fornecedores', 'Fornecedores'], ['mensagens', 'Mensagens'], ['ajustes', 'Ajustes'],
]
const CONFIG_PADRAO: GarimpoConfig = {
  margem_alvo: 0.2, score_minimo: 62, dias_validade_cotacao: 7, razao_social: null, nome_fantasia: null, cnpj: null,
  contato_nome: null, contato_email: null, contato_whatsapp: null, cidade: null, canais_venda: null,
  piloto_automatico: false, envio_automatico: false, limite_envios_dia: 20, buscas_por_dia: 6, lembrete_dias: 5, pontuacao_minima: 3,
}

function useConfigGarimpo() {
  const r = useLoad<GarimpoConfig | null>(() => supabase.from('garimpo_config').select('*').maybeSingle(), [])
  const config = useMemo(() => ({ ...CONFIG_PADRAO, ...(r.data ?? {}) }) as GarimpoConfig, [r.data])
  return { ...r, config }
}

export default function Garimpo() {
  const [params, setParams] = useSearchParams()
  const aba = (ABAS.find(([k]) => k === params.get('aba'))?.[0] ?? 'oportunidades') as Aba
  const ir = (a: Aba, extra: Record<string, string> = {}) => setParams({ aba: a, ...extra }, { replace: true })
  const cfg = useConfigGarimpo()
  return (
    <div>
      <PageHeader title="Garimpo" sub="Fornecedores novos, catálogos e a margem de cada item no Mercado Livre." />
      {!cfg.carregando && <Robo config={cfg.config} ajustes={() => ir('ajustes')} />}
      <div role="tablist" className="mb-5 flex gap-1 overflow-x-auto border-b border-line">
        {ABAS.map(([k, l]) => (
          <button key={k} role="tab" aria-selected={aba === k} onClick={() => ir(k)}
            className={`whitespace-nowrap px-3 pb-2.5 pt-1 text-[15px] ${aba === k ? 'led-strip font-semibold' : 'text-muted hover:text-ink'}`}>{l}</button>
        ))}
      </div>
      {aba === 'oportunidades' && <Oportunidades config={cfg.config} catalogoInicial={params.get('catalogo') ?? ''} />}
      {aba === 'catalogos' && <Catalogos verItens={(id) => ir('oportunidades', { catalogo: id })} />}
      {aba === 'fornecedores' && <Fornecedores config={cfg.config} verMensagens={() => ir('mensagens')} />}
      {aba === 'mensagens' && <Mensagens />}
      {aba === 'ajustes' && <Ajustes config={cfg.config} carregando={cfg.carregando} recarregar={cfg.recarregar} />}
    </div>
  )
}

/* ====================================================================== */
/* Piloto automático: o que o robô fez na última rodada                   */
/* ====================================================================== */
const ROTULOS: [string, string][] = [
  ['fornecedores_novos', 'fornecedores novos'], ['catalogos_site', 'catálogos dos sites'], ['catalogos_revisitados', 'catálogos em revisitas'],
  ['pedidos_criados', 'pedidos criados'], ['lembretes_criados', 'lembretes'], ['enviados', 'e-mails enviados'],
  ['catalogos_email', 'catálogos por e-mail'], ['itens_lidos', 'itens lidos'], ['cotados', 'cotados no ML'], ['oportunidades', 'oportunidades'],
]

function Robo({ config, ajustes }: { config: GarimpoConfig; ajustes: () => void }) {
  const toast = useToast()
  const { podeEditar } = useAuth()
  async function rodarAgora() {
    const { error } = await supabase.functions.invoke('garimpo-robo', { body: {} })
    if (error) return toast(erroMsg(error), 'bad')
    toast('O robô começou. Em 2 minutos, recarregue a página para ver o resultado.')
  }
  const { data } = useLoad<Rodada[]>(() => supabase.from('garimpo_rodada').select('*').order('inicio', { ascending: false }).limit(1), [])
  const r = data?.[0]
  const pendentes = useLoad<{ id: string }[]>(() => supabase.from('garimpo_mensagem').select('id').eq('status', 'pendente').limit(200), [])
  const nPend = pendentes.data?.length ?? 0
  if (!config.piloto_automatico) return (
    <div className="mb-5 flex flex-wrap items-center gap-3 rounded-box border border-line bg-panel px-4 py-3 text-sm">
      <Bot size={20} className="text-muted" />
      <span className="flex-1"><b>Piloto automático desligado.</b> Ligado, o robô busca fornecedores todo dia, baixa catálogos, pede aos outros e cobra quem não respondeu.</span>
      <Button size="sm" variant="primary" onClick={ajustes}>Ligar</Button>
    </div>
  )
  const itens = r ? ROTULOS.filter(([k]) => Number(r.resumo?.[k]) > 0) : []
  return (
    <div className="mb-5 rounded-box border border-line bg-panel px-4 py-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <Bot size={20} className="text-ledink" />
        <b>Piloto automático ligado</b>
        <span className="text-muted">
          {r ? `· última passada ${dataHoraBR(r.fim ?? r.inicio)} (a cada 10 min, das 7h às 22h)` : '· trabalha a cada 10 minutos, das 7h às 22h'}
        </span>
        {podeEditar && <Button size="sm" variant="ghost" className="ml-auto" onClick={rodarAgora}><RefreshCw size={14} /> Rodar agora</Button>}
        {config.envio_automatico ? <Badge tone="good">envia sozinho até {config.limite_envios_dia}/dia</Badge> : <Badge tone="warn">pedidos esperam sua aprovação</Badge>}
      </div>
      {r && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {itens.length ? itens.map(([k, l]) => <Badge key={k} tone={k === 'oportunidades' ? 'good' : 'led'}>{r.resumo[k]} {l}</Badge>) : <span className="text-muted">Nada novo nesta rodada.</span>}
        </div>
      )}
      {nPend > 0 && <p className="mt-2 text-muted">{nPend === 1 ? '1 mensagem espera' : `${nPend} mensagens esperam`} na aba Mensagens: WhatsApp (peça ao Claude para mandar pelo seu WhatsApp Web, ou toque em cada uma) e e-mails para aprovar, se o envio automático estiver desligado.</p>}
      {r?.erros?.map((e) => <p key={e} className="mt-1.5 flex items-start gap-1.5 text-warn"><AlertTriangle size={14} className="mt-0.5 shrink-0" />{e}</p>)}
    </div>
  )
}

/* ====================================================================== */
/* Oportunidades                                                          */
/* ====================================================================== */
function Oportunidades({ config, catalogoInicial }: { config: GarimpoConfig; catalogoInicial: string }) {
  const toast = useToast()
  const { podeEditar } = useAuth()
  const [catalogo, setCatalogo] = useState(catalogoInicial)
  const [soMeta, setSoMeta] = useState(true)
  const [busca, setBusca] = useState('')
  const [progresso, setProgresso] = useState<string | null>(null)
  const cats = useLoad<Catalogo[]>(() => supabase.from('garimpo_catalogo').select('*, garimpo_prospect(nome)').eq('status', 'lido').order('recebido_em', { ascending: false }), [])
  const { data, carregando, erro, recarregar } = useLoad<Oportunidade[]>(() => {
    let q = supabase.from('garimpo_oportunidade').select('*').order('margem', { ascending: false, nullsFirst: false }).limit(3000)
    if (catalogo) q = q.eq('catalogo_id', catalogo)
    return q
  }, [catalogo])

  const linhas = data ?? []
  const meta = Number(config.margem_alvo)
  const cotados = linhas.filter((l) => l.margem != null)
  const acima = linhas.filter((l) => l.oportunidade)
  const termo = busca.trim().toLowerCase()
  const vis = (soMeta ? acima : cotados).filter((l) => !termo || `${l.nome} ${l.ref ?? ''} ${l.fornecedor_nome ?? ''}`.toLowerCase().includes(termo))

  async function cotarTudo() {
    const total = linhas.filter((l) => !l.esgotado).length
    let feitos = 0
    setProgresso('Cotando no Mercado Livre…')
    try {
      for (let i = 0; i < 25; i++) {
        const r = await cotar({ catalogo_id: catalogo || undefined, limite: 40 })
        const lote = r.cotados + r.match_fraco + r.sem_resultado
        feitos += lote
        setProgresso(`Cotando no Mercado Livre… ${feitos} feitos${r.restantes ? `, faltam ${r.restantes}` : ''}`)
        if (r.erros.length) toast(`Alguns itens deram erro: ${r.erros[0]}`, 'bad')
        if (!r.restantes || lote === 0) break
      }
      toast(feitos ? `${feitos} itens cotados.` : total ? 'Tudo já estava cotado nos últimos dias.' : 'Nenhum item para cotar.')
    } catch (e) { toast(erroMsg(e), 'bad') } finally { setProgresso(null); recarregar() }
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Catálogo" className="min-w-56 flex-1 sm:max-w-sm">
          <Select value={catalogo} onChange={(e) => setCatalogo(e.target.value)}>
            <option value="">Todos os catálogos</option>
            {(cats.data ?? []).map((c) => <option key={c.id} value={c.id}>{c.garimpo_prospect?.nome ?? 'Sem fornecedor'} · {c.nome_original ?? dataBR(c.recebido_em)}</option>)}
          </Select>
        </Field>
        <Field label="Buscar" className="min-w-40 flex-1 sm:max-w-xs"><Input value={busca} onChange={(e) => setBusca(e.target.value)} placeholder="Produto, REF ou fornecedor" /></Field>
        <label className="flex h-10 items-center gap-2 text-sm"><input type="checkbox" checked={soMeta} onChange={(e) => setSoMeta(e.target.checked)} /> Só acima de {percent(meta)}</label>
        {podeEditar && <Button className="ml-auto" onClick={cotarTudo} disabled={!!progresso || !linhas.length}><RefreshCw size={16} className={progresso ? 'animate-spin' : ''} /> Cotar no ML</Button>}
      </div>
      {progresso && <p className="text-sm text-muted">{progresso}</p>}

      <Panel>
        <div className="grid grid-cols-2 divide-line sm:grid-cols-4 sm:divide-x">
          <Stat label="Itens" value={linhas.length} />
          <Stat label="Cotados" value={cotados.length} />
          <Stat label={`Acima de ${percent(meta)}`} value={acima.length} tone={acima.length ? 'good' : undefined} />
          <Stat label="Melhor margem" value={cotados[0]?.margem != null ? percent(cotados[0].margem) : '—'} tone={cotados[0]?.margem != null && cotados[0].margem >= meta ? 'good' : undefined} />
        </div>
      </Panel>

      <ErrorBox msg={erro} />
      <Panel>
        {carregando ? <Loading /> : !linhas.length ? (
          <Empty title="Nenhum item ainda">Envie um catálogo na aba Catálogos. Depois de lido, os itens aparecem aqui para cotar.</Empty>
        ) : !vis.length ? (
          <Empty title={soMeta ? `Nenhum item com margem acima de ${percent(meta)}` : 'Nenhum item cotado'}>
            {soMeta && cotados.length ? <>Desmarque “Só acima de {percent(meta)}” para ver a margem de todos e quanto de desconto seria preciso pedir.</> : 'Clique em Cotar no ML.'}
          </Empty>
        ) : (
          <Table head={<tr><th>Produto</th><th className="text-right">Custo</th><th className="text-right">Preço no ML</th><th className="text-right">Lucro</th><th className="text-right">Margem</th><th className="text-right">Para {percent(meta)}</th></tr>}>
            {vis.slice(0, 500).map((l) => {
              const fraco = l.score != null && l.score < Number(config.score_minimo)
              const m = Number(l.margem)
              return (
                <tr key={l.item_id}>
                  <td>
                    <div className="font-medium">{l.nome}</div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-muted">
                      {l.ref && <span>REF {l.ref}</span>}
                      {l.fornecedor_nome && <span>· {l.fornecedor_nome}</span>}
                      {l.formato && l.formato !== 'unidade' && <Badge tone="led">{l.formato}</Badge>}
                      {l.esgotado && <Badge tone="bad">esgotado</Badge>}
                      {fraco && <span title={l.anuncio_titulo ?? ''}><Badge tone="warn">anúncio parecido, confira</Badge></span>}
                    </div>
                  </td>
                  <td className="num text-right">{money(l.custo)}{l.pacote > 1 && <div className="text-xs text-muted">pct {l.pacote}: {money(l.preco_catalogo)}</div>}</td>
                  <td className="num text-right">
                    {l.anuncio_link ? <a href={l.anuncio_link} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 hover:underline">{money(l.preco_ml)}<ExternalLink size={12} /></a> : money(l.preco_ml)}
                    {l.n_anuncios != null && <div className="text-xs text-muted">{l.n_anuncios} anúncios</div>}
                  </td>
                  <td className={`num text-right ${Number(l.lucro) < 0 ? 'text-bad' : ''}`}>{money(l.lucro)}</td>
                  <td className="text-right"><Badge tone={m >= meta ? 'good' : m >= 0 ? 'warn' : 'bad'}>{percent(m)}</Badge></td>
                  <td className="num text-right">
                    {m >= meta ? <span className="text-good">ok</span> : Number(l.custo_max_alvo) <= 0 ? <span className="text-muted">inviável</span> : (
                      <><div>custo até {money(l.custo_max_alvo)}</div><div className="text-xs text-muted">desconto de {percent(l.desconto_necessario)}</div></>
                    )}
                  </td>
                </tr>
              )
            })}
          </Table>
        )}
      </Panel>
      <p className="text-xs text-muted">
        A margem usa as taxas do canal Mercado Livre e o imposto cadastrados em <Link to="/config" className="underline">Configurações</Link>.
        Preço no ML = mediana dos anúncios novos parecidos.
      </p>
    </div>
  )
}

/* ====================================================================== */
/* Catálogos                                                              */
/* ====================================================================== */
function Catalogos({ verItens }: { verItens: (id: string) => void }) {
  const toast = useToast()
  const confirmar = useConfirm()
  const { podeEditar, empresa } = useAuth()
  const { data, carregando, erro, recarregar } = useLoad<Catalogo[]>(() => supabase.from('garimpo_catalogo').select('*, garimpo_prospect(nome)').order('recebido_em', { ascending: false }), [])
  const prospects = useLoad<Pick<Prospect, 'id' | 'nome'>[]>(() => supabase.from('garimpo_prospect').select('id, nome').neq('status', 'descartado').order('nome'), [])
  const [aberto, setAberto] = useState(false)
  const [arquivo, setArquivo] = useState<File | null>(null)
  const [prospect, setProspect] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const input = useRef<HTMLInputElement>(null)

  async function enviar() {
    setErr(null)
    if (!arquivo) return setErr('Escolha o arquivo do catálogo.')
    const ext = arquivo.name.split('.').pop()?.toLowerCase() ?? ''
    if (!TIPOS_CATALOGO[ext]) return setErr('Use PDF, planilha (XLSX) ou CSV.')
    if (arquivo.size > 50 * 1024 * 1024) return setErr('Arquivo maior que 50 MB.')
    const buf = await arquivo.arrayBuffer()
    const hash = await sha256(buf)
    const { data: existe } = await supabase.from('garimpo_catalogo').select('id').eq('sha256', hash).maybeSingle()
    if (existe) return setErr('Este arquivo já foi enviado antes.')
    const caminho = `${empresa!.id}/${prospect || 'sem_fornecedor'}/${new Date().toISOString().replace(/\D/g, '').slice(0, 14)}_${slug(arquivo.name.replace(/\.[^.]+$/, ''))}.${ext}`
    const up = await supabase.storage.from('garimpo-catalogos').upload(caminho, buf, { contentType: TIPOS_CATALOGO[ext] })
    if (up.error) return setErr(erroMsg(up.error))
    const { error } = await supabase.from('garimpo_catalogo').insert({ arquivo_path: caminho, nome_original: arquivo.name, sha256: hash, origem: 'upload', prospect_id: prospect || null })
    if (error) { await supabase.storage.from('garimpo-catalogos').remove([caminho]); return setErr(erroMsg(error)) }
    if (prospect) await supabase.from('garimpo_prospect').update({ status: 'catalogo_recebido' }).eq('id', prospect).in('status', ['novo', 'contatado', 'respondeu'])
    toast('Catálogo enviado. Ele entra na fila de leitura.')
    setAberto(false); setArquivo(null); setProspect(''); recarregar()
  }

  async function abrir(c: Catalogo) {
    const janela = window.open('', '_blank')
    const { data: url, error } = await supabase.storage.from('garimpo-catalogos').createSignedUrl(c.arquivo_path, 120)
    if (error || !url) { janela?.close(); return toast(erroMsg(error), 'bad') }
    if (janela) janela.location.assign(url.signedUrl); else window.location.assign(url.signedUrl)
  }

  async function excluir(c: Catalogo) {
    if (!(await confirmar({ titulo: 'Excluir catálogo?', mensagem: 'O arquivo, os itens lidos e as cotações dele serão apagados.' }))) return
    const { error } = await supabase.from('garimpo_catalogo').delete().eq('id', c.id)
    if (error) return toast(erroMsg(error), 'bad')
    await supabase.storage.from('garimpo-catalogos').remove([c.arquivo_path])
    toast('Catálogo excluído.'); recarregar()
  }

  const pendentes = (data ?? []).filter((c) => c.status === 'pendente' || c.status === 'lendo').length
  return (
    <div className="flex flex-col gap-4">
      {pendentes > 0 && (
        <p className="rounded-box bg-line/50 px-3 py-2 text-sm text-muted">
          {pendentes === 1 ? '1 catálogo está' : `${pendentes} catálogos estão`} na fila de leitura. O robô manda para o Claude ler na próxima passada
          (a cada 10 minutos) e os itens aparecem aqui em alguns minutos.
        </p>
      )}
      <ErrorBox msg={erro} />
      <Panel title="Catálogos recebidos" actions={podeEditar && <Button size="sm" variant="primary" onClick={() => { setErr(null); setAberto(true) }}><FileUp size={16} /> Enviar catálogo</Button>}>
        {carregando ? <Loading /> : !data?.length ? (
          <Empty title="Nenhum catálogo ainda">O robô baixa os catálogos publicados nos sites e os que chegam no e-mail. Você também pode enviar um PDF ou planilha.</Empty>
        ) : (
          <Table head={<tr><th>Arquivo</th><th>Fornecedor</th><th>Situação</th><th className="text-right">Itens</th><th>Recebido</th><th /></tr>}>
            {data.map((c) => (
              <tr key={c.id}>
                <td><button onClick={() => abrir(c)} className="text-left font-medium hover:underline">{c.nome_original ?? c.arquivo_path.split('/').pop()}</button><div className="text-xs text-muted">{c.origem === 'site' ? <>baixado do site{c.url_origem && <> · <a href={c.url_origem} target="_blank" rel="noreferrer" className="underline">origem</a></>}</> : c.origem === 'email' ? 'veio por e-mail' : c.origem}</div></td>
                <td>{c.garimpo_prospect?.nome ?? <span className="text-muted">—</span>}</td>
                <td>
                  {c.status === 'lido' ? <Badge tone="good">lido</Badge> : c.status === 'erro' ? <span title={c.erro ?? ''}><Badge tone="bad">erro na leitura</Badge></span> : c.status === 'lendo' ? <Badge tone="led">lendo</Badge> : <Badge>na fila</Badge>}
                </td>
                <td className="num text-right">{c.total_itens ?? '—'}</td>
                <td className="whitespace-nowrap">{dataBR(c.recebido_em)}</td>
                <td className="whitespace-nowrap text-right">
                  {c.status === 'lido' && <Button size="sm" variant="ghost" onClick={() => verItens(c.id)}>Ver itens</Button>}
                  {podeEditar && <Button size="sm" variant="ghost" className="text-bad hover:text-bad" onClick={() => excluir(c)} aria-label="Excluir"><X size={16} /></Button>}
                </td>
              </tr>
            ))}
          </Table>
        )}
      </Panel>

      <Modal open={aberto} onClose={() => setAberto(false)} title="Enviar catálogo"
        footer={<><Button onClick={() => setAberto(false)}>Cancelar</Button><Button variant="primary" onClick={enviar}>Enviar</Button></>}>
        <div className="flex flex-col gap-4">
          <Field label="Arquivo" hint="PDF, XLSX ou CSV, até 50 MB.">
            <input ref={input} type="file" accept=".pdf,.xlsx,.xlsm,.csv" onChange={(e) => setArquivo(e.target.files?.[0] ?? null)} className="text-sm" />
          </Field>
          <Field label="Fornecedor" hint="Opcional. Cadastre na aba Fornecedores se ainda não existir.">
            <Select value={prospect} onChange={(e) => setProspect(e.target.value)}>
              <option value="">Sem fornecedor</option>
              {(prospects.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.nome}</option>)}
            </Select>
          </Field>
          <ErrorBox msg={err} />
        </div>
      </Modal>
    </div>
  )
}

/* ====================================================================== */
/* Fornecedores (prospects)                                               */
/* ====================================================================== */
type FormProspect = { id?: string; nome: string; site: string; emails: string; whatsapps: string; nicho: string; status: StatusProspect; pedido_minimo: string; notas: string }
const novoForm = (): FormProspect => ({ nome: '', site: '', emails: '', whatsapps: '', nicho: '', status: 'novo', pedido_minimo: '', notas: '' })
const agoraISO = () => new Date().toISOString()
const lista = (s: string) => s.split(/[,;\n]/).map((x) => x.trim()).filter(Boolean)

function Fornecedores({ config, verMensagens }: { config: GarimpoConfig; verMensagens: () => void }) {
  const toast = useToast()
  const confirmar = useConfirm()
  const { podeEditar, empresa } = useAuth()
  const [status, setStatus] = useState<StatusProspect | 'ativos' | ''>('ativos')
  const [busca, setBusca] = useState('')
  const { data, carregando, erro, recarregar } = useLoad<Prospect[]>(() => supabase.from('garimpo_prospect').select('*').order('pontuacao', { ascending: false }).order('nome'), [])
  const [ed, setEd] = useState<FormProspect | null>(null)
  const [err, setErr] = useState<string | null>(null)

  const termo = busca.trim().toLowerCase()
  const vis = (data ?? []).filter((p) =>
    (status === '' || (status === 'ativos' ? p.status !== 'descartado' : p.status === status)) &&
    (!termo || `${p.nome} ${p.dominio ?? ''} ${p.emails.join(' ')} ${p.nicho ?? ''}`.toLowerCase().includes(termo)))

  const abrir = (p: Prospect) => setEd({ id: p.id, nome: p.nome, site: p.site ?? '', emails: p.emails.join(', '), whatsapps: p.whatsapps.map(mascaraTel).join(', '), nicho: p.nicho ?? '', status: p.status, pedido_minimo: p.pedido_minimo ?? '', notas: p.notas ?? '' })

  async function salvar() {
    setErr(null)
    if (!ed?.nome.trim()) return setErr('Informe o nome.')
    const emails = lista(ed.emails).map((e) => e.toLowerCase())
    const ruim = emails.find((e) => !emailValido(e))
    if (ruim) return setErr(`E-mail inválido: ${ruim}`)
    const whats = lista(ed.whatsapps)
    const ruimW = whats.find((w) => !telValido(w.replace(/^\+?55/, '')))
    if (ruimW) return setErr(`WhatsApp incompleto: ${ruimW} (informe DDD + número).`)
    const linha = {
      nome: ed.nome.trim(), site: ed.site.trim() || null, dominio: ed.site.trim() ? dominioDe(ed.site.trim()) : null,
      emails, whatsapps: whats.map(numeroWhats), nicho: ed.nicho.trim() || null, status: ed.status,
      pedido_minimo: ed.pedido_minimo.trim() || null, notas: ed.notas.trim() || null,
    }
    const { error } = ed.id
      ? await supabase.from('garimpo_prospect').update(linha).eq('id', ed.id)
      : await supabase.from('garimpo_prospect').insert({ ...linha, fonte: 'manual', pontuacao: 10 })
    if (error) return setErr(error.message.includes('duplicate') ? 'Já existe um fornecedor com esse site.' : erroMsg(error))
    toast(ed.id ? 'Fornecedor salvo.' : 'Fornecedor cadastrado.'); setEd(null); recarregar()
  }

  async function pedirCatalogo(p: Prospect) {
    const ident = identidade(config, empresa?.nome ?? '')
    const falta = faltaIdentidade(ident)
    if (falta.length) return toast(`Preencha ${falta.join(', ')} na aba Ajustes antes de pedir catálogo.`, 'bad')
    const linhas = [
      ...(p.emails[0] ? [{ prospect_id: p.id, canal: 'email', tipo: 'pedido', destino: p.emails[0], assunto: assuntoEmail(ident), corpo: corpoEmail(ident, p.nome) }] : []),
      ...(p.whatsapps[0] ? [{ prospect_id: p.id, canal: 'whatsapp', tipo: 'pedido', destino: p.whatsapps[0], assunto: null, corpo: corpoWhats(ident) }] : []),
    ]
    if (!linhas.length) return toast('Este fornecedor não tem e-mail nem WhatsApp cadastrado.', 'bad')
    const { data: criadas, error } = await supabase.from('garimpo_mensagem').upsert(linhas, { onConflict: 'prospect_id,canal,destino,tipo', ignoreDuplicates: true }).select('id')
    if (error) return toast(erroMsg(error), 'bad')
    if (!criadas?.length) return toast('O pedido para este fornecedor já está na aba Mensagens.')
    toast(`${criadas.length === 1 ? 'Mensagem criada' : 'Mensagens criadas'}. Revise e envie na aba Mensagens.`)
    setEd(null); verMensagens()
  }

  async function excluir() {
    if (!ed?.id || !(await confirmar({ titulo: 'Excluir fornecedor?', mensagem: 'As mensagens dele também serão apagadas. Os catálogos ficam, sem fornecedor.' }))) return
    const { error } = await supabase.from('garimpo_prospect').delete().eq('id', ed.id)
    if (error) return setErr(erroMsg(error))
    toast('Fornecedor excluído.'); setEd(null); recarregar()
  }

  const atual = ed?.id ? data?.find((p) => p.id === ed.id) : undefined
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Buscar" className="min-w-40 flex-1 sm:max-w-xs"><Input value={busca} onChange={(e) => setBusca(e.target.value)} placeholder="Nome, site, e-mail ou nicho" /></Field>
        <Field label="Situação" className="w-48">
          <Select value={status} onChange={(e) => setStatus(e.target.value as typeof status)}>
            <option value="ativos">Todos menos descartados</option>
            <option value="">Todos</option>
            {(Object.keys(STATUS_PROSPECT) as StatusProspect[]).map((s) => <option key={s} value={s}>{STATUS_PROSPECT[s].nome}</option>)}
          </Select>
        </Field>
        {podeEditar && <Button className="ml-auto" variant="primary" onClick={() => { setErr(null); setEd(novoForm()) }}><Plus size={16} /> Novo fornecedor</Button>}
      </div>
      <ErrorBox msg={erro} />
      <Panel>
        {carregando ? <Loading /> : !vis.length ? (
          <Empty title={data?.length ? 'Nenhum fornecedor neste filtro' : 'Nenhum fornecedor ainda'}>
            Com o piloto automático ligado, o robô busca fornecedores na web todo dia. Você também pode cadastrar os que conhece (indicação, feira, Instagram).
          </Empty>
        ) : (
          <Table head={<tr><th>Fornecedor</th><th>Contato</th><th>Situação</th><th className="text-right">Pontos</th></tr>}>
            {vis.map((p) => (
              <tr key={p.id} onClick={() => { setErr(null); abrir(p) }} className="cursor-pointer hover:bg-line/30">
                <td>
                  <div className="font-medium">{p.nome}</div>
                  <div className="text-xs text-muted">{[p.dominio, p.nicho].filter(Boolean).join(' · ')}</div>
                </td>
                <td className="text-xs">
                  {p.emails[0] && <div>{p.emails[0]}{p.emails.length > 1 && <span className="text-muted"> +{p.emails.length - 1}</span>}</div>}
                  {p.whatsapps[0] && <div>{mascaraTel(p.whatsapps[0])}{p.whatsapps.length > 1 && <span className="text-muted"> +{p.whatsapps.length - 1}</span>}</div>}
                  {!p.emails.length && !p.whatsapps.length && <span className="text-muted">sem contato</span>}
                </td>
                <td><Badge tone={STATUS_PROSPECT[p.status].tom}>{STATUS_PROSPECT[p.status].nome}</Badge></td>
                <td className="num text-right">{Number(p.pontuacao).toFixed(1)}</td>
              </tr>
            ))}
          </Table>
        )}
      </Panel>

      <Modal open={!!ed} onClose={() => setEd(null)} title={ed?.id ? ed.nome || 'Fornecedor' : 'Novo fornecedor'} wide
        footer={ed && <>
          {ed.id && podeEditar && <BotaoExcluir onClick={excluir} />}
          {atual && podeEditar && <Button onClick={() => pedirCatalogo(atual)}><Mail size={16} /> Pedir catálogo</Button>}
          <Button onClick={() => setEd(null)}>{podeEditar ? 'Cancelar' : 'Fechar'}</Button>
          {podeEditar && <Button variant="primary" onClick={salvar}>Salvar</Button>}
        </>}>
        {ed && (
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Nome"><Input value={ed.nome} onChange={(e) => setEd({ ...ed, nome: e.target.value })} /></Field>
            <Field label="Site"><Input value={ed.site} onChange={(e) => setEd({ ...ed, site: e.target.value })} placeholder="www.fornecedor.com.br" /></Field>
            <Field label="E-mails" hint="Separe por vírgula. O primeiro recebe o pedido."><Input value={ed.emails} onChange={(e) => setEd({ ...ed, emails: e.target.value })} /></Field>
            <Field label="WhatsApp" hint="Com DDD. Separe por vírgula."><Input value={ed.whatsapps} onChange={(e) => setEd({ ...ed, whatsapps: e.target.value })} inputMode="tel" /></Field>
            <Field label="Nicho"><Input value={ed.nicho} onChange={(e) => setEd({ ...ed, nicho: e.target.value })} placeholder="pelúcias, brinquedos…" /></Field>
            <Field label="Situação">
              <Select value={ed.status} onChange={(e) => setEd({ ...ed, status: e.target.value as StatusProspect })}>
                {(Object.keys(STATUS_PROSPECT) as StatusProspect[]).map((s) => <option key={s} value={s}>{STATUS_PROSPECT[s].nome}</option>)}
              </Select>
            </Field>
            <Field label="Pedido mínimo e condições" className="sm:col-span-2"><Input value={ed.pedido_minimo} onChange={(e) => setEd({ ...ed, pedido_minimo: e.target.value })} placeholder="Ex.: R$ 1.500, boleto 28 dias, frete FOB" /></Field>
            <Field label="Anotações" className="sm:col-span-2"><Textarea value={ed.notas} onChange={(e) => setEd({ ...ed, notas: e.target.value })} rows={4} /></Field>
            {atual?.site && <a href={atual.site} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-sm text-muted hover:text-ink sm:col-span-2">Abrir site <ExternalLink size={13} /></a>}
            <div className="sm:col-span-2"><ErrorBox msg={err} /></div>
          </div>
        )}
      </Modal>
    </div>
  )
}

/* ====================================================================== */
/* Mensagens (fila de aprovação)                                          */
/* ====================================================================== */
const STATUS_MSG: Record<StatusMensagem, { nome: string; tom: 'neutral' | 'good' | 'bad' | 'warn' | 'led' }> = {
  pendente: { nome: 'Para revisar', tom: 'warn' },
  aprovado: { nome: 'Na fila de envio', tom: 'led' },
  enviado: { nome: 'Enviada', tom: 'good' },
  respondido: { nome: 'Respondida', tom: 'good' },
  falhou: { nome: 'Falhou', tom: 'bad' },
  cancelado: { nome: 'Cancelada', tom: 'neutral' },
}

function Mensagens() {
  const toast = useToast()
  const { podeEditar } = useAuth()
  const [filtro, setFiltro] = useState<StatusMensagem | ''>('pendente')
  const { data, carregando, erro, recarregar } = useLoad<Mensagem[]>(() => {
    let q = supabase.from('garimpo_mensagem').select('*, garimpo_prospect(nome, site)').order('created_at', { ascending: false }).limit(300)
    if (filtro) q = q.eq('status', filtro)
    return q
  }, [filtro])
  const [ed, setEd] = useState<Mensagem | null>(null)

  async function mudar(m: Mensagem, status: StatusMensagem, extra: Record<string, unknown> = {}) {
    const { error } = await supabase.from('garimpo_mensagem').update({ status, ...extra }).eq('id', m.id)
    if (error) { toast(erroMsg(error), 'bad'); return false }
    if (status === 'enviado') await supabase.from('garimpo_prospect').update({ status: 'contatado' }).eq('id', m.prospect_id).eq('status', 'novo')
    return true
  }
  async function salvarTexto(m: Mensagem) {
    const { error } = await supabase.from('garimpo_mensagem').update({ assunto: m.assunto, corpo: m.corpo }).eq('id', m.id)
    if (error) return toast(erroMsg(error), 'bad')
    return true
  }
  /** Abre o WhatsApp/e-mail do próprio aparelho com o texto pronto e marca como enviada. */
  async function enviarManual(m: Mensagem) {
    const url = m.canal === 'whatsapp' ? linkWhats(m.destino, m.corpo)
      : `mailto:${m.destino}?subject=${encodeURIComponent(m.assunto ?? '')}&body=${encodeURIComponent(m.corpo)}`
    if (m.canal === 'whatsapp') window.open(url, '_blank'); else window.location.assign(url)
    if (ed && !(await salvarTexto(m))) return
    if (await mudar(m, 'enviado', { enviado_em: agoraISO(), erro: 'envio manual' })) { setEd(null); recarregar() }
  }
  async function aprovar(m: Mensagem) {
    if (ed && !(await salvarTexto(m))) return
    if (await mudar(m, 'aprovado')) { toast('Aprovada. Sai pelo seu Gmail em até 10 minutos.'); setEd(null); recarregar() }
  }
  async function cancelar(m: Mensagem) {
    if (await mudar(m, 'cancelado')) { setEd(null); recarregar() }
  }
  async function aprovarEmails() {
    const ids = (data ?? []).filter((m) => m.status === 'pendente' && m.canal === 'email').map((m) => m.id)
    const { error } = await supabase.from('garimpo_mensagem').update({ status: 'aprovado' }).in('id', ids).eq('status', 'pendente')
    if (error) return toast(erroMsg(error), 'bad')
    toast(`${ids.length} e-mails aprovados.`); recarregar()
  }

  const emailsPendentes = (data ?? []).filter((m) => m.status === 'pendente' && m.canal === 'email').length
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Mostrar" className="w-52">
          <Select value={filtro} onChange={(e) => setFiltro(e.target.value as typeof filtro)}>
            <option value="">Todas</option>
            {(Object.keys(STATUS_MSG) as StatusMensagem[]).map((s) => <option key={s} value={s}>{STATUS_MSG[s].nome}</option>)}
          </Select>
        </Field>
        {podeEditar && emailsPendentes > 1 && <Button className="ml-auto" onClick={aprovarEmails}><Check size={16} /> Aprovar os {emailsPendentes} e-mails</Button>}
      </div>
      <ErrorBox msg={erro} />
      <Panel>
        {carregando ? <Loading /> : !data?.length ? (
          <Empty title={filtro === 'pendente' ? 'Nada para revisar' : 'Nenhuma mensagem'}>
            Use “Pedir catálogo” num fornecedor para criar o pedido. Nada é enviado sem passar por aqui.
          </Empty>
        ) : (
          <ul className="divide-y divide-line">
            {data.map((m) => (
              <li key={m.id} className="flex flex-wrap items-start gap-3 px-4 py-3">
                <span className="mt-0.5 text-muted">{m.canal === 'email' ? <Mail size={18} /> : <MessageCircle size={18} />}</span>
                <button className="min-w-0 flex-1 text-left" onClick={() => setEd({ ...m })}>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium">{m.garimpo_prospect?.nome ?? 'Fornecedor'}</span>
                    <Badge tone={STATUS_MSG[m.status].tom}>{STATUS_MSG[m.status].nome}</Badge>
                    {m.tipo === 'lembrete' && <Badge>lembrete</Badge>}
                  </div>
                  <div className="truncate text-sm text-muted">{m.canal === 'whatsapp' ? mascaraTel(m.destino) : m.destino} · {m.assunto ?? m.corpo.slice(0, 90)}</div>
                  {m.status === 'falhou' && m.erro && <div className="text-xs text-bad">{m.erro}</div>}
                  {m.enviado_em && <div className="text-xs text-muted">enviada em {dataHoraBR(m.enviado_em)}</div>}
                </button>
                {podeEditar && m.status === 'pendente' && (
                  <div className="flex gap-1">
                    <Button size="sm" variant="primary" onClick={() => (m.canal === 'whatsapp' ? enviarManual(m) : aprovar(m))}>
                      {m.canal === 'whatsapp' ? <><MessageCircle size={15} /> Abrir no WhatsApp</> : <><Check size={15} /> Aprovar</>}
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => cancelar(m)} aria-label="Cancelar"><X size={16} /></Button>
                  </div>
                )}
                {podeEditar && m.status === 'falhou' && <Button size="sm" onClick={async () => { if (await mudar(m, 'pendente', { erro: null })) recarregar() }}>Revisar de novo</Button>}
              </li>
            ))}
          </ul>
        )}
      </Panel>
      <p className="text-xs text-muted">
        E-mails aprovados saem pelo seu Gmail, com intervalo entre um e outro. Os de WhatsApp ficam aqui: peça ao Claude para mandar pelo seu WhatsApp Web, ou toque em “Abrir no WhatsApp”.
      </p>

      <Modal open={!!ed} onClose={() => setEd(null)} title={ed?.garimpo_prospect?.nome ?? 'Mensagem'} wide
        footer={ed && <>
          {podeEditar && ed.status === 'pendente' && <BotaoExcluir onClick={() => cancelar(ed)}>Cancelar mensagem</BotaoExcluir>}
          <Button onClick={() => setEd(null)}>Fechar</Button>
          {podeEditar && ed.status === 'pendente' && <>
            <Button onClick={() => enviarManual(ed)}>{ed.canal === 'whatsapp' ? <><MessageCircle size={15} /> Abrir no WhatsApp</> : <><Mail size={15} /> Abrir no meu e-mail</>}</Button>
            {ed.canal === 'email' && <Button variant="primary" onClick={() => aprovar(ed)}><Check size={15} /> Aprovar envio</Button>}
          </>}
        </>}>
        {ed && (
          <div className="flex flex-col gap-4">
            <p className="text-sm text-muted">Para: {ed.canal === 'whatsapp' ? mascaraTel(ed.destino) : ed.destino}</p>
            {ed.canal === 'email' && <Field label="Assunto"><Input value={ed.assunto ?? ''} disabled={ed.status !== 'pendente' || !podeEditar} onChange={(e) => setEd({ ...ed, assunto: e.target.value })} /></Field>}
            <Field label="Texto"><Textarea value={ed.corpo} rows={ed.canal === 'email' ? 16 : 6} disabled={ed.status !== 'pendente' || !podeEditar} onChange={(e) => setEd({ ...ed, corpo: e.target.value })} /></Field>
          </div>
        )}
      </Modal>
    </div>
  )
}

/* ====================================================================== */
/* Ajustes                                                                */
/* ====================================================================== */
function Ajustes({ config, carregando, recarregar }: { config: GarimpoConfig; carregando: boolean; recarregar: () => void }) {
  const toast = useToast()
  const { podeEditar } = useAuth()
  const taxas = useLoad<TaxaVigente[]>(() => supabase.from('vw_canal_taxa_vigente').select('*').ilike('canal_nome', 'mercado livre%').order('perfil'), [])
  const inicial = useMemo(() => ({
    razao_social: config.razao_social ?? '', nome_fantasia: config.nome_fantasia ?? '', cnpj: config.cnpj ?? '',
    contato_nome: config.contato_nome ?? '', contato_email: config.contato_email ?? '', contato_whatsapp: config.contato_whatsapp ?? '',
    cidade: config.cidade ?? '', canais_venda: config.canais_venda ?? '',
    margem: String(Number(config.margem_alvo) * 100).replace('.', ','), score: String(config.score_minimo), dias: String(config.dias_validade_cotacao),
    piloto: !!config.piloto_automatico, envio: !!config.envio_automatico, limite: String(config.limite_envios_dia),
    buscas: String(config.buscas_por_dia), lembrete: String(config.lembrete_dias), pontos: String(config.pontuacao_minima).replace('.', ','),
  }), [config])
  const [f, setF] = useState(inicial)
  const [err, setErr] = useState<string | null>(null)
  const [base, setBase] = useState(inicial)
  if (base !== inicial) { setBase(inicial); setF(inicial) }
  type Texto = { [K in keyof typeof f]: (typeof f)[K] extends string ? K : never }[keyof typeof f]
  const campo = (k: Texto) => ({ value: f[k], disabled: !podeEditar, onChange: (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value }) })
  const inteiro = (v: string, min: number, max: number) => Math.min(max, Math.max(min, Math.round(parseNum(v))))

  async function salvar() {
    setErr(null)
    const margem = parseNum(f.margem) / 100
    if (margem <= 0 || margem >= 0.9) return setErr('Margem alvo entre 1% e 90%.')
    if (f.contato_email && !emailValido(f.contato_email)) return setErr('E-mail inválido.')
    if (f.piloto && (!f.contato_nome.trim() || !f.cnpj.trim() || !f.cidade.trim())) return setErr('Para o piloto pedir catálogos, preencha seu nome, CNPJ e cidade.')
    const { error } = await supabase.from('garimpo_config').upsert({
      razao_social: f.razao_social.trim() || null, nome_fantasia: f.nome_fantasia.trim() || null, cnpj: f.cnpj.trim() || null,
      contato_nome: f.contato_nome.trim() || null, contato_email: f.contato_email.trim().toLowerCase() || null,
      contato_whatsapp: f.contato_whatsapp.trim() || null, cidade: f.cidade.trim() || null, canais_venda: f.canais_venda.trim() || null,
      margem_alvo: margem, score_minimo: Math.min(100, Math.max(0, parseNum(f.score))), dias_validade_cotacao: inteiro(f.dias, 1, 90),
      piloto_automatico: f.piloto, envio_automatico: f.envio, limite_envios_dia: inteiro(f.limite, 0, 200),
      buscas_por_dia: inteiro(f.buscas, 0, 50), lembrete_dias: inteiro(f.lembrete, 0, 60), pontuacao_minima: Math.max(0, parseNum(f.pontos)),
    }, { onConflict: 'empresa_id' })
    if (error) return setErr(erroMsg(error))
    toast('Ajustes salvos.'); recarregar()
  }

  if (carregando) return <Loading />
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Panel title="Quem assina os pedidos de catálogo" className="order-2 lg:order-1">
        <div className="grid gap-4 p-4 sm:grid-cols-2">
          <Field label="Razão social"><Input {...campo('razao_social')} /></Field>
          <Field label="Nome fantasia"><Input {...campo('nome_fantasia')} placeholder="Se vazio, usa o nome da empresa" /></Field>
          <Field label="CNPJ"><Input {...campo('cnpj')} inputMode="numeric" /></Field>
          <Field label="Seu nome"><Input {...campo('contato_nome')} /></Field>
          <Field label="E-mail de compras"><Input {...campo('contato_email')} type="email" /></Field>
          <Field label="WhatsApp"><Input {...campo('contato_whatsapp')} inputMode="tel" /></Field>
          <Field label="Cidade - UF"><Input {...campo('cidade')} placeholder="Caxias do Sul - RS" /></Field>
          <Field label="Onde vende"><Input {...campo('canais_venda')} placeholder="Mercado Livre e Shopee" /></Field>
        </div>
      </Panel>
      <div className="order-1 flex flex-col gap-4 lg:order-2">
        <Panel title="Piloto automático">
          <div className="flex flex-col gap-4 p-4">
            <label className="flex items-start gap-2.5 text-sm"><input type="checkbox" className="mt-0.5" checked={f.piloto} disabled={!podeEditar} onChange={(e) => setF({ ...f, piloto: e.target.checked })} />
              <span><b>Ligado</b><br /><span className="text-muted">A cada 10 minutos, das 7h às 22h, o robô busca fornecedores na web, baixa os catálogos publicados nos sites, pede aos outros, lê o seu Gmail, lê os catálogos com o Claude e cota no ML.</span></span></label>
            <label className="flex items-start gap-2.5 text-sm"><input type="checkbox" className="mt-0.5" checked={f.envio} disabled={!podeEditar || !f.piloto} onChange={(e) => setF({ ...f, envio: e.target.checked })} />
              <span><b>Enviar e-mails sozinho</b><br /><span className="text-muted">Desligado, os pedidos e lembretes por e-mail esperam sua aprovação na aba Mensagens. Os de WhatsApp sempre ficam na fila.</span></span></label>
            <div className="grid gap-4 sm:grid-cols-4">
              <Field label="Envios por dia"><NumInput value={f.limite} disabled={!podeEditar} onChange={(v) => setF({ ...f, limite: v })} /></Field>
              <Field label="Buscas por dia"><NumInput value={f.buscas} disabled={!podeEditar} onChange={(v) => setF({ ...f, buscas: v })} /></Field>
              <Field label="Lembrete após (dias)" hint="0 = sem lembrete"><NumInput value={f.lembrete} disabled={!podeEditar} onChange={(v) => setF({ ...f, lembrete: v })} /></Field>
              <Field label="Pontos mínimos" hint="sinais de atacado no site"><NumInput value={f.pontos} disabled={!podeEditar} onChange={(v) => setF({ ...f, pontos: v })} /></Field>
            </div>
          </div>
        </Panel>
        <EmailRobo />
        <Panel title="Análise">
          <div className="grid gap-4 p-4 sm:grid-cols-3">
            <Field label="Margem alvo (%)"><NumInput value={f.margem} disabled={!podeEditar} onChange={(v) => setF({ ...f, margem: v })} /></Field>
            <Field label="Semelhança mínima" hint="0 a 100"><NumInput value={f.score} disabled={!podeEditar} onChange={(v) => setF({ ...f, score: v })} /></Field>
            <Field label="Recotar após (dias)"><NumInput value={f.dias} disabled={!podeEditar} onChange={(v) => setF({ ...f, dias: v })} /></Field>
          </div>
        </Panel>
        <Panel title="Taxas do Mercado Livre usadas na margem">
          <div className="p-4 text-sm">
            {!taxas.data?.length ? <p className="text-muted">Nenhuma taxa do Mercado Livre cadastrada. Cadastre em <Link to="/config" className="underline">Configurações</Link>.</p> : (
              <ul className="flex flex-col gap-1.5">
                {taxas.data.map((t) => (
                  <li key={t.id}><b>{t.perfil}</b>: {String(t.perc_taxa).replace('.', ',')}%
                    {t.tarifa_ate_preco ? <> + {money(t.tarifa_fixa)} abaixo de {money(t.tarifa_ate_preco)}; a partir disso frete de {money(t.frete_padrao)}</> : <> + {money(Number(t.tarifa_fixa) + Number(t.frete_padrao))} fixos (tarifa + frete)</>}
                  </li>
                ))}
              </ul>
            )}
            <p className="mt-2 text-xs text-muted">O garimpo usa o perfil Clássico, se houver. Para mudar, altere em <Link to="/config" className="underline">Configurações</Link>.</p>
          </div>
        </Panel>
        <ErrorBox msg={err} />
        {podeEditar && <Button variant="primary" className="self-end" onClick={salvar}><Pickaxe size={16} /> Salvar ajustes</Button>}
      </div>
    </div>
  )
}

/** Gmail usado pelo robô: a senha de app fica criptografada no Vault do Supabase. */
function EmailRobo() {
  const toast = useToast()
  const { isAdmin } = useAuth()
  const cfg = useLoad<{ email_usuario: string | null } | null>(() => supabase.from('garimpo_config').select('email_usuario').maybeSingle(), [])
  const ok = useLoad<boolean>(() => supabase.rpc('garimpo_email_configurado'), [])
  const [usuario, setUsuario] = useState<string | null>(null)
  const [senha, setSenha] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const atual = usuario ?? cfg.data?.email_usuario ?? ''
  async function salvar() {
    setErr(null)
    if (!emailValido(atual)) return setErr('Informe o Gmail.')
    if (!ok.data && senha.replace(/\s/g, '').length < 16) return setErr('A senha de app do Google tem 16 letras.')
    const { error } = await supabase.rpc('garimpo_salvar_email', { p_usuario: atual, p_senha: senha })
    if (error) return setErr(erroMsg(error))
    setSenha(''); toast('E-mail do robô salvo.'); cfg.recarregar(); ok.recarregar()
  }
  async function remover() {
    const { error } = await supabase.rpc('garimpo_remover_email')
    if (error) return setErr(erroMsg(error))
    setUsuario(''); toast('E-mail do robô removido.'); cfg.recarregar(); ok.recarregar()
  }
  return (
    <Panel title="E-mail do robô (Gmail)" actions={ok.data ? <Badge tone="good">configurado</Badge> : <Badge tone="warn">falta configurar</Badge>}>
      <div className="flex flex-col gap-3 p-4 text-sm">
        <p className="text-muted">
          É por ele que saem os pedidos de catálogo e é nele que o robô lê as respostas. Use uma senha de app do Google
          (Conta Google → Segurança → Verificação em duas etapas → Senhas de app), não a sua senha normal.
        </p>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Gmail"><Input type="email" value={atual} disabled={!isAdmin} onChange={(e) => setUsuario(e.target.value)} placeholder="compras@gmail.com" /></Field>
          <Field label="Senha de app" hint={ok.data ? 'Deixe em branco para manter a atual.' : undefined}>
            <Input type="password" autoComplete="new-password" value={senha} disabled={!isAdmin} onChange={(e) => setSenha(e.target.value)} placeholder={ok.data ? '••••••••••••••••' : 'abcd efgh ijkl mnop'} />
          </Field>
        </div>
        <ErrorBox msg={err} />
        {isAdmin ? (
          <div className="flex justify-end gap-2">
            {ok.data && <Button variant="ghost" className="text-bad hover:text-bad" onClick={remover}>Remover</Button>}
            <Button onClick={salvar}>Salvar e-mail</Button>
          </div>
        ) : <p className="text-xs text-muted">Só o dono da empresa altera o e-mail do robô.</p>}
      </div>
    </Panel>
  )
}
