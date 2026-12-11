"""Retorno do procedimento: o serviço da agenda diz em quantos dias o cliente deve voltar (revisão do Botox em 15 dias,
limpeza de pele a cada 30). A data conta do atendimento marcado como "Compareceu". Quem já tem horário marcado não entra na lista
nem recebe lembrete. O envio é pela automação "Retorno do procedimento" (gatilho return_due)."""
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
        for r in await db.automation_runs.find({'key': {'$in': keys}}, {'_id': 0, 'key': 1, 'status': 1, 'at': 1, 'detail': 1}).to_list(50000):
            sent[r['key'].split(':', 1)[1]] = r
    names = {c['id']: c for c in await db.contacts.find({'company_id': cid, 'id': {'$in': ids}}, {'_id': 0, 'id': 1, 'name': 1, 'opt_out': 1}).to_list(20000)}
    tz = agenda.tz_of(company); today = t.astimezone(tz).date()
    out = []
    for (ct, sid), a in last.items():
        sv = svcs[sid]; due = aware(a['end']) + timedelta(days=sv['return_days'])
        if not contact_id and (due > t + ahead or due < t - LOOK_BACK): continue
        days = (due.astimezone(tz).date() - today).days
        n = nxt.get(ct); run = sent.get(a['id'])
        st = 'marcou' if n else 'vencido' if days < 0 else 'hoje' if days == 0 else 'em_breve'
        out.append({'contact_id': ct, 'name': (names.get(ct) or {}).get('name') or 'Cliente', 'service_id': sid, 'service': sv['name'],
                    'price': sv.get('price'), 'return_days': sv['return_days'], 'done_at': aware(a['end']).isoformat(), 'due_at': due.isoformat(),
                    'days': days, 'status': st, 'next': {'start': aware(n['start']).isoformat(), 'service': n.get('service_name') or ''} if n else None,
                    'reminder': {'status': run['status'], 'at': aware(run['at']).isoformat(), 'detail': run.get('detail') or ''} if run else None,
                    'opt_out': bool((names.get(ct) or {}).get('opt_out')), 'appt_id': a['id']})
    out.sort(key=lambda r: r['due_at'])
    return out

def week_summary(rows):
    """Para o Início: retornos sem horário marcado, vencidos há até 7 dias ou vencendo nos próximos 7."""
    w = [r for r in rows if r['status'] != 'marcou' and -7 <= r['days'] <= 7 and not r['opt_out']]
    return len(w), round(sum(r['price'] or 0 for r in w), 2)

@router.get('/returns')
async def list_returns(contact_id: Optional[str] = None, user=Depends(current_user)):
    rows = await compute(user['company'], contact_id)
    n, v = week_summary(rows)
    return {'items': rows, 'week': n, 'week_value': v, 'configured': bool(services_with_return(await agenda.settings_for(user['company'])))}
