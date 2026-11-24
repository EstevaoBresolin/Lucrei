-- =====================================================================
-- Apura · 13 · Vendas do ML para conferir: só as dos últimos 10 dias
-- =====================================================================
-- Pedidos antigos que nunca entraram continuam guardados, mas não aparecem mais
-- no aviso nem na lista (a tela filtra pela mesma data: resumo->>'data').
create or replace function ml_status() returns jsonb
language sql stable security definer set search_path = public as $$
  select case when not is_leitor() then null else
    jsonb_build_object(
      'conectado', exists (select 1 from ml_conta where empresa_id = empresa_atual() and refresh_token is not null),
      'nickname', (select nickname from ml_conta where empresa_id = empresa_atual()),
      'atualizado_em', (select updated_at from ml_conta where empresa_id = empresa_atual()),
      'ultimo_evento', (select max(recebido_em) from ml_evento where empresa_id = empresa_atual()),
      'pendentes', (select count(*) from ml_pendente where empresa_id = empresa_atual() and not resolvido
                     and resumo->>'data' >= to_char((now() at time zone 'America/Sao_Paulo')::date - 10, 'YYYY-MM-DD')))
  end
$$;
