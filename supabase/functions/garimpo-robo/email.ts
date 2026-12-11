// Gmail do lojista: envio por SMTP na porta 465 (a 587 é bloqueada nas Edge Functions) e leitura por IMAP.
import nodemailer from 'npm:nodemailer@6.9.16'
import { ImapFlow } from 'npm:imapflow@1.0.171'

export type Credencial = { usuario: string; senha: string }
const EXT = /\.(pdf|xlsx|xlsm|csv)$/i

export function transportador(c: Credencial) {
  return nodemailer.createTransport({
    host: 'smtp.gmail.com', port: 465, secure: true, auth: { user: c.usuario, pass: c.senha },
    connectionTimeout: 20000, socketTimeout: 30000,
  })
}

export async function enviarEmail(t: ReturnType<typeof transportador>, de: { nome: string; email: string }, para: string, assunto: string, corpo: string) {
  await t.sendMail({ from: { name: de.nome, address: de.email }, to: para, subject: assunto, text: corpo })
}

export type Recebido = { id: string; remetente: string; assunto: string; texto: string; anexos: { nome: string; bytes: Uint8Array }[] }

type No = { part?: string; type?: string; disposition?: string; dispositionParameters?: Record<string, string>; parameters?: Record<string, string>; size?: number; childNodes?: No[] }
function partes(no: No | undefined, out: { texto: string[]; anexos: { part: string; nome: string }[] }) {
  if (!no) return out
  if (no.childNodes?.length) { for (const c of no.childNodes) partes(c, out); return out }
  const nome = no.dispositionParameters?.filename ?? no.parameters?.name ?? ''
  if (nome && EXT.test(nome) && (no.size ?? 0) < 40 * 1024 * 1024) out.anexos.push({ part: no.part ?? '1', nome })
  else if (!nome && (no.type === 'text/plain' || no.type === 'text/html')) out.texto.push(no.part ?? '1')
  return out
}
async function lerStream(s: AsyncIterable<Uint8Array>, limite = 40 * 1024 * 1024) {
  const pedacos: Uint8Array[] = []
  let total = 0
  for await (const p of s) { pedacos.push(p); total += p.length; if (total > limite) break }
  const out = new Uint8Array(total)
  let i = 0
  for (const p of pedacos) { out.set(p.subarray(0, Math.min(p.length, total - i)), i); i += p.length }
  return out
}

/** Mensagens dos últimos `dias` dias que ainda não foram processadas (até `max`). */
export async function lerCaixa(c: Credencial, dias: number, jaLidos: (ids: string[]) => Promise<Set<string>>, max = 20, deadline = Infinity): Promise<Recebido[]> {
  const imap = new ImapFlow({ host: 'imap.gmail.com', port: 993, secure: true, auth: { user: c.usuario, pass: c.senha }, logger: false })
  await imap.connect()
  const out: Recebido[] = []
  const lock = await imap.getMailboxLock('INBOX')
  try {
    const desde = new Date(Date.now() - dias * 864e5)
    const lista: { uid: number; id: string; remetente: string; assunto: string; estrutura: No }[] = []
    for await (const m of imap.fetch({ since: desde }, { uid: true, envelope: true, bodyStructure: true })) {
      const env = (m as any).envelope ?? {}
      lista.push({ uid: (m as any).uid, id: env.messageId ?? `${env.from?.[0]?.address}-${env.date}`, remetente: (env.from?.[0]?.address ?? '').toLowerCase(), assunto: env.subject ?? '', estrutura: (m as any).bodyStructure })
    }
    const lidos = await jaLidos(lista.map((m) => m.id))
    for (const m of lista.filter((x) => !lidos.has(x.id)).slice(0, max)) {
      if (Date.now() > deadline) break
      const p = partes(m.estrutura, { texto: [], anexos: [] })
      let texto = ''
      for (const part of p.texto.slice(0, 2)) {
        const d = await imap.download(String(m.uid), part, { uid: true })
        texto += new TextDecoder().decode(await lerStream(d.content, 300_000)) + '\n'
      }
      const anexos = []
      for (const a of p.anexos.slice(0, 4)) {
        const d = await imap.download(String(m.uid), a.part, { uid: true })
        anexos.push({ nome: a.nome, bytes: await lerStream(d.content) })
      }
      out.push({ id: m.id, remetente: m.remetente, assunto: m.assunto, texto, anexos })
    }
  } finally {
    lock.release()
    await imap.logout().catch(() => {})
  }
  return out
}
