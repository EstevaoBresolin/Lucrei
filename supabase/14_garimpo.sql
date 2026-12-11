-- 14) Garimpo de fornecedores: prospects, pedidos de catálogo, catálogos, itens e cotação no Mercado Livre.
-- Edge function: supabase/functions/garimpo-cotar. Worker opcional (busca na web, e-mail, leitura de PDF): projeto garimpo.

-- Garimpo de fornecedores: prospects, mensagens, catálogos, itens e cotações no ML
create table public.garimpo_config (
  empresa_id uuid primary key default empresa_atual() references public.empresa(id) on delete cascade,
  margem_alvo numeric(5,4) not null default 0.20,
  score_minimo numeric(5,2) not null default 62,
  dias_validade_cotacao int not null default 7,
  contato_nome text,
  contato_email text,
  contato_whatsapp text,
  cidade text,
  canais_venda text default 'Mercado Livre e Shopee',
  nichos jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);

create table public.garimpo_prospect (
  id uuid primary key default gen_random_uuid(),
  empresa_id uuid not null default empresa_atual() references public.empresa(id) on delete cascade,
  nome text not null,
  dominio text,
  site text,
  nicho text,
  fonte text,
  pontuacao numeric(6,2) not null default 0,
  status text not null default 'novo'
    check (status in ('novo','contatado','respondeu','catalogo_recebido','analisado','aprovado','descartado')),
  emails text[] not null default '{}',
  whatsapps text[] not null default '{}',
  telefones text[] not null default '{}',
  exige_cnpj boolean,
  pedido_minimo text,
  notas text,
  fornecedor_id uuid references public.fornecedor(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (empresa_id, dominio)
);

create table public.garimpo_mensagem (
  id uuid primary key default gen_random_uuid(),
  empresa_id uuid not null default empresa_atual() references public.empresa(id) on delete cascade,
  prospect_id uuid not null references public.garimpo_prospect(id) on delete cascade,
  canal text not null check (canal in ('email','whatsapp')),
  destino text not null,
  assunto text,
  corpo text not null,
  status text not null default 'pendente'
    check (status in ('pendente','aprovado','enviado','falhou','respondido','cancelado')),
  erro text,
  created_at timestamptz not null default now(),
  enviado_em timestamptz,
  unique (prospect_id, canal, destino)
);

create table public.garimpo_catalogo (
  id uuid primary key default gen_random_uuid(),
  empresa_id uuid not null default empresa_atual() references public.empresa(id) on delete cascade,
  prospect_id uuid references public.garimpo_prospect(id) on delete set null,
  fornecedor_id uuid references public.fornecedor(id) on delete set null,
  arquivo_path text not null,           -- caminho no bucket garimpo-catalogos: <empresa_id>/...
  nome_original text,
  sha256 text not null,
  origem text not null default 'manual' check (origem in ('email','whatsapp','manual','upload')),
  status text not null default 'pendente' check (status in ('pendente','lido','erro')),
  metodo text,
  erro text,
  total_itens int,
  recebido_em timestamptz not null default now(),
  unique (empresa_id, sha256)
);

create table public.garimpo_item (
  id uuid primary key default gen_random_uuid(),
  empresa_id uuid not null default empresa_atual() references public.empresa(id) on delete cascade,
  catalogo_id uuid not null references public.garimpo_catalogo(id) on delete cascade,
  nome text not null,
  ref text,
  marca text,
  categoria text,
  preco numeric(12,2) not null check (preco > 0),
  pacote int not null default 1 check (pacote >= 1),
  custo_unit numeric(12,4) not null,
  esgotado boolean not null default false,
  pagina int,
  produto_id uuid references public.produto(id) on delete set null,
  created_at timestamptz not null default now()
);

create table public.garimpo_cotacao (
  id uuid primary key default gen_random_uuid(),
  empresa_id uuid not null default empresa_atual() references public.empresa(id) on delete cascade,
  item_id uuid not null references public.garimpo_item(id) on delete cascade,
  consultado_em timestamptz not null default now(),
  busca text,
  preco_ref numeric(12,2),
  preco_min numeric(12,2),
  preco_max numeric(12,2),
  n_anuncios int,
  score numeric(5,1),
  titulo text,
  link text,
  unidades_anuncio int not null default 1,
  observacao text
);

create index garimpo_prospect_emp_status on public.garimpo_prospect (empresa_id, status);
create index garimpo_mensagem_emp_status on public.garimpo_mensagem (empresa_id, status);
create index garimpo_mensagem_prospect on public.garimpo_mensagem (prospect_id);
create index garimpo_catalogo_emp_status on public.garimpo_catalogo (empresa_id, status);
create index garimpo_catalogo_prospect on public.garimpo_catalogo (prospect_id);
create index garimpo_catalogo_fornecedor on public.garimpo_catalogo (fornecedor_id);
create index garimpo_item_catalogo on public.garimpo_item (catalogo_id);
create index garimpo_item_emp on public.garimpo_item (empresa_id);
create index garimpo_item_produto on public.garimpo_item (produto_id);
create index garimpo_cotacao_item on public.garimpo_cotacao (item_id, consultado_em desc);
create index garimpo_cotacao_emp on public.garimpo_cotacao (empresa_id);
create index garimpo_prospect_fornecedor on public.garimpo_prospect (fornecedor_id);

create trigger upd_garimpo_prospect before update on public.garimpo_prospect
  for each row execute function tg_updated_at();
create trigger upd_garimpo_config before update on public.garimpo_config
  for each row execute function tg_updated_at();

-- RLS no mesmo padrão das demais tabelas
do $$
declare t text;
begin
  foreach t in array array['garimpo_config','garimpo_prospect','garimpo_mensagem','garimpo_catalogo','garimpo_item','garimpo_cotacao'] loop
    execute format('alter table public.%I enable row level security', t);
    execute format('create policy %I on public.%I for select using (empresa_id = (select empresa_atual()))', t||'_sel', t);
    execute format('create policy %I on public.%I for insert with check ((empresa_id = (select empresa_atual())) and (select is_membro()))', t||'_ins', t);
    execute format('create policy %I on public.%I for update using ((empresa_id = (select empresa_atual())) and (select is_membro())) with check (empresa_id = (select empresa_atual()))', t||'_upd', t);
    execute format('create policy %I on public.%I for delete using ((empresa_id = (select empresa_atual())) and (select is_membro()))', t||'_del', t);
  end loop;
end $$;


-- Bucket privado para os arquivos de catálogo (pasta = empresa_id)
insert into storage.buckets (id, name, public) values ('garimpo-catalogos', 'garimpo-catalogos', false)
on conflict (id) do nothing;

create policy garimpo_cat_sel on storage.objects for select
  using (bucket_id = 'garimpo-catalogos' and (storage.foldername(name))[1] = (select empresa_atual())::text);
create policy garimpo_cat_ins on storage.objects for insert
  with check (bucket_id = 'garimpo-catalogos' and (storage.foldername(name))[1] = (select empresa_atual())::text and (select is_membro()));
create policy garimpo_cat_del on storage.objects for delete
  using (bucket_id = 'garimpo-catalogos' and (storage.foldername(name))[1] = (select empresa_atual())::text and (select is_membro()));

-- Margem por item usando as taxas do canal Mercado Livre da empresa (perfil Clássico, se houver).
-- Regra do custo fixo: sem tarifa_ate_preco cobra tarifa fixa + frete sempre;
-- com tarifa_ate_preco, abaixo dele cobra a tarifa fixa e a partir dele o frete.
-- Kit só entra como opção quando o próprio ML vende o item em kit do mesmo tamanho ou maior.
create or replace view public.garimpo_oportunidade with (security_invoker = on) as
with ult as (
  select distinct on (item_id) * from public.garimpo_cotacao order by item_id, consultado_em desc
), taxa as (
  select distinct on (t.empresa_id) t.empresa_id, t.perc_taxa / 100.0 as taxa,
         coalesce(t.tarifa_fixa, 0) as tarifa_fixa, t.tarifa_ate_preco, coalesce(t.frete_padrao, 0) as frete
  from public.canal_taxa t join public.canal c on c.id = t.canal_id
  where t.ativo and c.ativo and c.nome ilike 'mercado livre%'
  order by t.empresa_id, (t.perfil = 'Clássico') desc, t.vigente_desde desc nulls last
), opcoes as (
  select i.id as item_id, o.formato, o.preco, o.custo,
         case when tx.tarifa_ate_preco is null then tx.tarifa_fixa + tx.frete
              when o.preco < tx.tarifa_ate_preco then tx.tarifa_fixa
              else tx.frete end as fixo,
         tx.taxa + coalesce(e.imposto_perc, 0) / 100.0 as perc
  from public.garimpo_item i
  join ult q on q.item_id = i.id and q.preco_ref is not null
  join public.empresa e on e.id = i.empresa_id
  join taxa tx on tx.empresa_id = i.empresa_id
  cross join lateral (values
    ('unidade', q.preco_ref, i.custo_unit),
    (case when i.pacote > 1 and q.unidades_anuncio >= i.pacote then 'kit ' || i.pacote end,
     q.preco_ref * i.pacote, i.preco)
  ) as o(formato, preco, custo)
  where o.formato is not null and o.preco > 0
), melhor as (
  select distinct on (item_id) *, preco * (1 - perc) - fixo - custo as lucro
  from opcoes
  order by item_id, (preco * (1 - perc) - fixo - custo) / preco desc
)
select i.id as item_id, i.empresa_id, c.id as catalogo_id, c.prospect_id, c.fornecedor_id,
       coalesce(p.nome, f.nome) as fornecedor_nome,
       i.nome, i.ref, i.marca, i.esgotado, i.preco as preco_catalogo, i.pacote,
       m.formato, round(m.custo, 2) as custo, round(m.preco, 2) as preco_ml,
       round(m.lucro, 2) as lucro, round(m.lucro / m.preco, 4) as margem,
       round(m.preco * (1 - m.perc - coalesce(g.margem_alvo, 0.20)) - m.fixo, 2) as custo_max_alvo,
       round(case when m.custo <= 0 then 0
            else greatest(0, least(1, 1 - (m.preco * (1 - m.perc - coalesce(g.margem_alvo, 0.20)) - m.fixo) / m.custo)) end, 4) as desconto_necessario,
       (m.lucro / m.preco) >= coalesce(g.margem_alvo, 0.20)
         and q.score >= coalesce(g.score_minimo, 62) and not i.esgotado as oportunidade,
       q.score, q.n_anuncios, q.titulo as anuncio_titulo, q.link as anuncio_link, q.observacao, q.consultado_em
from public.garimpo_item i
join public.garimpo_catalogo c on c.id = i.catalogo_id
left join public.garimpo_prospect p on p.id = c.prospect_id
left join public.fornecedor f on f.id = c.fornecedor_id
left join ult q on q.item_id = i.id
left join melhor m on m.item_id = i.id
left join public.garimpo_config g on g.empresa_id = i.empresa_id;

-- Garimpo no padrão do Apura: ligações por (empresa_id, id), sem acesso anônimo
-- e cotação gravada só pelo servidor (edge function garimpo-cotar).
alter table garimpo_prospect add constraint garimpo_prospect_empresa_id_id_key unique (empresa_id, id);
alter table garimpo_catalogo add constraint garimpo_catalogo_empresa_id_id_key unique (empresa_id, id);
alter table garimpo_item     add constraint garimpo_item_empresa_id_id_key unique (empresa_id, id);

alter table garimpo_prospect drop constraint garimpo_prospect_fornecedor_id_fkey,
  add constraint garimpo_prospect_fornecedor_fk foreign key (empresa_id, fornecedor_id)
    references fornecedor(empresa_id, id) on delete set null (fornecedor_id);

alter table garimpo_mensagem drop constraint garimpo_mensagem_prospect_id_fkey,
  add constraint garimpo_mensagem_prospect_fk foreign key (empresa_id, prospect_id)
    references garimpo_prospect(empresa_id, id) on delete cascade;

alter table garimpo_catalogo drop constraint garimpo_catalogo_fornecedor_id_fkey,
  drop constraint garimpo_catalogo_prospect_id_fkey,
  add constraint garimpo_catalogo_fornecedor_fk foreign key (empresa_id, fornecedor_id)
    references fornecedor(empresa_id, id) on delete set null (fornecedor_id),
  add constraint garimpo_catalogo_prospect_fk foreign key (empresa_id, prospect_id)
    references garimpo_prospect(empresa_id, id) on delete set null (prospect_id);

alter table garimpo_item drop constraint garimpo_item_catalogo_id_fkey,
  drop constraint garimpo_item_produto_id_fkey,
  add constraint garimpo_item_catalogo_fk foreign key (empresa_id, catalogo_id)
    references garimpo_catalogo(empresa_id, id) on delete cascade,
  add constraint garimpo_item_produto_fk foreign key (empresa_id, produto_id)
    references produto(empresa_id, id) on delete set null (produto_id);

alter table garimpo_cotacao drop constraint garimpo_cotacao_item_id_fkey,
  add constraint garimpo_cotacao_item_fk foreign key (empresa_id, item_id)
    references garimpo_item(empresa_id, id) on delete cascade;

-- cotação: usuário só lê; quem grava é a função (service_role ignora RLS)
drop policy garimpo_cotacao_ins on garimpo_cotacao;
drop policy garimpo_cotacao_upd on garimpo_cotacao;
drop policy garimpo_cotacao_del on garimpo_cotacao;
revoke insert, update, delete on garimpo_cotacao from authenticated;

revoke all on garimpo_config, garimpo_prospect, garimpo_mensagem, garimpo_catalogo, garimpo_item,
  garimpo_cotacao, garimpo_oportunidade from anon;
revoke insert, update, delete, truncate, references, trigger on garimpo_oportunidade from authenticated;
revoke truncate, references, trigger on garimpo_config, garimpo_prospect, garimpo_mensagem, garimpo_catalogo,
  garimpo_item, garimpo_cotacao from authenticated;

-- Dados que vão nas mensagens aos fornecedores (o documento da empresa não é visível para operadores).
alter table garimpo_config add column razao_social text, add column nome_fantasia text, add column cnpj text;

-- ---------- Piloto automático ----------
-- Piloto automático do garimpo: o worker agendado busca, pede, cobra, lê e cota sozinho.
alter table garimpo_config
  add column piloto_automatico boolean not null default false,
  add column envio_automatico boolean not null default false,
  add column limite_envios_dia int not null default 20 check (limite_envios_dia between 0 and 200),
  add column buscas_por_dia int not null default 6 check (buscas_por_dia between 0 and 50),
  add column lembrete_dias int not null default 5 check (lembrete_dias between 0 and 60),
  add column pontuacao_minima numeric(6,2) not null default 3;

-- catálogos baixados direto do site do fornecedor
alter table garimpo_catalogo drop constraint garimpo_catalogo_origem_check,
  add constraint garimpo_catalogo_origem_check check (origem in ('email','whatsapp','manual','upload','site')),
  add column url_origem text;

-- pedido e lembrete para o mesmo contato
alter table garimpo_mensagem add column tipo text not null default 'pedido' check (tipo in ('pedido','lembrete')),
  drop constraint garimpo_mensagem_prospect_id_canal_destino_key,
  add constraint garimpo_mensagem_unico unique (prospect_id, canal, destino, tipo);

alter table garimpo_prospect add column catalogos_site_em timestamptz;

-- rodízio das buscas na web
create table garimpo_busca (
  empresa_id uuid not null default empresa_atual() references empresa(id) on delete cascade,
  consulta text not null,
  nicho text,
  executada_em timestamptz not null default now(),
  resultados int not null default 0,
  novos int not null default 0,
  primary key (empresa_id, consulta)
);

-- e-mails já processados (o worker roda em máquina descartável)
create table garimpo_email_lido (
  empresa_id uuid not null default empresa_atual() references empresa(id) on delete cascade,
  message_id text not null,
  lido_em timestamptz not null default now(),
  primary key (empresa_id, message_id)
);

-- o que cada rodada fez (mostrado na tela)
create table garimpo_rodada (
  id uuid primary key default gen_random_uuid(),
  empresa_id uuid not null default empresa_atual() references empresa(id) on delete cascade,
  inicio timestamptz not null default now(),
  fim timestamptz,
  resumo jsonb not null default '{}'::jsonb,
  erros text[] not null default '{}'
);
create index garimpo_rodada_emp on garimpo_rodada (empresa_id, inicio desc);

alter table garimpo_busca enable row level security;
alter table garimpo_email_lido enable row level security;
alter table garimpo_rodada enable row level security;
create policy garimpo_busca_sel on garimpo_busca for select using (empresa_id = (select empresa_atual()));
create policy garimpo_rodada_sel on garimpo_rodada for select using (empresa_id = (select empresa_atual()));
-- só o worker (service_role) grava nessas três; usuário só lê buscas e rodadas
revoke all on garimpo_busca, garimpo_email_lido, garimpo_rodada from anon;
revoke insert, update, delete, truncate, references, trigger on garimpo_busca, garimpo_rodada from authenticated;
revoke all on garimpo_email_lido from authenticated;

-- ---------- Robô no Supabase (pg_cron + edge function garimpo-robo) ----------
-- Robô do garimpo dentro do Supabase (edge function garimpo-robo chamada pelo pg_cron).
create extension if not exists pg_cron with schema pg_catalog;

-- catálogo enviado ao Claude em lote (Message Batches) e esperando o resultado
alter table garimpo_catalogo drop constraint garimpo_catalogo_status_check,
  add constraint garimpo_catalogo_status_check check (status in ('pendente','lendo','lido','erro')),
  add column lote_llm text;

alter table garimpo_config add column email_usuario text;

-- Senha de app do Gmail de cada empresa fica no Vault (criptografada), nunca numa tabela.
create or replace function garimpo_salvar_email(p_usuario text, p_senha text) returns void
language plpgsql security definer set search_path = public, vault as $$
declare v_emp uuid := empresa_atual(); v_nome text; v_id uuid;
begin
  if v_emp is null or not is_admin() then raise exception 'Sem permissão'; end if;
  if coalesce(trim(p_usuario), '') = '' then raise exception 'Informe o e-mail'; end if;
  v_nome := 'garimpo_email_' || v_emp;
  if coalesce(p_senha, '') <> '' then
    select id into v_id from vault.secrets where name = v_nome;
    if v_id is null then
      perform vault.create_secret(replace(p_senha, ' ', ''), v_nome, 'Senha de app do Gmail do garimpo');
    else
      perform vault.update_secret(v_id, replace(p_senha, ' ', ''));
    end if;
  end if;
  insert into garimpo_config (empresa_id, email_usuario) values (v_emp, lower(trim(p_usuario)))
    on conflict (empresa_id) do update set email_usuario = excluded.email_usuario;
end $$;

create or replace function garimpo_remover_email() returns void
language plpgsql security definer set search_path = public, vault as $$
declare v_emp uuid := empresa_atual();
begin
  if v_emp is null or not is_admin() then raise exception 'Sem permissão'; end if;
  delete from vault.secrets where name = 'garimpo_email_' || v_emp;
  update garimpo_config set email_usuario = null where empresa_id = v_emp;
end $$;

create or replace function garimpo_email_configurado() returns boolean
language sql stable security definer set search_path = public, vault as $$
  select is_leitor() and exists (select 1 from vault.secrets where name = 'garimpo_email_' || empresa_atual())
$$;

-- Só o servidor lê a senha
create or replace function garimpo_credencial_email(p_empresa uuid) returns table (usuario text, senha text)
language sql stable security definer set search_path = public, vault as $$
  select c.email_usuario, s.decrypted_secret
    from garimpo_config c join vault.decrypted_secrets s on s.name = 'garimpo_email_' || c.empresa_id
   where c.empresa_id = p_empresa and c.email_usuario is not null
$$;

revoke execute on function garimpo_salvar_email(text, text), garimpo_remover_email(), garimpo_email_configurado(),
  garimpo_credencial_email(uuid) from public, anon;
revoke execute on function garimpo_credencial_email(uuid) from authenticated;
grant execute on function garimpo_salvar_email(text, text), garimpo_remover_email(), garimpo_email_configurado() to authenticated;
grant execute on function garimpo_credencial_email(uuid) to service_role;

-- Token que o pg_cron manda para a função (gere o seu: select vault.create_secret('<token aleatório>', 'garimpo_cron_token');)
create or replace function garimpo_token_cron() returns text
language sql stable security definer set search_path = public, vault as $$
  select decrypted_secret from vault.decrypted_secrets where name = 'garimpo_cron_token'
$$;
revoke execute on function garimpo_token_cron() from public, anon, authenticated;
grant execute on function garimpo_token_cron() to service_role;

-- Agendamento: a cada 10 min, das 7h às 22h de Brasília (10h–00h UTC)
-- select cron.schedule('garimpo-robo', '*/10 0,10-23 * * *', $$
--   select net.http_post(
--     url := 'https://<projeto>.supabase.co/functions/v1/garimpo-robo',
--     headers := jsonb_build_object('Content-Type', 'application/json',
--       'x-garimpo-token', (select decrypted_secret from vault.decrypted_secrets where name = 'garimpo_cron_token')),
--     body := '{}'::jsonb, timeout_milliseconds := 10000);
-- $$);
