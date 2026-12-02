"""Custo da Meta e saúde do número, explicados para o dono do negócio.

A Meta cobra o WhatsApp oficial direto no cartão da conta Meta do cliente. A Oi Nanda não cobra por mensagem.
Aqui ficam:
- a tabela de referência (valores aproximados, com a data em que foram conferidos; o admin atualiza);
- a saúde do número (nota de qualidade e limite diário de pessoas novas, lidos da Meta com cache);
- o retorno esperado de uma campanha, pelo histórico da própria empresa;
- o custo confirmado pela Meta depois da campanha (pricing_analytics da conta WhatsApp).
"""
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from core import db, now, audit, current_user, admin

router = APIRouter()
log = logging.getLogger('oinanda.metacost')

# Referência da tabela da Meta para o Brasil (por mensagem entregue). Valores aproximados.
DEFAULT = {'MARKETING': 0.35, 'UTILITY': 0.04, 'AUTHENTICATION': 0.04, 'checked': '2026-11-16', 'usd_brl': 5.4,
           'source': 'https://developers.facebook.com/docs/whatsapp/pricing'}
STALE_DAYS = 90
TIERS = {'TIER_50': 50, 'TIER_250': 250, 'TIER_1K': 1000, 'TIER_2K': 2000, 'TIER_10K': 10000, 'TIER_100K': 100000, 'TIER_UNLIMITED': None}
NEXT = {250: (2000, 'verifique sua empresa na Meta'), 1000: (2000, 'sobe sozinho com bom uso'), 2000: (10000, 'sobe sozinho com bom uso'),
        10000: (100000, 'sobe sozinho com bom uso'), 100000: (None, 'sobe sozinho com bom uso')}
HEALTH_TTL = timedelta(minutes=15)


async def rates():
    doc = await db.platform.find_one({'id': 'meta_rates'}, {'_id': 0}) or {}
    r = {**DEFAULT, **{k: v for k, v in doc.items() if k in DEFAULT}}
    try: age = (now().date() - datetime.fromisoformat(r['checked']).date()).days
    except ValueError: age = 999
    r['stale'] = age > STALE_DAYS
    r['checked_label'] = datetime.fromisoformat(r['checked']).strftime('%m/%Y') if age < 999 else ''
    return r


def rate_of(r, category):
    return r.get(category or 'MARKETING') or r['MARKETING']


@router.get('/meta/rates')
async def get_rates(user=Depends(current_user)):
    r = await rates()
    if not user.get('is_admin'): r.pop('stale', None)
    return r


class RatesIn(BaseModel):
    MARKETING: float = Field(gt=0, lt=10)
    UTILITY: float = Field(gt=0, lt=10)
    AUTHENTICATION: Optional[float] = Field(default=None, gt=0, lt=10)
    usd_brl: Optional[float] = Field(default=None, gt=1, lt=20)


@router.put('/admin/meta-rates')
async def put_rates(body: RatesIn, request: Request, user=Depends(admin)):
    upd = {k: v for k, v in body.model_dump().items() if v is not None}
    upd.update(id='meta_rates', checked=now().date().isoformat())
    await db.platform.update_one({'id': 'meta_rates'}, {'$set': upd}, upsert=True)
    await audit(request, user, 'Atualizou a tabela de referência da Meta', ', '.join(f'{k}={v}' for k, v in upd.items() if k != 'id'))
    return await rates()


# ---------- saúde do número ----------
async def used_24h(company_id):
    """Pessoas diferentes que a empresa chamou primeiro (modelo) nas últimas 24 h: é isso que conta no limite da Meta."""
    ids = await db.messages.distinct('contact_id', {'company_id': company_id, 'dir': 'out', 'type': 'template', 'at': {'$gte': now() - timedelta(hours=24)}})
    return len(ids)


async def health(company_id, fresh=False):
    n = await db.wa_numbers.find_one({'company_id': company_id}, {'_id': 0})
    if not n: return None
    h = n.get('health') or {}
    at = h.get('at')
    if at and at.tzinfo is None: at = at.replace(tzinfo=timezone.utc)
    if fresh or not at or now() - at > HEALTH_TTL:
        try:
            import whatsapp
            info = await whatsapp.graph('GET', f'/{n["phone_number_id"]}', whatsapp.decrypt(n['token_enc']), params={'fields': 'quality_rating,messaging_limit_tier'})
            h = {'quality': info.get('quality_rating') or h.get('quality') or n.get('quality'), 'tier': info.get('messaging_limit_tier') or h.get('tier'), 'at': now()}
            await db.wa_numbers.update_one({'company_id': company_id}, {'$set': {'health': h, 'quality': h['quality']}})
        except Exception as e:
            log.info('não leu a saúde do número: %s', getattr(e, 'detail', e))
            h = {**h, 'quality': h.get('quality') or n.get('quality')}
    tier = h.get('tier')
    known = tier in TIERS
    limit = TIERS[tier] if known else 250  # sem informação da Meta, vai no limite inicial (mais seguro)
    used = await used_24h(company_id)
    q = (h.get('quality') or 'UNKNOWN').upper()
    nxt = NEXT.get(limit) if limit else None
    return {'quality': q, 'state': {'GREEN': 'ok', 'YELLOW': 'atencao', 'RED': 'risco'}.get(q, 'ok'), 'limit': limit, 'limit_known': known,
            'used': used, 'left': None if limit is None else max(0, limit - used), 'next': nxt[0] if nxt else None, 'next_how': nxt[1] if nxt else ''}


@router.get('/meta/health')
async def get_health(user=Depends(current_user)):
    h = await health(user['company_id'])
    if not h: raise HTTPException(400, 'Conecte o WhatsApp da empresa primeiro.')
    return h


@router.post('/meta/intro-seen')
async def intro_seen(user=Depends(current_user)):
    await db.companies.update_one({'id': user['company_id']}, {'$set': {'meta_intro_seen': now()}})
    return {'ok': True}


# ---------- retorno esperado ----------
async def expected(company_id, category):
    """Pelo histórico: de cada 100 que receberam campanhas parecidas, quantos compraram, e o ticket médio. None se ainda não há base."""
    sent = bought = 0; revenue = 0.0
    for c in await db.campaigns.find({'company_id': company_id, 'status': {'$in': ['done', 'stopped', 'paused']}, 'category': category or 'MARKETING'},
                                     {'_id': 0}).sort('created_at', -1).to_list(10):
        if not c.get('result'): continue
        sent += c['result'].get('sent', 0); bought += c['result'].get('bought', 0); revenue += c['result'].get('revenue', 0)
    if sent < 30 or not bought: return None
    return {'per100': round(100 * bought / sent, 1), 'ticket': round(revenue / bought, 2), 'base': sent}


# ---------- custo confirmado pela Meta ----------
async def confirm_cost(company, camp, delivered):
    """Custo real: mensagens entregues × o valor que a Meta efetivamente cobrou por mensagem dessa categoria nos dias da campanha."""
    n = await db.wa_numbers.find_one({'company_id': company['id']}, {'_id': 0})
    if not n or not delivered: return None
    import whatsapp
    start = camp['created_at']; end = camp.get('done_at') or now()
    if start.tzinfo is None: start = start.replace(tzinfo=timezone.utc)
    if end.tzinfo is None: end = end.replace(tzinfo=timezone.utc)
    s0 = int(datetime(start.year, start.month, start.day, tzinfo=timezone.utc).timestamp()); s1 = int((end + timedelta(days=1)).timestamp())
    field = f'pricing_analytics.start({s0}).end({s1}).granularity(DAILY).dimensions(["PRICING_CATEGORY"])'
    info = await whatsapp.graph('GET', f'/{n["waba_id"]}', whatsapp.decrypt(n['token_enc']), params={'fields': field + ',currency'})
    pts = []
    for d in ((info.get('pricing_analytics') or {}).get('data') or []): pts += d.get('data_points') or []
    cat = camp.get('category') or 'MARKETING'
    vol = sum(p.get('volume') or 0 for p in pts if (p.get('pricing_category') or '').upper() == cat)
    cost = sum(p.get('cost') or 0 for p in pts if (p.get('pricing_category') or '').upper() == cat)
    if not vol: return None
    per = cost / vol
    cur = (info.get('currency') or 'USD').upper()
    r = await rates()
    brl = per * (r['usd_brl'] if cur == 'USD' else 1)
    return {'value': round(delivered * brl, 2), 'per': round(brl, 4), 'currency': cur, 'at': now()}


# ---------- extrato do mês ----------
ORIGINS = (('auto', 'Lembretes e automações'), ('camp', 'Campanhas'), ('team', 'Mensagens do time'))
STATEMENT_TTL = timedelta(hours=1)


def month_range(ym):
    try: y, m = (int(x) for x in ym.split('-'))
    except (ValueError, AttributeError): raise HTTPException(400, 'Mês inválido.')
    if not (2020 <= y <= 2100 and 1 <= m <= 12): raise HTTPException(400, 'Mês inválido.')
    a = datetime(y, m, 1, tzinfo=timezone.utc)
    b = datetime(y + (m == 12), m % 12 + 1, 1, tzinfo=timezone.utc)
    return a, b


def origin_of(m):
    by = m.get('by') or ''
    if by.startswith('Campanha') or by.startswith('Teste de campanha'): return 'camp'
    return 'team' if m.get('by_id') else 'auto'


async def meta_costs(company_id, a, b):
    """Custo real por categoria, lido da Meta (pricing_analytics), em reais. None se não deu para ler."""
    key = f'{company_id}:{a.date().isoformat()}'
    hit = await db.meta_statements.find_one({'id': key}, {'_id': 0})
    if hit and now() - (hit['at'] if hit['at'].tzinfo else hit['at'].replace(tzinfo=timezone.utc)) < STATEMENT_TTL: return hit['data']
    n = await db.wa_numbers.find_one({'company_id': company_id}, {'_id': 0})
    if not n or not n.get('waba_id'): return None
    import whatsapp
    end = min(b, now() + timedelta(days=1))
    field = f'pricing_analytics.start({int(a.timestamp())}).end({int(end.timestamp())}).granularity(DAILY).dimensions(["PRICING_CATEGORY"])'
    try: info = await whatsapp.graph('GET', f'/{n["waba_id"]}', whatsapp.decrypt(n['token_enc']), params={'fields': field + ',currency'})
    except Exception as e:
        log.info('extrato da Meta indisponível: %s', getattr(e, 'detail', e)); return None
    fx = (await rates())['usd_brl'] if (info.get('currency') or 'USD').upper() == 'USD' else 1
    cats = {}
    for d in ((info.get('pricing_analytics') or {}).get('data') or []):
        for p in d.get('data_points') or []:
            c = (p.get('pricing_category') or 'OTHER').upper()
            x = cats.setdefault(c, {'volume': 0, 'cost': 0.0})
            x['volume'] += p.get('volume') or 0; x['cost'] += (p.get('cost') or 0) * fx
    data = {k: {'volume': v['volume'], 'cost': round(v['cost'], 2)} for k, v in cats.items()}
    await db.meta_statements.update_one({'id': key}, {'$set': {'id': key, 'data': data, 'at': now()}}, upsert=True)
    return data


@router.get('/meta/statement')
async def statement(month: Optional[str] = None, user=Depends(current_user)):
    """Quanto a Meta cobrou no mês e de onde veio: lembretes e automações, campanhas, mensagens do time. Respostas são grátis."""
    if user['role'] not in ('owner', 'manager') and not user.get('is_admin'): raise HTTPException(403, 'Só o dono e gerentes veem o custo.')
    cid = user['company_id']
    a, b = month_range(month or now().strftime('%Y-%m'))
    r = await rates()
    cat_of = {t['name']: (t.get('category') or 'MARKETING').upper() async for t in db.templates.find({'company_id': cid}, {'_id': 0, 'name': 1, 'category': 1})}
    local = {}  # (origem, categoria) -> mensagens
    async for m in db.messages.find({'company_id': cid, 'dir': 'out', 'type': 'template', 'at': {'$gte': a, '$lt': b}},
                                    {'_id': 0, 'by': 1, 'by_id': 1, 'template': 1}):
        k = (origin_of(m), cat_of.get(m.get('template'), 'MARKETING'))
        local[k] = local.get(k, 0) + 1
    free = await db.messages.count_documents({'company_id': cid, 'dir': 'out', 'type': {'$ne': 'template'}, 'at': {'$gte': a, '$lt': b}})
    real = await meta_costs(cid, a, b)
    cats = sorted({c for _, c in local} | set((real or {}).keys()) - {'SERVICE', 'OTHER'})
    by_cat = {}
    for c in cats:
        n_local = sum(v for (o, cc), v in local.items() if cc == c)
        if real is not None: cost = (real.get(c) or {}).get('cost', 0.0); vol = (real.get(c) or {}).get('volume', n_local)
        else: cost = n_local * rate_of(r, c); vol = n_local
        by_cat[c] = {'messages': vol, 'cost': round(cost, 2), 'local': n_local}
    rows = []
    for o, label in ORIGINS:
        cost = 0.0; msgs = 0
        for c, x in by_cat.items():
            n = local.get((o, c), 0); msgs += n
            if x['local']: cost += x['cost'] * n / x['local']
        rows.append({'id': o, 'label': label, 'messages': msgs, 'cost': round(cost, 2)})
    total = round(sum(x['cost'] for x in by_cat.values()), 2)
    return {'month': a.strftime('%Y-%m'), 'total': total, 'real': real is not None, 'free_replies': free,
            'categories': [{'id': c, **x} for c, x in by_cat.items()], 'origins': rows,
            'rates': {'MARKETING': r['MARKETING'], 'UTILITY': r['UTILITY'], 'checked': r['checked_label'], 'source': r['source']}}


# ---------- verificação da empresa na Meta ----------
# A Oi Nanda não pode verificar pelo cliente (só Solution Partners Select/Premier). O que dá para fazer: a ficha com os dados
# exatamente como estão na Receita (a causa mais comum de recusa é dado diferente) e acompanhar o andamento.
import re as _re

def cnpj_ok(c):
    d = [int(x) for x in c]
    if len(d) != 14 or len(set(d)) == 1: return False
    for n in (12, 13):
        w = list(range(n - 7, 1, -1)) + list(range(9, 1, -1))
        s = sum(a * b for a, b in zip(d[:n], w)); v = 0 if s % 11 < 2 else 11 - s % 11
        if d[n] != v: return False
    return True


async def receita(cnpj):
    """Dados públicos do CNPJ (BrasilAPI, que espelha a Receita). Guarda em cache por 30 dias."""
    hit = await db.cnpj_cache.find_one({'cnpj': cnpj}, {'_id': 0})
    if hit and now() - (hit['at'] if hit['at'].tzinfo else hit['at'].replace(tzinfo=timezone.utc)) < timedelta(days=30): return hit['data']
    import httpx
    try:
        async with httpx.AsyncClient(timeout=12) as c:
            r = await c.get(f'https://brasilapi.com.br/api/cnpj/v1/{cnpj}')
    except Exception: raise HTTPException(503, 'A consulta do CNPJ está fora do ar agora. Tente de novo em alguns minutos.')
    if r.status_code == 404: raise HTTPException(404, 'CNPJ não encontrado na Receita.')
    if r.status_code != 200: raise HTTPException(503, 'A consulta do CNPJ está fora do ar agora. Tente de novo em alguns minutos.')
    j = r.json()
    t = lambda k: (j.get(k) or '').strip() if isinstance(j.get(k), str) else j.get(k)
    end = ', '.join(x for x in [' '.join(x for x in [t('descricao_tipo_de_logradouro'), t('logradouro')] if x), t('numero'), t('complemento'), t('bairro')] if x)
    fone = _re.sub(r'\D', '', str(t('ddd_telefone_1') or ''))
    data = {'cnpj': cnpj, 'razao': t('razao_social'), 'fantasia': t('nome_fantasia'), 'situacao': t('descricao_situacao_cadastral'),
            'endereco': end, 'cidade': t('municipio'), 'uf': t('uf'), 'cep': t('cep'), 'telefone': fone,
            'cnae': t('cnae_fiscal_descricao'), 'abertura': t('data_inicio_atividade')}
    await db.cnpj_cache.update_one({'cnpj': cnpj}, {'$set': {'cnpj': cnpj, 'data': data, 'at': now()}}, upsert=True)
    return data


@router.get('/meta/verificacao')
async def get_verif(user=Depends(current_user)):
    c = await db.companies.find_one({'id': user['company_id']}, {'_id': 0, 'biz_verif': 1, 'cnpj': 1, 'site': 1}) or {}
    v = c.get('biz_verif') or {}
    return {'status': v.get('status') or 'todo', 'sent_at': v.get('sent_at'), 'cnpj': v.get('cnpj') or c.get('cnpj') or ''}


@router.get('/meta/cnpj/{cnpj}')
async def get_cnpj(cnpj: str, user=Depends(current_user)):
    c = _re.sub(r'\D', '', cnpj)
    if not cnpj_ok(c): raise HTTPException(400, 'CNPJ inválido. Confira os 14 números.')
    d = await receita(c)
    await db.companies.update_one({'id': user['company_id']}, {'$set': {'biz_verif.cnpj': c}})
    return d


class VerifIn(BaseModel):
    status: str = Field(pattern='^(todo|sent)$')


@router.post('/meta/verificacao')
async def set_verif(body: VerifIn, request: Request, user=Depends(current_user)):
    if user['role'] not in ('owner', 'manager'): raise HTTPException(403, 'Só o dono e gerentes.')
    upd = {'biz_verif.status': body.status, 'biz_verif.sent_at': now() if body.status == 'sent' else None}
    await db.companies.update_one({'id': user['company_id']}, {'$set': upd})
    await audit(request, user, 'Marcou a verificação da empresa como enviada' if body.status == 'sent' else 'Desmarcou a verificação enviada', '')
    return await get_verif(user)
