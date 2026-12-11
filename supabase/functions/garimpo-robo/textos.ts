// Textos dos pedidos de catálogo (iguais aos da tela, src/lib/garimpo.ts, e do worker Python).
export type Ident = Record<'razao_social' | 'nome_fantasia' | 'cnpj' | 'contato_nome' | 'email' | 'whatsapp' | 'cidade' | 'canais_venda', string>

export function identidade(c: Record<string, any> | null, nomeEmpresa: string): Ident {
  const fantasia = c?.nome_fantasia || nomeEmpresa
  return {
    razao_social: c?.razao_social || fantasia, nome_fantasia: fantasia, cnpj: c?.cnpj ?? '',
    contato_nome: c?.contato_nome ?? '', email: c?.contato_email || c?.email_usuario || '', whatsapp: c?.contato_whatsapp ?? '',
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
export const assuntoLembrete = (i: Ident) => `Re: Cadastro de lojista e pedido de catálogo - ${i.nome_fantasia}`
export const corpoLembrete = (i: Ident, fornecedor: string) => `Olá, equipe ${fornecedor}!

Escrevi há alguns dias pedindo o catálogo e as condições para lojistas e queria saber se conseguem me enviar.
Somos a ${i.razao_social} (CNPJ ${i.cnpj}), de ${i.cidade}, e vendemos pela internet (${i.canais_venda}).

Se preferirem, a tabela pode vir por aqui mesmo, em PDF ou planilha${i.whatsapp ? `, ou pelo WhatsApp ${i.whatsapp}` : ''}.

Obrigado!
${i.contato_nome}
${i.razao_social}${i.email ? ` | ${i.email}` : ''}
`
export const corpoWhats = (i: Ident) =>
  `Olá! Aqui é ${i.contato_nome}, da ${i.nome_fantasia} (CNPJ ${i.cnpj}), de ${i.cidade}. ` +
  'Vendemos brinquedos e pelúcias online e queremos abrir cadastro como lojista. ' +
  'Vocês podem me enviar o catálogo/tabela de preços, o pedido mínimo e as condições de pagamento e frete? Obrigado!'

/** Consultas usadas quando a empresa não cadastrou nichos próprios. */
export const NICHOS_PADRAO: Record<string, string[]> = {
  brinquedos_selo: [
    'atacado brinquedos importados lojista CNPJ', 'importadora de brinquedos atacado revenda',
    'distribuidora de brinquedos atacado São Paulo lojista', 'atacado brinquedos Pari São Paulo',
    'atacado brinquedos 25 de março importadora', 'brinquedos atacado Brás revenda online',
    'importadora brinquedos certificado Inmetro venda para lojistas', 'seja revendedor brinquedos cadastro lojista',
    'miniaturas colecionáveis die cast atacado', 'distribuidora brinquedos atacado Santa Catarina',
    'atacado brinquedos Goiânia lojista', 'catálogo brinquedos atacado pdf lojista',
  ],
  pelucias: [
    'fábrica de pelúcias atacado lojista', 'pelúcia atacado revenda CNPJ', 'distribuidora de pelúcias atacado',
    'pelúcias importadas atacado São Paulo', 'fabricante pelúcia selo Inmetro venda atacado', 'pelúcia capivara atacado',
    'catálogo pelúcias atacado pdf',
  ],
}

export const MARCAS = [
  'Acrilex', 'Bambola', 'Bandeirante', 'Bee Toys', 'Braskit', 'Candide', 'Copag', 'Cotiplás', 'Dalebol', 'Diver', 'Divertoys',
  'DM Toys', 'Dute Toys', 'Elka', 'Estrela', 'Etitoys', 'Gava', 'GGB', 'Grow', 'Hasbro', 'IOB', 'JR Toys', 'Kendy', 'Kinsmart',
  'Le Chef', 'Letron', 'Lig Brink', 'Mattel', 'Multikids', 'Omotcha', 'Pica Pau', 'Plasbrink', 'Polibrinq', 'Poliplac', 'Roma',
  'Samba Toys', 'Silmar', 'Sunny', 'Toyng', 'Tris Toy', 'Usual', 'Welly', 'Xalingo', 'Zoop Toys', 'Aquarela',
]
