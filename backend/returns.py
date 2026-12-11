"""Retorno do procedimento: o serviço da agenda diz em quantos dias o cliente deve voltar (revisão do Botox em 15 dias,
limpeza de pele a cada 30). A data conta do atendimento marcado como "Compareceu"; sem atendimento na agenda, conta da venda do serviço.
Quem já tem horário marcado não recebe lembrete. O envio é pela automação "Retorno do procedimento" (gatilho return_due)."""
from datetime import timedelta
from typing import Optional
from fastapi import APIRouter, Depends
from core import db, now, current_user
from whatsapp import aware
import agenda

router = APIRouter()
LOOK_BACK = timedelta(days=60)   # retorno vencido há mais tempo que isso sai da lista (vira "sem vir há muito tempo")
LOOK_AHEAD = timedelta(days=14)  # na lista geral entram os que vencem nas próximas 2 semanas

def services_with_return(settings):
    return {s['id']: s for s in settings.get('services') or [] if (s.get('return_days') or 0) > 0}

async def compute(company, contact_id: Optional[str] = None, ahead=LOOK_AHEAD):
    """Um item por cliente e serviço: o último atendimento, a data do retorno e o que aconteceu desde então."""
    cid = company['id']
    svcs = services_with_return(await agenda.settings_for(company))
    if not svcs: return []
    t = now(); far = max(s['return_days'] for s in svcs.values())
    q = {'company_id': cid, 'status': 'done', 'service_id': {'$in': list(svcs)}, 'end': {'$gte': t - timedelta(days=far) - LOOK_BACK}}
    if contact_id: q['contact_id'] = contact_id
    last = {}
    for a in await db.appointments.find(q, {'_id': 0}).to_list(20000):
        k = (a['contact_id'], a['service_id'])
        if k not in last or aware(a['end']) > aware(last[k]['end']): last[k] = a
    # sem atendimento na agenda: conta da venda do serviço (produto ligado ao serviço)
    prods = {p['id']: p['service_id'] for p in await db.products.find({'company_id': cid, 'service_id': {'$in': list(svcs)}}, {'_id': 0, 'id': 1, 'service_id': 1}).to_list(500)}
    if prods:
        sq = {'company_id': cid, 'status': 'ok', 'items.product_id': {'$in': list(prods)}, 'date': {'$gte': t - timedelta(days=far) - LOOK_BACK}}
        if contact_id: sq['contact_id'] = contact_id
        for sl in await db.sales.find(sq, {'_id': 0, 'id': 1, 'contact_id': 1, 'date': 1, 'items': 1}).to_list(20000):
            if not sl.get('contact_id'): continue
            for it in sl.get('items') or []:
                sid = prods.get(it.get('product_id'))
                if not sid: continue
                k = (sl['contact_id'], sid); d = aware(sl['date'])
                if k in last and aware(last[k]['end']) >= d - timedelta(days=1): continue  # o atendimento já conta (venda do mesmo dia)
                last[k] = {'id': sl['id'], 'contact_id': sl['contact_id'], 'service_id': sid, 'service_name': svcs[sid]['name'], 'start': d, 'end': d, 'from_sale': True}
    if not last: return []
    ids = list({k[0] for k in last})
    nxt = {}  # próximo horário marcado de cada cliente (qualquer serviço): quem já marcou não precisa de lembrete
    for a in await db.appointments.find({'company_id': cid, 'contact_id': {'$in': ids}, 'status': {'$in': agenda.ACTIVE}, 'start': {'$gt': t}},
                                        {'_id': 0, 'contact_id': 1, 'start': 1, 'service_name': 1}).sort('start', 1).to_list(20000):
        nxt.setdefault(a['contact_id'], a)
    autos = [a['id'] for a in await db.automations.find({'company_id': cid, 'trigger': 'return_due'}, {'_id': 0, 'id': 1}).to_list(50)]
    sent = {}
    if autos:
        keys = [f'{a}:{ap["id"]}' for a in autos for ap in last.values()]
        for r in await db.automation_runs.find({'key': {'$in': keys}}, {'_id': 0, 'key': 1, 'status': 1, 'at': 1, 'detail': 1, 'reply': 1}).to_list(50000):
            sent[r['key'].split(':', 1)[1]] = r
    names = {c['id']: c for c in await db.contacts.find({'company_id': cid, 'id': {'$in': ids}}, {'_id': 0, 'id': 1, 'name': 1, 'opt_out': 1, 'last_in_at': 1}).to_list(20000)}
    wait_days = await notify_days(cid)
    tz = agenda.tz_of(company); today = t.astimezone(tz).date()
    out = []
    for (ct, sid), a in last.items():
        sv = svcs[sid]; due = aware(a['end']) + timedelta(days=sv['return_days'])
        if not contact_id and (due > t + ahead or due < t - LOOK_BACK): continue
        days = (due.astimezone(tz).date() - today).days
        n = nxt.get(ct); run = sent.get(a['id'])
        st = 'marcou' if n else 'vencido' if days < 0 else 'hoje' if days == 0 else 'em_breve'
        grp, why = group_of(st, run, days, (names.get(ct) or {}).get('last_in_at'), wait_days, tz)
        out.append({'contact_id': ct, 'name': (names.get(ct) or {}).get('name') or 'Cliente', 'service_id': sid, 'service': sv['name'],
                    'price': sv.get('price'), 'return_days': sv['return_days'], 'done_at': aware(a['end']).isoformat(), 'due_at': due.isoformat(),
                    'days': days, 'status': st, 'next': {'start': aware(n['start']).isoformat(), 'service': n.get('service_name') or ''} if n else None,
                    'reminder': {'status': run['status'], 'at': aware(run['at']).isoformat(), 'detail': run.get('detail') or ''} if run else None,
                    'opt_out': bool((names.get(ct) or {}).get('opt_out')), 'appt_id': a['id'], 'from_sale': bool(a.get('from_sale')),
                    'group': grp, 'why': why})
    out.sort(key=lambda r: r['due_at'])
    return out

async def notify_days(company_id):
    """Depois de quantos dias sem resposta o retorno volta para a recepção (opção da automação; padrão 2)."""
    a = await db.automations.find_one({'company_id': company_id, 'trigger': 'return_due'}, {'_id': 0, 'notify_days': 1}, sort=[('active', -1)])
    return int((a or {}).get('notify_days') or 2)

def _ago(d):
    return 'hoje' if d <= 0 else 'ontem' if d == 1 else f'há {d} dias'

def group_of(st, run, days, last_in, wait_days, tz):
    """Em que grupo da lista o retorno fica: need (precisa de você), wait (esperando resposta), soon (ainda não é hora), done (já marcou)."""
    if st == 'marcou': return 'done', ''
    if run and run.get('status') == 'sent':
        at = aware(run['at']); ago = (now().astimezone(tz).date() - at.astimezone(tz).date()).days
        if run.get('reply') == 'no': return 'need', 'disse "agora não"'
        li = aware(last_in)
        if li and li > at:
            return ('need', 'respondeu, mas não marcou') if now() - li > timedelta(days=1) else ('wait', 'respondeu, conversa em andamento')
        if ago >= wait_days: return 'need', f'não respondeu {_ago(ago)}'
        return 'wait', f'a Nanda chamou {_ago(ago)}'
    if days < 0: return 'need', f'venceu {_ago(-days)}'
    if days == 0: return 'need', 'vence hoje'
    return 'soon', 'em 1 dia' if days == 1 else f'em {days} dias'

def week_summary(rows):
    """Para o Início: retornos que precisam de alguém do time (vencidos sem lembrete, sem resposta, disseram "agora não")."""
    w = [r for r in rows if r.get('group') == 'need' and r['days'] >= -30 and not r['opt_out']]
    return len(w), round(sum(r['price'] or 0 for r in w), 2)

@router.get('/returns')
async def list_returns(contact_id: Optional[str] = None, user=Depends(current_user)):
    rows = await compute(user['company'], contact_id)
    n, v = week_summary(rows)
    return {'items': rows, 'week': n, 'week_value': v, 'configured': bool(services_with_return(await agenda.settings_for(user['company'])))}


async def notify_silent():
    """Retorno chamado e sem resposta há N dias (padrão 2): vira tarefa para quem cuida da conversa, ou para o dono.
    A Nanda não manda segunda mensagem sozinha. Uma tarefa por envio."""
    from core import uid
    for a in await db.automations.find({'trigger': 'return_due', 'active': True}, {'_id': 0}).to_list(2000):
        if a.get('notify_no_reply') is False: continue
        wait = timedelta(days=int(a.get('notify_days') or 2))
        runs = await db.automation_runs.find({'automation_id': a['id'], 'status': 'sent', 'task_id': {'$exists': False}, 'reply': {'$exists': False},
                                              'at': {'$lte': now() - wait, '$gte': now() - wait - timedelta(days=5)}}, {'_id': 0}).to_list(500)
        for r in runs:
            c = await db.contacts.find_one({'id': r['contact_id']}, {'_id': 0, 'id': 1, 'name': 1, 'last_in_at': 1, 'assigned_to': 1, 'opt_out': 1})
            li = aware((c or {}).get('last_in_at'))
            booked = await db.appointments.find_one({'company_id': a['company_id'], 'contact_id': r['contact_id'], 'status': {'$in': agenda.ACTIVE}, 'start': {'$gt': now()}}, {'_id': 1})
            if not c or c.get('opt_out') or booked or (li and li > aware(r['at'])):
                await db.automation_runs.update_one({'key': r['key']}, {'$set': {'task_id': None}}); continue
            owner = await db.users.find_one({'id': c.get('assigned_to'), 'company_id': a['company_id'], 'active': {'$ne': False}}, {'_id': 0, 'id': 1, 'name': 1}) if c.get('assigned_to') else None
            owner = owner or await db.users.find_one({'company_id': a['company_id'], 'role': 'owner'}, {'_id': 0, 'id': 1, 'name': 1})
            if not owner: continue
            first = (c.get('name') or 'Cliente').split(' ')[0]
            t = {'id': uid(), 'company_id': a['company_id'], 'title': f"{first} não respondeu o retorno do {r.get('service') or 'procedimento'}", 'kind': 'mensagem',
                 'due_at': now(), 'contact_id': c['id'], 'contact_name': c.get('name') or '', 'owner_id': owner['id'], 'owner_name': owner['name'],
                 'remind_min': 0, 'source': 'nanda', 'reason': 'Retorno sem resposta', 'value': r.get('price'), 'done_at': None, 'created_by': None, 'created_at': now()}
            await db.tasks.insert_one(t.copy())
            await db.automation_runs.update_one({'key': r['key']}, {'$set': {'task_id': t['id']}})
