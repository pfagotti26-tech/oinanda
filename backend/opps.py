"""Funil de pós-venda: oportunidades de renovação, próximo produto (upsell) e reativação.

Separado do funil de vendas, para não misturar cliente novo com quem já é cliente. Cada oportunidade é um card
ligado a um cliente (e, se for o caso, a um item). Nascem em massa a partir de um público (segmento) e são
distribuídas para o time. Quando sai uma venda daquele item para o cliente, o card vai sozinho para "Renovou / comprou".
A coluna "A contatar" de cada pessoa é a lista de trabalho do dia.
"""
from datetime import timedelta
from typing import Optional, List, Literal
from fastapi import APIRouter, Request, Depends, HTTPException
from pydantic import BaseModel, Field
from core import db, now, uid, audit, current_user, managers
from whatsapp import aware, note
from wallet import Rule, run_segment, state_of

router = APIRouter()
KINDS = {'renovacao': 'Renovação', 'upsell': 'Próximo produto', 'reativacao': 'Reativação', 'indicacao': 'Indicação'}
DEFAULT_STAGES = [('todo', 'A contatar', 'open'), ('talking', 'Em conversa', 'open'), ('won', 'Renovou / comprou', 'won'), ('lost', 'Não quis', 'lost')]

def stages_of(company):
    return company.get('post_stages') or [{'id': i, 'name': n, 'kind': k} for i, n, k in DEFAULT_STAGES]

def visible(user):
    q = {'company_id': user['company_id']}
    if user['role'] == 'agent': q['assigned_to'] = {'$in': [None, user['id']]}
    return q

@router.get('/opps')
async def list_opps(mine: bool = False, kind: str = '', user=Depends(current_user)):
    q = visible(user)
    if mine: q['assigned_to'] = user['id']
    if kind: q['kind'] = kind
    q['$or'] = [{'closed_at': None}, {'closed_at': {'$gte': now() - timedelta(days=30)}}]  # fechadas somem depois de 30 dias
    rows = await db.opps.find(q, {'_id': 0}).sort('due_at', 1).to_list(3000)
    names = {u['id']: u['name'] for u in await db.users.find({'company_id': user['company_id']}, {'_id': 0, 'id': 1, 'name': 1}).to_list(500)}
    for r in rows: r['owner'] = names.get(r.get('assigned_to'))
    stg = stages_of(user['company'])
    tot = {s['id']: {'count': 0, 'value': 0.0} for s in stg}
    for r in rows:
        if r['stage_id'] in tot: tot[r['stage_id']]['count'] += 1; tot[r['stage_id']]['value'] += r.get('value') or 0
    return {'stages': stg, 'items': rows, 'totals': tot, 'kinds': KINDS}

class BulkIn(BaseModel):
    rules: List[Rule] = Field(default_factory=list, max_length=12)
    kind: Literal['renovacao', 'upsell', 'reativacao', 'indicacao'] = 'renovacao'
    product_id: Optional[str] = None
    assign: Literal['owner', 'team', 'user', 'none'] = 'owner'
    team_id: Optional[str] = None
    user_id: Optional[str] = None
    note: str = Field(default='', max_length=300)

@router.post('/opps/bulk')
async def bulk(body: BulkIn, request: Request, user=Depends(managers)):
    from billing import require; require(user, 'posvenda')
    rows = await run_segment(user, body.rules)
    if not rows: raise HTTPException(400, 'Ninguém neste público.')
    prod = await db.products.find_one({'id': body.product_id, 'company_id': user['company_id']}, {'_id': 0}) if body.product_id else None
    if body.product_id and not prod: raise HTTPException(404, 'Item não encontrado.')
    team = await db.teams.find_one({'id': body.team_id, 'company_id': user['company_id']}, {'_id': 0}) if body.assign == 'team' else None
    if body.assign == 'team' and not team: raise HTTPException(404, 'Equipe não encontrada.')
    if body.assign == 'user' and not await db.users.find_one({'id': body.user_id, 'company_id': user['company_id'], 'active': True}): raise HTTPException(404, 'Pessoa não encontrada.')
    from teams import pick_member
    products = {p['id']: p for p in await db.products.find({'company_id': user['company_id']}, {'_id': 0}).to_list(2000)}
    made = skipped = 0
    for c in rows:
        hs = c.get('holdings') or []
        h = next((x for x in hs if x.get('product_id') == body.product_id), None) if body.product_id else \
            min((x for x in hs if x.get('expires_at')), key=lambda x: aware(x['expires_at']), default=None)
        pid = body.product_id or (h or {}).get('product_id')
        if await db.opps.find_one({'company_id': user['company_id'], 'contact_id': c['id'], 'kind': body.kind, 'product_id': pid, 'closed_at': None}):
            skipped += 1; continue
        p = products.get(pid) or {}
        owner = c.get('assigned_to') if body.assign == 'owner' else (await pick_member(team) if body.assign == 'team' else body.user_id if body.assign == 'user' else None)
        await db.opps.insert_one({'id': uid(), 'company_id': user['company_id'], 'contact_id': c['id'], 'contact_name': c['name'], 'kind': body.kind,
                                  'product_id': pid, 'product_name': p.get('name') or (h or {}).get('name'), 'value': p.get('price'),
                                  'due_at': (h or {}).get('expires_at') if body.kind == 'renovacao' else None, 'stage_id': 'todo', 'assigned_to': owner,
                                  'team_id': team['id'] if team else None, 'note': body.note.strip(), 'created_at': now(), 'by': user['name'], 'closed_at': None})
        made += 1
    await audit(request, user, 'Criou oportunidades de pós-venda', f'{KINDS[body.kind]} · {made}')
    return {'ok': True, 'created': made, 'skipped': skipped}

# ===== sugestões prontas (tela vazia do pós-venda) e renovação automática =====
def _R(**k): return Rule(**k)
BUY = _R(field='purchases', op='gte', value=1)
def _ago(a=None, b=None):  # última compra entre a e b dias atrás
    return ([_R(field='last_purchase', op='more', value=a)] if a else []) + ([_R(field='last_purchase', op='less', value=b)] if b else [])
VENCE = ('vencendo', 'renovacao', 'Vencem nos próximos 15 dias', 'Chame para renovar antes de vencer.', [_R(field='expires_in', value=15)])
VENCEU = ('venceu', 'renovacao', 'Venceu e não renovou', 'Venceu nos últimos 30 dias. Ainda dá para trazer de volta.', [_R(field='expired_within', value=30)])
UMA = ('uma_vez', 'upsell', 'Compraram uma vez e não voltaram', 'Faz de 30 a 60 dias. Ofereça o próximo passo.', [BUY, _R(field='purchases', op='lte', value=1)] + _ago(30, 60))
def SUMIU(d, why='Uma mensagem de saudade costuma trazer de volta.'): return ('sumidos', 'reativacao', f'Não compram há mais de {d} dias', why, [BUY] + _ago(d))
# listas prontas no ritmo de cada negócio
SUGG_SEG = {
    'clinica': [('retorno', 'reativacao', 'Hora do retorno', 'Fizeram um procedimento há 30 a 90 dias. Bom momento para marcar a próxima sessão.', [BUY] + _ago(30, 90)), SUMIU(90), VENCE],
    'salao': [('retorno', 'reativacao', 'Faz mais de 5 semanas do último atendimento', 'Hora de marcar o próximo antes que procurem outro lugar.', [BUY] + _ago(35, 60)), SUMIU(60)],
    'studio': [VENCE, VENCEU, SUMIU(45, 'Pararam de vir. Chame para voltar ao ritmo.')],
    'escola': [VENCE, VENCEU, SUMIU(60, 'Pararam de estudar com você. Ofereça a próxima turma.')],
    'loja': [('recompra', 'reativacao', 'Hora da recompra', 'Compraram há 60 a 90 dias. Bom momento para oferecer de novo.', [BUY] + _ago(60, 90)), UMA, SUMIU(120)],
    'lancamento': [('proximo', 'upsell', 'Compraram e ainda não levaram o próximo', 'Compraram um produto há mais de 7 dias. Apresente o próximo.', [BUY, _R(field='purchases', op='lte', value=1)] + _ago(7)), VENCE, VENCEU],
    'imobiliaria': [('indicacao', 'indicacao', 'Pedir indicação', 'Fecharam negócio há 30 a 90 dias. Cliente satisfeito indica.', [BUY] + _ago(30, 90)), SUMIU(365, 'Faz mais de um ano. Pode ser hora de um novo imóvel.')],
}
SUGG_DEF = [VENCE, SUMIU(60), UMA]
SUGG = SUGG_DEF  # compatibilidade

async def _open_pairs(cid):
    return {(o['contact_id'], o['kind']) for o in await db.opps.find({'company_id': cid, 'closed_at': None}, {'_id': 0, 'contact_id': 1, 'kind': 1}).to_list(50000)}

@router.get('/opps/suggestions')
async def suggestions(user=Depends(managers)):
    """Listas prontas a partir de quem já comprou, com quantas pessoas cairiam em cada (sem contar quem já tem card aberto do mesmo tipo)."""
    have = await _open_pairs(user['company_id']); out = []
    for key, kind, title, why, rules in SUGG_SEG.get(user['company'].get('segment') or '', SUGG_DEF):
        n = sum(1 for c in await run_segment(user, rules) if (c['id'], kind) not in have and not c.get('opt_out'))
        out.append({'key': key, 'kind': kind, 'title': title, 'why': why, 'count': n, 'rules': [r.model_dump() for r in rules]})
    buyers = await db.contacts.count_documents({'company_id': user['company_id'], 'sales_count': {'$gt': 0}})
    from billing import has, TEAM
    return {'items': out, 'buyers': buyers, 'auto_renew': bool(user['company'].get('opps_auto_renew')), 'allowed': has(user['company'], 'posvenda'), 'pack_price': TEAM}

class AutoIn(BaseModel):
    on: bool

@router.put('/opps/auto')
async def set_auto(body: AutoIn, request: Request, user=Depends(managers)):
    from billing import require; require(user, 'posvenda')
    await db.companies.update_one({'id': user['company_id']}, {'$set': {'opps_auto_renew': body.on}})
    await audit(request, user, 'Renovação automática no pós-venda', 'ligada' if body.on else 'desligada')
    if body.on: await auto_renew(user['company'])
    return {'ok': True, 'on': body.on}

async def auto_renew(company):
    """Quem tem plano ou serviço vencendo em 15 dias ganha o card de renovação em "A contatar", com o responsável do cliente."""
    u = {'company': company, 'company_id': company['id'], 'role': 'owner', 'id': None, 'name': 'Oi Nanda'}
    rows = await run_segment(u, [Rule(field='expires_in', value=15)])
    products = {p['id']: p for p in await db.products.find({'company_id': company['id']}, {'_id': 0}).to_list(2000)}
    made = 0; t = now()
    for c in rows:
        if c.get('opt_out'): continue
        for h in [x for x in (c.get('holdings') or []) if x.get('expires_at') and t <= aware(x['expires_at']) <= t + timedelta(days=15)]:
            pid = h.get('product_id')
            if await db.opps.find_one({'company_id': company['id'], 'contact_id': c['id'], 'kind': 'renovacao', 'product_id': pid, 'closed_at': None}): continue
            p = products.get(pid) or {}
            await db.opps.insert_one({'id': uid(), 'company_id': company['id'], 'contact_id': c['id'], 'contact_name': c['name'], 'kind': 'renovacao',
                                      'product_id': pid, 'product_name': p.get('name') or h.get('name'), 'value': p.get('price'), 'due_at': h.get('expires_at'),
                                      'stage_id': 'todo', 'assigned_to': c.get('assigned_to'), 'team_id': None, 'note': '', 'created_at': now(), 'by': 'Automático', 'closed_at': None, 'auto': True})
            made += 1
    return made

_last = {}
async def tick():
    """No ciclo das automações: de 6 em 6 horas, cria os cards de renovação de quem ligou a opção."""
    t = now()
    for c in await db.companies.find({'status': 'active', 'opps_auto_renew': True}, {'_id': 0}).to_list(5000):
        if _last.get(c['id']) and t - _last[c['id']] < timedelta(hours=6): continue
        _last[c['id']] = t
        try: await auto_renew(c)
        except Exception: pass

class OppPatch(BaseModel):
    stage_id: Optional[str] = None
    assigned_to: Optional[str] = None
    note: Optional[str] = Field(default=None, max_length=500)
    unassign: bool = False

@router.patch('/opps/{oid}')
async def patch(oid: str, body: OppPatch, user=Depends(current_user)):
    o = await db.opps.find_one({**visible(user), 'id': oid}, {'_id': 0})
    if not o: raise HTTPException(404, 'Oportunidade não encontrada.')
    upd = {}
    stg = {s['id']: s for s in stages_of(user['company'])}
    if body.stage_id:
        if body.stage_id not in stg: raise HTTPException(400, 'Etapa não existe.')
        upd.update(stage_id=body.stage_id, closed_at=now() if stg[body.stage_id]['kind'] != 'open' else None)
        await note(user['company_id'], o['contact_id'], f'{user.get("impersonated_by") or user["name"]} moveu {KINDS[o["kind"]].lower()}{" de " + o["product_name"] if o.get("product_name") else ""} para "{stg[body.stage_id]["name"]}"')
    if body.assigned_to or body.unassign:
        if user['role'] == 'agent' and body.assigned_to not in (None, user['id']): raise HTTPException(403, 'Só dono e gestor passam para outra pessoa.')
        upd['assigned_to'] = None if body.unassign else body.assigned_to
    if body.note is not None: upd['note'] = body.note.strip()
    if upd: await db.opps.update_one({'id': oid}, {'$set': upd})
    return {**o, **upd}

async def on_sale(company_id, contact_id, sale):
    """Venda registrada: oportunidade aberta daquele item (ou sem item) vai para 'Renovou / comprou'."""
    pids = {i.get('product_id') for i in sale['items']}
    for o in await db.opps.find({'company_id': company_id, 'contact_id': contact_id, 'closed_at': None}, {'_id': 0}).to_list(50):
        if o.get('product_id') in pids or not o.get('product_id'):
            await db.opps.update_one({'id': o['id']}, {'$set': {'stage_id': 'won', 'closed_at': now(), 'won_value': sale['total'], 'sale_id': sale['id']}})

# ---------- renovação e upsell ----------
def terms_of(sales, products):
    """Cada compra de item com validade vira um período. Renovou = comprou de novo até 30 dias depois do fim."""
    out, cur = [], {}
    for s in sorted(sales, key=lambda x: aware(x['date'])):
        d = aware(s['date'])
        for i in s['items']:
            p = products.get(i.get('product_id')) or {}
            if not p.get('duration_days'): continue
            k = (s['contact_id'], i['product_id'])
            prev = cur.get(k)
            if prev and d <= prev['end'] + timedelta(days=30): prev['renewed'] = True
            start = max(d, prev['end']) if prev and prev['end'] > d else d
            t = {'contact_id': s['contact_id'], 'product_id': i['product_id'], 'name': p['name'], 'end': start + timedelta(days=p['duration_days'] * max(1, int(round(i.get('qty') or 1)))),
                 'value': i.get('total') or 0, 'renewed': False}
            out.append(t); cur[k] = t
    return out

@router.get('/reports/retention')
async def retention(start: Optional[str] = None, end: Optional[str] = None, user=Depends(managers)):
    from sales import period, Filters
    company = user['company']
    s0, s1, t0, t1 = period(company, Filters(start=start, end=end))
    products = {p['id']: p for p in await db.products.find({'company_id': user['company_id']}, {'_id': 0}).to_list(2000)}
    sales = await db.sales.find({'company_id': user['company_id'], 'status': 'ok'}, {'_id': 0, 'id': 1, 'contact_id': 1, 'date': 1, 'items': 1, 'total': 1}).to_list(100000)
    terms = terms_of(sales, products)
    t = now()
    due = [x for x in terms if t0 <= x['end'] < min(t1, t)]
    by = {}
    for x in due:
        b = by.setdefault(x['product_id'], {'name': x['name'], 'due': 0, 'renewed': 0, 'lost_value': 0.0})
        b['due'] += 1
        if x['renewed']: b['renewed'] += 1
        else: b['lost_value'] += x['value']
    for b in by.values(): b['rate'] = round(100 * b['renewed'] / b['due'], 1) if b['due'] else None; b['lost_value'] = round(b['lost_value'], 2)
    upcoming = {}
    last = {}
    for x in terms: last[(x['contact_id'], x['product_id'])] = x
    for x in last.values():
        if x['end'] >= t:
            for n in (30, 60, 90):
                if x['end'] <= t + timedelta(days=n): upcoming[n] = upcoming.get(n, {'count': 0, 'value': 0.0}); upcoming[n]['count'] += 1; upcoming[n]['value'] += x['value']
    for n in (30, 60, 90):
        u = upcoming.setdefault(n, {'count': 0, 'value': 0.0}); u['value'] = round(u['value'], 2)
    # upsell: de quem comprou A, quantos compraram depois um dos próximos de A
    firsts = {}
    for s in sorted(sales, key=lambda x: aware(x['date'])):
        for i in s['items']:
            if i.get('product_id'): firsts.setdefault((s['contact_id'], i['product_id']), aware(s['date']))
    ups = []
    for p in products.values():
        if not p.get('next_ids'): continue
        buyers = [cid for (cid, pid) in firsts if pid == p['id']]
        conv = [cid for cid in buyers if any((cid, n) in firsts and firsts[(cid, n)] >= firsts[(cid, p['id'])] for n in p['next_ids'])]
        if buyers: ups.append({'name': p['name'], 'next': ', '.join(products[n]['name'] for n in p['next_ids'] if n in products), 'buyers': len(buyers), 'converted': len(conv),
                               'rate': round(100 * len(conv) / len(buyers), 1)})
    ndue = len(due); nren = sum(1 for x in due if x['renewed'])
    open_opps = await db.opps.count_documents({'company_id': user['company_id'], 'closed_at': None})
    won_opps = await db.opps.find({'company_id': user['company_id'], 'stage_id': 'won', 'closed_at': {'$gte': t0, '$lt': t1}}, {'_id': 0, 'won_value': 1}).to_list(5000)
    return {'start': s0.isoformat(), 'end': s1.isoformat(), 'due': ndue, 'renewed': nren, 'rate': round(100 * nren / ndue, 1) if ndue else None,
            'lost_value': round(sum(x['value'] for x in due if not x['renewed']), 2), 'by_product': sorted(by.values(), key=lambda b: -b['due']),
            'upcoming': {str(k): v for k, v in sorted(upcoming.items())}, 'upsell': sorted(ups, key=lambda u: -u['buyers']),
            'opps_open': open_opps, 'opps_won': len(won_opps), 'opps_won_value': round(sum(x.get('won_value') or 0 for x in won_opps), 2)}
