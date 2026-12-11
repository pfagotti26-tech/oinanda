"""Etapa 5 — Agenda.

Serviços (ex.: aula experimental, avaliação), horário de funcionamento por dia da semana e agendamentos.
A Nanda oferece horários livres e marca sozinha (se o dono permitir). Horários ocupados no Google Agenda
também bloqueiam. Ao agendar, o contato pode andar para uma etapa do funil escolhida pelo dono.
Horários guardados em UTC; a empresa enxerga no fuso dela (padrão America/Sao_Paulo).
"""
from datetime import datetime, timedelta, time as dtime
from zoneinfo import ZoneInfo
from typing import Optional, List, Literal, Dict
from fastapi import APIRouter, Request, Depends, HTTPException
from pydantic import BaseModel, Field
from core import db, now, uid, audit, current_user, managers
from whatsapp import get_contact, note, aware
import gcal

router = APIRouter()
WEEK = ['seg', 'ter', 'qua', 'qui', 'sex', 'sáb', 'dom']
STATUS = {'scheduled': 'Agendado', 'confirmed': 'Confirmado', 'arrived': 'Chegou', 'in_service': 'Em atendimento', 'done': 'Compareceu', 'no_show': 'Faltou', 'canceled': 'Cancelado'}
ACTIVE = ['scheduled', 'confirmed']            # ainda vai acontecer: lembrete, "já marcou", remarcar
OCCUPY = ACTIVE + ['arrived', 'in_service']   # ocupa o horário (a paciente já está na clínica)
STAMP = {'confirmed': 'confirmed_at', 'arrived': 'arrived_at', 'in_service': 'started_at', 'done': 'done_at', 'canceled': 'canceled_at', 'no_show': 'no_show_at'}

def default_settings(segment):
    from niches import niche
    svc = niche(segment)['service']
    week = [['09:00', '18:00']]
    return {'services': [{'id': uid()[:8], 'name': svc[0], 'duration': svc[1], 'capacity': svc[2], 'price': None}],
            'hours': {'0': week, '1': week, '2': week, '3': week, '4': week, '5': [['09:00', '13:00']], '6': []},
            'step': 30, 'min_notice_hours': 2, 'days_ahead': 14, 'nanda_books': True, 'stage_on_book': None, 'pros': []}

async def settings_for(company):
    s = await db.agenda_settings.find_one({'company_id': company['id']}, {'_id': 0})
    if not s:
        s = {'company_id': company['id'], **default_settings(company.get('segment')), 'hours_set': False}
        from funnel import stages_for
        marcada = next((x for x in await stages_for(company) if 'marcad' in x['name'].lower()), None)
        if marcada: s['stage_on_book'] = marcada['id']
        await db.agenda_settings.update_one({'company_id': company['id']}, {'$setOnInsert': s}, upsert=True)
        s = await db.agenda_settings.find_one({'company_id': company['id']}, {'_id': 0})
    # ficha incompleta (gravada pela metade): completa com o padrão para a Agenda e as Automações não quebrarem
    miss = {k: v for k, v in default_settings(company.get('segment')).items() if k not in s or (k in ('services', 'hours') and not isinstance(s.get(k), (list, dict)))}
    if miss:
        await db.agenda_settings.update_one({'company_id': company['id']}, {'$set': miss}); s = {**s, **miss}
    return s

def tz_of(company): return ZoneInfo(company.get('timezone') or 'America/Sao_Paulo')

def overlaps(a0, a1, b0, b1): return a0 < b1 and b0 < a1

async def taken(company_id, start, end, skip_id=None):
    q = {'company_id': company_id, 'status': {'$in': OCCUPY}, 'start': {'$lt': end}, 'end': {'$gt': start}}
    rows = await db.appointments.find(q, {'_id': 0, 'id': 1, 'start': 1, 'end': 1, 'pro_id': 1}).to_list(2000)
    out = [(aware(r['start']), aware(r['end']), r.get('pro_id')) for r in rows if r['id'] != skip_id]
    for b in await db.agenda_blocks.find({'company_id': company_id, 'start': {'$lt': end}, 'end': {'$gt': start}}, {'_id': 0}).to_list(500):
        out.append((aware(b['start']), aware(b['end']), b.get('pro_id') or '*'))  # bloqueio: folga, férias, almoço, feriado
    return out

# ---------- unidades (opcional: clínica com mais de um endereço) ----------
# Cada unidade tem endereço, horário e as salas dela. O turno da escala diz em qual unidade a profissional está.
# Sem unidades cadastradas, nada muda.
def units_of(s): return [u for u in (s.get('units') or []) if u.get('active', True)]

def unit_of(s, unit_id): return next((u for u in units_of(s) if u['id'] == unit_id), None)

def turn_unit(pro, t):
    """Unidade do turno da profissional neste horário (escala). None = não disse."""
    day = ((pro or {}).get('sched') or {}).get(str(t.weekday())) or {}
    hm = f'{t:%H:%M}'
    for x in day.get('turns') or []:
        if (x.get('a') or '') <= hm < (x.get('b') or ''): return x.get('unit')
    return None

def unit_rooms(s, u):
    return [r for r in (s.get('rooms') or []) if r['id'] in (u.get('rooms') or [])] if u and u.get('rooms') else None

def unit_for(s, pro, t, room=None, unit_id=None):
    """Em qual unidade é o atendimento: a pedida, a do turno da profissional, a da sala ou a única aberta nesse horário."""
    us = units_of(s)
    if not us: return None
    if unit_id: return unit_of(s, unit_id)
    tu = turn_unit(pro, t)
    if tu and unit_of(s, tu): return unit_of(s, tu)
    if room:
        u = next((u for u in us if room['id'] in (u.get('rooms') or [])), None)
        if u: return u
    open_ = [u for u in us if in_hours(u.get('hours') or s['hours'], t, timedelta(minutes=1))]
    return open_[0] if open_ else us[0]

# ---------- salas e aparelhos (opcional) ----------
# A sala diz quais serviços acontecem nela (vazio = qualquer um); o aparelho diz quais serviços o usam e quantos existem.
# Horário livre = profissional livre + uma sala que serve livre + aparelho com unidade livre, contando a limpeza da sala.
def rooms_for(s, service_id):
    return [r for r in (s.get('rooms') or []) if not r.get('services') or service_id in r['services']]

def devices_for(s, service_id):
    return [d for d in (s.get('devices') or []) if service_id in (d.get('services') or [])]

def cleanup_of(s, service_id):
    sv = next((x for x in s.get('services') or [] if x['id'] == service_id), None)
    return timedelta(minutes=(sv or {}).get('cleanup') or 0)

async def res_taken(company_id, s, start, end, skip_id=None):
    """Uso de salas e aparelhos no período: [(início, fim + limpeza, sala, serviço, fim)]. A limpeza prende a sala, não o aparelho."""
    if not s.get('rooms') and not s.get('devices'): return []
    q = {'company_id': company_id, 'status': {'$in': OCCUPY}, 'start': {'$lt': end}, 'end': {'$gt': start - timedelta(hours=3)}}
    rows = await db.appointments.find(q, {'_id': 0, 'id': 1, 'start': 1, 'end': 1, 'room_id': 1, 'service_id': 1}).to_list(3000)
    return [(aware(r['start']), aware(r['end']) + cleanup_of(s, r.get('service_id')), r.get('room_id'), r.get('service_id'), aware(r['end'])) for r in rows if r['id'] != skip_id]

def free_rooms(s, sv, t, dur, used, unit=None):
    """Salas que servem para o serviço e estão livres em [t, t+dur+limpeza). None = clínica sem salas cadastradas."""
    if not s.get('rooms'): return None
    span = t + dur + timedelta(minutes=sv.get('cleanup') or 0)
    ur = unit_rooms(s, unit); ids = {r['id'] for r in ur} if ur is not None else None
    return [r for r in rooms_for(s, sv['id']) if (ids is None or r['id'] in ids) and not any(x[2] == r['id'] and overlaps(t, span, x[0], x[1]) for x in used)]

def devices_ok(s, sv, t, dur, used):
    for d in devices_for(s, sv['id']):
        n = sum(1 for x in used if x[3] in (d.get('services') or []) and overlaps(t, t + dur, x[0], x[4]))
        if n >= (d.get('qty') or 1): return False
    return True

def res_ok(s, sv, t, dur, used, unit=None):
    fr = free_rooms(s, sv, t, dur, used, unit)
    return (fr is None or bool(fr)) and devices_ok(s, sv, t, dur, used)

def pref_room(pro, start):
    """Sala preferida da profissional no turno que cobre este horário (escala da semana)."""
    day = ((pro or {}).get('sched') or {}).get(str(start.weekday())) or {}
    hm = f'{start:%H:%M}'
    for t in day.get('turns') or []:
        if t.get('room') and (t.get('a') or '') <= hm < (t.get('b') or ''): return t['room']
    return None

async def pick_room(company, s, sv, start, skip_id=None, strict=True, pro=None, unit=None):
    """Sala para o atendimento: a preferida da profissional se estiver livre; senão a livre que serve, a menos usada no dia. Sem salas cadastradas: None."""
    if not s.get('rooms'): return None
    dur = timedelta(minutes=sv['duration'])
    day0 = datetime.combine(start.date(), dtime(0), start.tzinfo).astimezone(ZoneInfo('UTC'))
    used = await res_taken(company['id'], s, day0, day0 + timedelta(days=1), skip_id)
    fr = free_rooms(s, sv, start, dur, used, unit)
    if not fr:
        if strict: raise HTTPException(409, 'Nenhuma sala livre para esse serviço nesse horário.')
        return None
    pr = pref_room(pro, start)
    if pr and any(r['id'] == pr for r in fr): return next(r for r in fr if r['id'] == pr)
    return min(fr, key=lambda r: sum(1 for x in used if x[2] == r['id']))

# ---------- profissionais (opcional) ----------
def pros_for(s, service_id):
    """Profissionais ativos que fazem este serviço. Lista vazia = a agenda funciona por vagas, como sempre."""
    return [p for p in (s.get('pros') or []) if p.get('active', True) and (not p.get('services') or service_id in p['services'])]

def pro_of(s, pro_id):
    return next((p for p in (s.get('pros') or []) if p['id'] == pro_id), None)

def in_hours(hours, t, dur):
    """O intervalo [t, t+dur) cabe num horário de trabalho desse dia?"""
    d = t.date()
    for a, b in (hours or {}).get(str(d.weekday()), []):
        o = datetime.combine(d, dtime.fromisoformat(a), t.tzinfo); e = datetime.combine(d, dtime.fromisoformat(b), t.tzinfo)
        if o <= t and t + dur <= e: return True
    return False

def pros_free_at(s, pros, t, dur, booked):
    """Quais destes profissionais estão livres em t (horário próprio + sem agendamento em cima). Agendamentos sem profissional ocupam um lugar."""
    avail = [p for p in pros if in_hours(p.get('hours') or s['hours'], t, dur) and not any(x[2] in (p['id'], '*') and overlaps(t, t + dur, x[0], x[1]) for x in booked)]
    anon = sum(1 for x in booked if x[2] is None and overlaps(t, t + dur, x[0], x[1]))
    return avail[:max(0, len(avail) - anon)]

async def free_slots(company, service, day_from, days, limit_per_day=None, pro_id=None, unit_id=None):
    """Horários livres de um serviço. Devolve {data_local: [datetime_local, ...]}.
    Com profissionais cadastrados, livre = algum profissional que faz o serviço está livre (ou o pedido, se pro_id vier)."""
    s = await settings_for(company); tz = tz_of(company)
    dur = timedelta(minutes=service['duration']); step = timedelta(minutes=s.get('step') or 30)
    earliest = now() + timedelta(hours=s.get('min_notice_hours') or 0)
    start_utc = datetime.combine(day_from, dtime(0), tz).astimezone(ZoneInfo('UTC'))
    end_utc = start_utc + timedelta(days=days + 1)
    booked = await taken(company['id'], start_utc, end_utc)
    gbusy = await gcal.busy(company['id'], start_utc, end_utc)
    import icsfeed
    gbusy = list(gbusy) + await icsfeed.busy(company['id'], start_utc, end_utc)
    pros = pros_for(s, service['id'])
    if pro_id: pros = [p for p in pros if p['id'] == pro_id]
    if pro_id and not pros: return {}
    used = await res_taken(company['id'], s, start_utc, end_utc)
    out = {}
    us = units_of(s); U = [unit_of(s, unit_id)] if unit_id and unit_of(s, unit_id) else us
    for i in range(days):
        d = day_from + timedelta(days=i)
        ranges = sorted({tuple(r) for u in U for r in (u.get('hours') or s['hours']).get(str(d.weekday()), [])}) if us else s['hours'].get(str(d.weekday()), [])
        for a, b in ranges:
            t = datetime.combine(d, dtime.fromisoformat(a), tz); stop = datetime.combine(d, dtime.fromisoformat(b), tz)
            while t + dur <= stop:
                if t >= earliest and not any(overlaps(t, t + dur, x[0], x[1]) for x in gbusy):
                    if pros:
                        pp = pros
                        if us:  # com unidades: a profissional precisa estar (pela escala) numa unidade aberta agora
                            pp = [p for p in pros if (lambda tu: (tu in [u['id'] for u in U]) if tu else True)(turn_unit(p, t))]
                        ok = bool(pros_free_at(s, pp, t, dur, booked))
                    else: ok = not any(x[2] is not None for x in booked if overlaps(t, t + dur, x[0], x[1])) and sum(1 for x in booked if x[2] is None and overlaps(t, t + dur, x[0], x[1])) < (service.get('capacity') or 1)
                    if ok and us and not any(in_hours(u.get('hours') or s['hours'], t, dur) and (not used or res_ok(s, service, t, dur, used, u)) for u in U): ok = False
                    elif ok and used and not us and not res_ok(s, service, t, dur, used): ok = False
                    if ok: out.setdefault(d.isoformat(), []).append(t)
                t += step
        if limit_per_day and d.isoformat() in out: out[d.isoformat()] = spread(out[d.isoformat()], limit_per_day)
    return out

async def pick_pro(company, s, service, start, pro_id=None, skip_id=None):
    """Quem atende neste horário: o pedido (se estiver livre) ou o que tem menos agendamentos no dia. None = agenda sem profissionais."""
    pros = pros_for(s, service['id'])
    if not pros:
        if pro_id and pro_of(s, pro_id): return pro_of(s, pro_id)  # profissional que não faz o serviço, mas o gestor escolheu
        return None
    dur = timedelta(minutes=service['duration'])
    day0 = datetime.combine(start.date(), dtime(0), start.tzinfo).astimezone(ZoneInfo('UTC'))
    booked = await taken(company['id'], day0, day0 + timedelta(days=1), skip_id=skip_id)
    if pro_id:
        p = pro_of(s, pro_id)
        if not p: raise HTTPException(400, 'Profissional não encontrado.')
        if p not in pros_free_at(s, [p], start, dur, booked): raise HTTPException(409, f'{p["name"]} não está livre nesse horário.')
        return p
    free = pros_free_at(s, pros, start, dur, booked)
    if not free: raise HTTPException(409, 'Esse horário não está livre.')
    load = {p['id']: sum(1 for x in booked if x[2] == p['id']) for p in free}
    return min(free, key=lambda p: load[p['id']])

def ranges_text(ts, step):
    """Horários livres de forma compacta e completa: "09:00 às 12:30, 15:00, 16:30 às 19:00".
    Antes a Nanda via só 6 horários espalhados por dia e dizia "não tenho" para um horário livre."""
    if not ts: return 'nenhum'
    out, a, b = [], ts[0], ts[0]
    for t in ts[1:]:
        if (t - b) == timedelta(minutes=step): b = t; continue
        out.append(a if a == b else (a, b)); a = b = t
    out.append(a if a == b else (a, b))
    return ', '.join(f'{x:%H:%M}' if not isinstance(x, tuple) else (f'{x[0]:%H:%M} ou {x[1]:%H:%M}' if (x[1] - x[0]) == timedelta(minutes=step) else f'{x[0]:%H:%M} às {x[1]:%H:%M}') for x in out)

def spread(items, k):
    if len(items) <= k: return items
    return [items[round(i * (len(items) - 1) / (k - 1))] for i in range(k)]

def service_of(s, service_id):
    sv = next((x for x in s['services'] if x['id'] == service_id), None)
    if not sv: raise HTTPException(400, 'Serviço não encontrado.')
    return sv

def appt_out(a, tz):
    a = {k: v for k, v in a.items() if k != '_id'}
    a['start'] = aware(a['start']).astimezone(tz).isoformat(); a['end'] = aware(a['end']).astimezone(tz).isoformat()
    a['status_label'] = STATUS.get(a.get('status'))
    return a

async def book(company, contact, service_id, start_local, by_id, by_name, notes=None, check=True, pro_id=None, unit_id=None):
    """Cria o agendamento conferindo se o horário ainda está livre (e com quem, se houver profissionais)."""
    s = await settings_for(company); tz = tz_of(company)
    sv = service_of(s, service_id)
    start = start_local if start_local.tzinfo else start_local.replace(tzinfo=tz)
    start = start.astimezone(tz)
    end = start + timedelta(minutes=sv['duration'])
    pro = None
    if check:
        free = await free_slots(company, sv, start.date(), 1, pro_id=pro_id, unit_id=unit_id)
        if start not in free.get(start.date().isoformat(), []):
            p = pro_of(s, pro_id) if pro_id else None
            raise HTTPException(409, f'{p["name"]} não está livre nesse horário.' if p else 'Esse horário não está livre.')
        pro = await pick_pro(company, s, sv, start, pro_id)
    elif pro_id: pro = pro_of(s, pro_id)
    un = unit_for(s, pro, start, unit_id=unit_id)
    room = await pick_room(company, s, sv, start, strict=check, pro=pro, unit=un)
    if un and room and room['id'] not in (un.get('rooms') or [room['id']]): un = unit_for(s, pro, start, room)
    a = {'id': uid(), 'company_id': company['id'], 'contact_id': contact['id'], 'contact_name': contact.get('name'), 'contact_phone': contact.get('wa_id'),
         'service_id': sv['id'], 'service_name': sv['name'], 'start': start.astimezone(ZoneInfo('UTC')), 'end': end.astimezone(ZoneInfo('UTC')),
         'pro_id': pro['id'] if pro else None, 'pro_name': pro['name'] if pro else None,
         'room_id': room['id'] if room else None, 'room_name': room['name'] if room else None,
         'unit_id': un['id'] if un else None, 'unit_name': un['name'] if un else None, 'unit_address': (un or {}).get('address') or None,
         'status': 'scheduled', 'notes': notes, 'by_id': by_id, 'by': by_name, 'created_at': now()}
    await db.appointments.insert_one(a.copy())
    when = start
    await note(company['id'], contact['id'], f'{by_name} agendou {sv["name"]} para {WEEK[when.weekday()]} {when:%d/%m às %H:%M}' + (f' com {pro["name"]}' if pro else ''))
    if s.get('stage_on_book'):
        from funnel import stages_for, move_stage
        stages = await stages_for(company)
        if any(x['id'] == s['stage_on_book'] for x in stages):
            await move_stage(company, contact, s['stage_on_book'], by_name, stages)
    try:
        import temperature; await temperature.save(contact['id'], 'quente', 'tem horário marcado', 'agenda', contact)
    except Exception: pass
    await gcal.sync_event(a)
    return a

async def upcoming_for(company_id, contact_id):
    return await db.appointments.find({'company_id': company_id, 'contact_id': contact_id, 'status': {'$in': ACTIVE}, 'start': {'$gte': now()}},
                                      {'_id': 0}).sort('start', 1).to_list(5)

async def nanda_context(company):
    """Texto com serviços e horários livres dos próximos dias, para a Nanda oferecer."""
    s = await settings_for(company)
    if not s.get('nanda_books') or not s.get('services'): return None, s
    tz = tz_of(company); today = now().astimezone(tz).date()
    lines = []
    for sv in [x for x in s['services'] if not x.get('internal')]:  # serviço interno (onboarding do Oi Nanda) a Nanda não oferece
        free = await free_slots(company, sv, today, min(s.get('days_ahead') or 7, 6))
        step = s.get('step') or 30
        days = [f'{WEEK[datetime.fromisoformat(d).weekday()]} {datetime.fromisoformat(d):%d/%m}: ' + ranges_text(ts, step) for d, ts in free.items()]
        price = f', R$ {sv["price"]:.0f}'.replace('.', ',') if sv.get('price') else ''
        lines.append(f'- {sv["name"]} (id {sv["id"]}, {sv["duration"]} min{price})\n  ' + ('\n  '.join(days) if days else 'sem horários livres nos próximos dias'))
    us = units_of(s)
    if len(us) > 1:
        lines.append('UNIDADES (a clínica tem mais de um endereço: pergunte em qual a pessoa prefere, ofereça só os horários dela, preencha "unit_id" no book e diga o endereço ao confirmar):')
        for u in us:
            lines.append(f'- {u["name"]} (unit_id {u["id"]}){" · " + u["address"] if u.get("address") else ""}')
            for sv in [x for x in s['services'] if not x.get('internal')]:
                free = await free_slots(company, sv, today, min(s.get('days_ahead') or 7, 6), unit_id=u['id'])
                days = [f'{WEEK[datetime.fromisoformat(d).weekday()]} {datetime.fromisoformat(d):%d/%m}: ' + ranges_text(ts, s.get('step') or 30) for d, ts in free.items()]
                lines.append(f'  {sv["name"]}: ' + ('; '.join(days) if days else 'sem horários livres nos próximos dias'))
    pros = [p for p in (s.get('pros') or []) if p.get('active', True)]
    if pros:
        lines.append('PROFISSIONAIS (se o cliente pedir alguém, ofereça só os horários dessa pessoa e preencha "pro_id" no book; se não pedir, deixe pro_id null que o sistema escolhe quem está livre):')
        for p in pros:
            svs = [x for x in s['services'] if not p.get('services') or x['id'] in p['services']]
            if not svs: continue
            sv = max(svs, key=lambda x: x['duration'])  # o mais longo: toda faixa listada serve para qualquer serviço dessa pessoa
            free = await free_slots(company, sv, today, min(s.get('days_ahead') or 7, 6), pro_id=p['id'])
            days = [f'{WEEK[datetime.fromisoformat(d).weekday()]} {datetime.fromisoformat(d):%d/%m}: ' + ranges_text(ts, s.get('step') or 30) for d, ts in free.items()]
            faz = '' if not p.get('services') or len(p['services']) == len(s['services']) else ' · faz: ' + ', '.join(x['name'] for x in svs)
            lines.append(f'- {p["name"]} (pro_id {p["id"]}{faz})\n  ' + ('\n  '.join(days) if days else 'sem horários livres nos próximos dias'))
    return '\n'.join(lines), s

async def merge_services(company, items):
    """Serviços com duração contados no "Ensinar a Nanda" entram na agenda (um lugar só: o catálogo e a agenda usam a mesma lista).
    items: [{'name', 'mins', 'price'}]. Mesmo nome atualiza; novo entra, até 20."""
    s = await settings_for(company); svs = [dict(x) for x in s.get('services') or []]; changed = False
    for i in items:
        nm = str(i.get('name') or '').strip()[:80]
        if not nm or not i.get('mins'): continue
        ex = next((x for x in svs if x['name'].strip().lower() == nm.lower()), None)
        if ex:
            ex['duration'] = int(i['mins'])
            if i.get('price') is not None: ex['price'] = i['price']
            changed = True
        elif len(svs) < 20:
            svs.append({'id': uid()[:8], 'name': nm, 'duration': int(i['mins']), 'capacity': 1, 'price': i.get('price')}); changed = True
    if changed: await db.agenda_settings.update_one({'company_id': company['id']}, {'$set': {'services': svs}})
    return changed

async def set_hours_from_grid(company, grid):
    """O horário contado no "Ensinar a Nanda" vira o horário oficial (agenda e aviso de fora do horário)."""
    await settings_for(company)
    hours = {str(i): [] for i in range(7)}
    for g in grid or []:
        a, b = str(g.get('from') or '')[:5], str(g.get('to') or '')[:5]
        try:
            if dtime.fromisoformat(a) >= dtime.fromisoformat(b): continue
        except ValueError: continue
        for d in g.get('days') or []:
            if 0 <= int(d) <= 6: hours[str(int(d))].append([a, b])
    if any(hours.values()):
        await db.agenda_settings.update_one({'company_id': company['id']}, {'$set': {'hours': hours, 'hours_set': True}})

async def hours_text(company):
    """Horário oficial em uma linha, para a Nanda: "seg a sex 09:00 às 18:00; sáb 09:00 às 13:00; dom fechado"."""
    s = await db.agenda_settings.find_one({'company_id': company['id']}, {'_id': 0, 'hours': 1, 'hours_set': 1})
    if not s or not s.get('hours_set') or not s.get('hours'): return ''
    h = s['hours']; parts = []; i = 0
    while i < 7:
        r = '; '.join(f'{a} às {b}' for a, b in (h.get(str(i)) or []))
        j = i
        while j + 1 < 7 and '; '.join(f'{a} às {b}' for a, b in (h.get(str(j + 1)) or [])) == r: j += 1
        dias = WEEK[i] if i == j else f'{WEEK[i]} a {WEEK[j]}'
        parts.append(f'{dias} {r or "fechado"}'); i = j + 1
    return '; '.join(parts)

# ---------- configuração ----------
class ServiceIn(BaseModel):
    id: Optional[str] = None
    name: str = Field(min_length=1, max_length=60)
    duration: int = Field(ge=10, le=600)
    capacity: int = Field(default=1, ge=1, le=200)
    price: Optional[float] = Field(default=None, ge=0)
    return_days: Optional[int] = Field(default=None, ge=0, le=730)  # retorno: o cliente volta em X dias (0 ou vazio = sem retorno)
    cleanup: Optional[int] = Field(default=None, ge=0, le=120)      # minutos de limpeza da sala depois do atendimento

class RoomIn(BaseModel):
    id: Optional[str] = None
    name: str = Field(min_length=1, max_length=40)
    services: List[str] = Field(default_factory=list, max_length=40)  # vazio = qualquer serviço

class UnitIn(BaseModel):
    id: Optional[str] = None
    name: str = Field(min_length=1, max_length=40)
    address: str = Field(default='', max_length=160)
    color: Optional[str] = Field(default=None, pattern=r'^#[0-9a-fA-F]{6}$')
    hours: Optional[Dict[str, List[List[str]]]] = None   # None = horário da clínica
    rooms: List[str] = Field(default_factory=list, max_length=30)
    active: bool = True

class DeviceIn(BaseModel):
    id: Optional[str] = None
    name: str = Field(min_length=1, max_length=40)
    qty: int = Field(default=1, ge=1, le=50)
    services: List[str] = Field(default_factory=list, max_length=40)

class ProIn(BaseModel):
    id: Optional[str] = None
    name: str = Field(min_length=1, max_length=40)
    user_id: Optional[str] = None           # alguém do time (conta nas metas por pessoa)
    color: Optional[str] = Field(default=None, pattern=r'^#[0-9a-fA-F]{6}$')
    services: List[str] = Field(default_factory=list, max_length=20)  # vazio = todos
    hours: Optional[Dict[str, List[List[str]]]] = None               # None = horário da empresa
    sched: Optional[Dict[str, Dict[str, List[Dict[str, Optional[str]]]]]] = None  # escala do dia: turnos (com sala preferida) e pausas; 'hours' é o resultado
    active: bool = True

class SettingsIn(BaseModel):
    services: Optional[List[ServiceIn]] = Field(default=None, max_length=20)
    pros: Optional[List[ProIn]] = Field(default=None, max_length=50)
    rooms: Optional[List[RoomIn]] = Field(default=None, max_length=30)
    devices: Optional[List[DeviceIn]] = Field(default=None, max_length=30)
    units: Optional[List[UnitIn]] = Field(default=None, max_length=20)
    hours: Optional[Dict[str, List[List[str]]]] = None
    step: Optional[int] = Field(default=None, ge=5, le=240)
    min_notice_hours: Optional[int] = Field(default=None, ge=0, le=168)
    days_ahead: Optional[int] = Field(default=None, ge=1, le=90)
    nanda_books: Optional[bool] = None
    stage_on_book: Optional[str] = None

@router.get('/agenda/settings')
async def get_settings(user=Depends(current_user)):
    s = await settings_for(user['company']); s['google'] = await gcal.status(user)
    import icsfeed
    s['ical'] = await icsfeed.status(user['company'])
    return s

@router.put('/agenda/settings')
async def put_settings(body: SettingsIn, request: Request, user=Depends(managers)):
    upd = body.model_dump(exclude_none=True)
    if 'services' in upd:
        upd['services'] = [{**sv, 'id': sv.get('id') or uid()[:8], 'name': sv['name'].strip()} for sv in upd['services']]
    for k in ('rooms', 'devices', 'units'):
        if k in upd: upd[k] = [{**x, 'id': x.get('id') or uid()[:8], 'name': x['name'].strip()} for x in upd[k]]
    def check_hours(h):
        for k, ranges in h.items():
            if k not in [str(i) for i in range(7)]: raise HTTPException(400, 'Dia da semana inválido.')
            for r in ranges:
                try: a, b = dtime.fromisoformat(r[0]), dtime.fromisoformat(r[1])
                except (ValueError, IndexError): raise HTTPException(400, 'Horário inválido. Use 09:00.')
                if a >= b: raise HTTPException(400, f'No {WEEK[int(k)]}, o fim precisa ser depois do início.')
    if 'hours' in upd:
        check_hours(upd['hours'])
        upd['hours_set'] = True  # a partir daqui o "chegou fora do horário" vale
    if 'pros' in upd:
        PAL = ['#2A9D8F', '#E76F51', '#5B7DB1', '#C77DFF', '#E9A23B', '#3A86FF', '#8AC926', '#FF6B9D']
        out = []
        for i, p in enumerate(upd['pros']):
            if p.get('hours') is not None: check_hours(p['hours'])
            out.append({**p, 'id': p.get('id') or uid()[:8], 'name': p['name'].strip(), 'color': p.get('color') or PAL[i % len(PAL)]})
        if len({p['name'].lower() for p in out}) < len(out): raise HTTPException(400, 'Dois profissionais com o mesmo nome.')
        upd['pros'] = out
    if 'stage_on_book' in body.model_fields_set and body.stage_on_book in ('', None): upd['stage_on_book'] = None
    await settings_for(user['company'])
    await db.agenda_settings.update_one({'company_id': user['company_id']}, {'$set': upd})
    await audit(request, user, 'Ajustou a agenda', ', '.join(upd))
    return await get_settings(user)

# ---------- horários e agendamentos ----------
@router.get('/agenda/slots')
async def slots(service_id: str, date: str, pro_id: Optional[str] = None, unit_id: Optional[str] = None, user=Depends(current_user)):
    s = await settings_for(user['company']); sv = service_of(s, service_id)
    try: d = datetime.fromisoformat(date).date()
    except ValueError: raise HTTPException(400, 'Data inválida.')
    free = await free_slots(user['company'], sv, d, 1, pro_id=pro_id or None, unit_id=unit_id or None)
    return [t.strftime('%H:%M') for t in free.get(d.isoformat(), [])]

@router.get('/appointments')
async def appointments(start: str, end: str, user=Depends(current_user)):
    tz = tz_of(user['company'])
    try:
        a = datetime.combine(datetime.fromisoformat(start).date(), dtime(0), tz); b = datetime.combine(datetime.fromisoformat(end).date(), dtime(0), tz) + timedelta(days=1)
    except ValueError: raise HTTPException(400, 'Período inválido.')
    q = {'company_id': user['company_id'], 'start': {'$gte': a.astimezone(ZoneInfo('UTC')), '$lt': b.astimezone(ZoneInfo('UTC'))}}
    if user['role'] == 'agent':
        mine = [c['id'] for c in await db.contacts.find({'company_id': user['company_id'], 'assigned_to': {'$in': [None, user['id']]}}, {'_id': 0, 'id': 1}).to_list(5000)]
        q['contact_id'] = {'$in': mine}
    rows = await db.appointments.find(q, {'_id': 0}).sort('start', 1).to_list(2000)
    # sessão: quantas vezes a pessoa já fez o mesmo serviço até este horário (2ª sessão em diante aparece no cartão)
    pairs = {(r.get('contact_id'), r.get('service_id')) for r in rows if r.get('status') not in ('canceled', 'no_show') and r.get('contact_id') and r.get('service_id')}
    if pairs:
        cids = list({p[0] for p in pairs}); hist = {}
        for h in await db.appointments.find({'company_id': user['company_id'], 'contact_id': {'$in': cids}, 'status': {'$nin': ['canceled', 'no_show']}},
                                            {'_id': 0, 'id': 1, 'contact_id': 1, 'service_id': 1, 'start': 1}).to_list(20000):
            hist.setdefault((h['contact_id'], h['service_id']), []).append((aware(h['start']), h['id']))
        for r in rows:
            hs = sorted(hist.get((r.get('contact_id'), r.get('service_id')), []))
            ids = [x[1] for x in hs]
            if r['id'] in ids and len(ids) > 1: r['session_n'] = ids.index(r['id']) + 1
    return [appt_out(r, tz) for r in rows]

@router.get('/contacts/{contact_id}/appointments')
async def contact_appointments(contact_id: str, user=Depends(current_user)):
    await get_contact(user, contact_id)
    rows = await db.appointments.find({'company_id': user['company_id'], 'contact_id': contact_id}, {'_id': 0}).sort('start', -1).to_list(50)
    return [appt_out(r, tz_of(user['company'])) for r in rows]

class BookIn(BaseModel):
    contact_id: str
    service_id: str
    date: str
    time: str = Field(pattern=r'^\d{2}:\d{2}$')
    notes: Optional[str] = Field(default=None, max_length=2000)
    pro_id: Optional[str] = None  # com quem; vazio = quem estiver livre
    unit_id: Optional[str] = None  # em qual unidade (clínica com mais de um endereço)
    force: bool = False  # encaixe: marca mesmo fora do horário livre (só dono e gestor)

@router.post('/appointments')
async def create(body: BookIn, request: Request, user=Depends(current_user)):
    c = await get_contact(user, body.contact_id)
    try: start = datetime.fromisoformat(f'{body.date}T{body.time}').replace(tzinfo=tz_of(user['company']))
    except ValueError: raise HTTPException(400, 'Data ou hora inválida.')
    force = body.force and user['role'] in ('owner', 'manager')
    a = await book(user['company'], c, body.service_id, start, user['id'], user.get('impersonated_by') or user['name'], body.notes, check=not force, pro_id=body.pro_id or None, unit_id=body.unit_id or None)
    return appt_out(a, tz_of(user['company']))

class ApptPatch(BaseModel):
    status: Optional[Literal['scheduled', 'confirmed', 'arrived', 'in_service', 'done', 'no_show', 'canceled']] = None
    notes: Optional[str] = Field(default=None, max_length=2000)
    date: Optional[str] = None
    time: Optional[str] = Field(default=None, pattern=r'^\d{2}:\d{2}$')
    pro_id: Optional[str] = None  # trocar o profissional ('' = tirar)
    room_id: Optional[str] = None  # trocar a sala

@router.patch('/appointments/{appt_id}')
async def patch(appt_id: str, body: ApptPatch, request: Request, user=Depends(current_user)):
    a = await db.appointments.find_one({'id': appt_id, 'company_id': user['company_id']}, {'_id': 0})
    if not a: raise HTTPException(404, 'Agendamento não encontrado.')
    c = await get_contact(user, a['contact_id'])
    tz = tz_of(user['company']); upd = {}; who = user.get('impersonated_by') or user['name']
    s = await settings_for(user['company'])
    if body.pro_id is not None and body.pro_id != (a.get('pro_id') or ''):  # trocar quem atende
        p = pro_of(s, body.pro_id) if body.pro_id else None
        if body.pro_id and not p: raise HTTPException(400, 'Profissional não encontrado.')
        if p:
            sv = service_of(s, a['service_id']); st = aware(a['start']).astimezone(tz)
            day0 = datetime.combine(st.date(), dtime(0), tz).astimezone(ZoneInfo('UTC'))
            booked = await taken(user['company_id'], day0, day0 + timedelta(days=1), skip_id=a['id'])
            if p not in pros_free_at(s, [p], st, timedelta(minutes=sv['duration']), booked) and user['role'] not in ('owner', 'manager'):
                raise HTTPException(409, f'{p["name"]} não está livre nesse horário.')
        upd.update(pro_id=p['id'] if p else None, pro_name=p['name'] if p else None)
        await note(user['company_id'], c['id'], f'{who} passou {a["service_name"]} para {p["name"]}' if p else f'{who} tirou o profissional de {a["service_name"]}')
    if body.date and body.time:  # remarcar
        sv = service_of(s, a['service_id'])
        start = datetime.fromisoformat(f'{body.date}T{body.time}').replace(tzinfo=tz)
        pid = upd.get('pro_id', a.get('pro_id'))
        free = await free_slots(user['company'], sv, start.date(), 1, pro_id=pid)
        others = await taken(user['company_id'], start.astimezone(ZoneInfo('UTC')), (start + timedelta(minutes=sv['duration'])).astimezone(ZoneInfo('UTC')), skip_id=a['id'])
        livre = start in free.get(start.date().isoformat(), []) or (pid and start.date() == aware(a['start']).astimezone(tz).date() and not any(x[2] == pid for x in others) and in_hours((pro_of(s, pid) or {}).get('hours') or s['hours'], start, timedelta(minutes=sv['duration'])))
        if not livre and not (len(others) < (sv.get('capacity') or 1) and user['role'] in ('owner', 'manager')):
            raise HTTPException(409, 'Esse horário não está livre.')
        upd.update(start=start.astimezone(ZoneInfo('UTC')), end=(start + timedelta(minutes=sv['duration'])).astimezone(ZoneInfo('UTC')))
        if s.get('rooms'):
            rm = await pick_room(user['company'], s, sv, start, skip_id=a['id'], strict=user['role'] not in ('owner', 'manager'), pro=pro_of(s, pid) if pid else None)
            upd.update(room_id=rm['id'] if rm else a.get('room_id'), room_name=rm['name'] if rm else a.get('room_name'))
        if units_of(s):
            un = unit_for(s, pro_of(s, pid) if pid else None, start, next((r for r in s.get('rooms') or [] if r['id'] == upd.get('room_id', a.get('room_id'))), None))
            if un: upd.update(unit_id=un['id'], unit_name=un['name'], unit_address=un.get('address') or None)
        await note(user['company_id'], c['id'], f'{who} remarcou {a["service_name"]} para {WEEK[start.weekday()]} {start:%d/%m às %H:%M}')
    if body.room_id is not None and body.room_id != (a.get('room_id') or ''):
        rm = next((r for r in s.get('rooms') or [] if r['id'] == body.room_id), None)
        if body.room_id and not rm: raise HTTPException(400, 'Sala não encontrada.')
        upd.update(room_id=rm['id'] if rm else None, room_name=rm['name'] if rm else None)
    if body.status and body.status != a.get('status'):
        upd['status'] = body.status
        if STAMP.get(body.status): upd[STAMP[body.status]] = now()
        await note(user['company_id'], c['id'], f'{who} marcou {a["service_name"]} como {STATUS[body.status].lower()}')
    if body.notes is not None: upd['notes'] = body.notes
    if upd:
        await db.appointments.update_one({'id': appt_id}, {'$set': upd})
        a.update(upd); await gcal.sync_event(a)
        if upd.get('status') == 'done' and c.get('won_pending'):
            from funnel import settle_won
            await settle_won(user['company'], contact_id=c['id'])
    care = None
    if upd.get('status') == 'done':
        import kits
        care = await kits.on_done(user['company'], a, who)
    out = appt_out(a, tz)
    if care: out['care'] = {'status': care['status'], 'why': care.get('why')}
    return out

# ---------- cliente confirma o horário respondendo o lembrete ----------
import re as _re
CONFIRM = _re.compile(r'^\s*(sim|confirmo|confirmad[oa]|confirmar|pode confirmar|confirmadíssimo|ok|okay|beleza|combinado|certo|fechado|'
                      r'estarei (l[aá]|a[ií])|vou sim|vou estar (l[aá]|a[ií])|t[oô] confirmad[oa]|est[aá] confirmad[oa]|confirmo sim|sim,? confirmo|👍|✅)'
                      r'[\s!.,😊🙏👍✅❤️]*(obrigad[oa]|valeu)?[\s!.,😊🙏👍✅❤️]*$', _re.I)

async def confirm_by_reply(company_id, contact_id, text):
    """Resposta curta de confirmação ("sim", "confirmo", 👍) logo depois de um lembrete automático: o horário vira Confirmado.
    Só vale se um lembrete daquele horário saiu nas últimas 48 h, para um "sim" de outra conversa não confirmar nada por engano."""
    if not text or len(text) > 60 or not CONFIRM.match(text): return None
    for ap in await db.appointments.find({'company_id': company_id, 'contact_id': contact_id, 'status': 'scheduled',
                                          'start': {'$gt': now(), '$lte': now() + timedelta(hours=72)}}, {'_id': 0}).sort('start', 1).to_list(5):
        sent = await db.automation_runs.find_one({'company_id': company_id, 'contact_id': contact_id, 'status': 'sent',
                                                  'key': {'$regex': ':' + _re.escape(ap['id']) + '$'}, 'at': {'$gte': now() - timedelta(hours=48)}}, {'_id': 1})
        if not sent: continue
        await db.appointments.update_one({'id': ap['id']}, {'$set': {'status': 'confirmed', 'confirmed_at': now(), 'confirmed_by': 'cliente'}})
        when = aware(ap['start']).astimezone(tz_of(await db.companies.find_one({'id': company_id}, {'_id': 0, 'timezone': 1}) or {}))
        await note(company_id, contact_id, f'Horário confirmado pelo cliente, respondendo ao lembrete: {ap.get("service_name") or "horário"} em {when:%d/%m às %H:%M}.')
        return ap['id']
    return None


# ---------- bloqueios: folga, férias, almoço, feriado ----------
class BlockIn(BaseModel):
    pro_id: Optional[str] = None                     # vazio = a agenda toda
    date: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')
    until: Optional[str] = Field(default=None, pattern=r'^\d{4}-\d{2}-\d{2}$')  # último dia (férias)
    start_time: Optional[str] = Field(default=None, pattern=r'^\d{2}:\d{2}$')   # vazio = dia todo
    end_time: Optional[str] = Field(default=None, pattern=r'^\d{2}:\d{2}$')
    reason: str = Field(default='', max_length=60)
    kind: Optional[Literal['off', 'only', 'holiday']] = None  # only: a pessoa atende só entre start_time e end_time nesses dias

def block_out(b, tz, s):
    st, en = aware(b['start']).astimezone(tz), aware(b['end']).astimezone(tz)
    p = pro_of(s, b.get('pro_id')) if b.get('pro_id') else None
    return {'id': b['id'], 'pro_id': b.get('pro_id'), 'pro_name': p and p['name'], 'start': st.isoformat(), 'end': en.isoformat(),
            'all_day': b.get('all_day', False), 'reason': b.get('reason') or '', 'by': b.get('by'), 'group': b.get('group'), 'kind': b.get('kind'),
            'only': b.get('only')}

@router.get('/agenda/blocks')
async def list_blocks(start: str, end: str, user=Depends(current_user)):
    tz = tz_of(user['company']); s = await settings_for(user['company'])
    try: a = datetime.combine(datetime.fromisoformat(start).date(), dtime(0), tz); b = datetime.combine(datetime.fromisoformat(end).date(), dtime(0), tz) + timedelta(days=1)
    except ValueError: raise HTTPException(400, 'Período inválido.')
    rows = await db.agenda_blocks.find({'company_id': user['company_id'], 'start': {'$lt': b.astimezone(ZoneInfo('UTC'))}, 'end': {'$gt': a.astimezone(ZoneInfo('UTC'))}}, {'_id': 0}).sort('start', 1).to_list(500)
    return [block_out(r, tz, s) for r in rows]

def only_ranges(body, tz):
    """'Só um período': bloqueia o resto do dia, fora da janela em que a pessoa atende."""
    d0 = datetime.fromisoformat(body.date).date(); d1 = datetime.fromisoformat(body.until).date() if body.until else d0
    a, b = dtime.fromisoformat(body.start_time), dtime.fromisoformat(body.end_time)
    if b <= a: raise HTTPException(400, 'O fim precisa ser depois do início.')
    out = []
    for i in range((d1 - d0).days + 1):
        d = d0 + timedelta(days=i); z = datetime.combine(d, dtime(0), tz)
        out += [(z, datetime.combine(d, a, tz)), (datetime.combine(d, b, tz), z + timedelta(days=1))]
    return out

def block_period(body, tz):
    d0 = datetime.fromisoformat(body.date).date(); d1 = datetime.fromisoformat(body.until).date() if body.until else d0
    if d1 < d0: raise HTTPException(400, 'O último dia vem antes do primeiro.')
    if (d1 - d0).days > 366: raise HTTPException(400, 'Bloqueie no máximo um ano de cada vez.')
    if body.kind == 'only': return only_ranges(body, tz)
    if body.start_time and body.end_time:
        return [(datetime.combine(d0 + timedelta(days=i), dtime.fromisoformat(body.start_time), tz), datetime.combine(d0 + timedelta(days=i), dtime.fromisoformat(body.end_time), tz)) for i in range((d1 - d0).days + 1)]
    return [(datetime.combine(d0, dtime(0), tz), datetime.combine(d1, dtime(0), tz) + timedelta(days=1))]

async def clash_list(user, ranges, pro_id):
    tz = tz_of(user['company']); seen = {}
    for st, en in ranges:
        q = {'company_id': user['company_id'], 'status': {'$in': OCCUPY}, 'start': {'$lt': en.astimezone(ZoneInfo('UTC'))}, 'end': {'$gt': st.astimezone(ZoneInfo('UTC'))}}
        if pro_id: q['pro_id'] = pro_id
        for a in await db.appointments.find(q, {'_id': 0}).to_list(500): seen[a['id']] = appt_out(a, tz)
    return sorted(seen.values(), key=lambda a: a['start'])

@router.post('/agenda/blocks/preview')
async def preview_block(body: BlockIn, user=Depends(managers)):
    """Quem já está marcado no período, antes de salvar a folga (continua marcado; o time remarca)."""
    tz = tz_of(user['company'])
    return {'items': await clash_list(user, block_period(body, tz), body.pro_id)}

@router.get('/agenda/exceptions')
async def exceptions(user=Depends(current_user)):
    """Folgas, férias e feriados que ainda vão acontecer, um item por bloqueio (ou grupo de dias), com quantas pacientes remarcar."""
    tz = tz_of(user['company']); s = await settings_for(user['company'])
    rows = await db.agenda_blocks.find({'company_id': user['company_id'], 'end': {'$gt': now()}}, {'_id': 0}).sort('start', 1).to_list(1000)
    grp = {}
    for r in rows:
        k = r.get('group') or r['id']
        g = grp.setdefault(k, {**block_out(r, tz, s), 'ranges': []})
        g['ranges'].append((aware(r['start']), aware(r['end'])))
        g['end'] = max(g['end'], aware(r['end']).astimezone(tz).isoformat())
    out = []
    for g in grp.values():
        g['conflicts'] = len(await clash_list(user, [(a, b) for a, b in g.pop('ranges')], g.get('pro_id')))
        out.append(g)
    return sorted(out, key=lambda g: g['start'])

@router.post('/agenda/blocks')
async def add_block(body: BlockIn, request: Request, user=Depends(managers)):
    tz = tz_of(user['company']); s = await settings_for(user['company'])
    if body.pro_id and not pro_of(s, body.pro_id): raise HTTPException(400, 'Profissional não encontrado.')
    d0 = datetime.fromisoformat(body.date).date(); d1 = datetime.fromisoformat(body.until).date() if body.until else d0
    if d1 < d0: raise HTTPException(400, 'O último dia vem antes do primeiro.')
    if (d1 - d0).days > 366: raise HTTPException(400, 'Bloqueie no máximo um ano de cada vez.')
    if body.kind == 'only':
        if not (body.start_time and body.end_time): raise HTTPException(400, 'Diga das que horas a que horas a pessoa atende.')
        gid = uid(); who = user.get('impersonated_by') or user['name']; rows = only_ranges(body, tz)
        for a, b in rows:
            await db.agenda_blocks.insert_one({'id': uid(), 'group': gid, 'company_id': user['company_id'], 'pro_id': body.pro_id or None, 'start': a.astimezone(ZoneInfo('UTC')), 'end': b.astimezone(ZoneInfo('UTC')),
                                               'all_day': False, 'kind': 'only', 'only': [body.start_time, body.end_time], 'reason': body.reason.strip() or f'só das {body.start_time} às {body.end_time}', 'by': who, 'created_at': now()})
        await audit(request, user, 'Bloqueou horários na agenda', f'só das {body.start_time} às {body.end_time}')
        return {'ok': True, 'blocks': len(rows), 'conflicts': len(await clash_list(user, rows, body.pro_id))}
    all_day = not (body.start_time and body.end_time)
    if all_day: st, en = datetime.combine(d0, dtime(0), tz), datetime.combine(d1, dtime(0), tz) + timedelta(days=1)
    else:
        st, en = datetime.combine(d0, dtime.fromisoformat(body.start_time), tz), datetime.combine(d1, dtime.fromisoformat(body.end_time), tz)
        if body.until and body.until != body.date:  # mesmo horário em vários dias (ex.: almoço da semana)
            rows = []
            for i in range((d1 - d0).days + 1):
                d = d0 + timedelta(days=i); a, b = datetime.combine(d, dtime.fromisoformat(body.start_time), tz), datetime.combine(d, dtime.fromisoformat(body.end_time), tz)
                if b <= a: raise HTTPException(400, 'O fim precisa ser depois do início.')
                rows.append((a, b))
            gid = uid(); who = user.get('impersonated_by') or user['name']
            for a, b in rows:
                await db.agenda_blocks.insert_one({'id': uid(), 'group': gid, 'company_id': user['company_id'], 'pro_id': body.pro_id or None, 'start': a.astimezone(ZoneInfo('UTC')), 'end': b.astimezone(ZoneInfo('UTC')), 'all_day': False, 'reason': body.reason.strip(), 'by': who, 'created_at': now()})
            await audit(request, user, 'Bloqueou horários na agenda', f'{body.reason or "bloqueio"} · {len(rows)} dias')
            return await clash(user, rows[0][0], rows[-1][1], body.pro_id, len(rows))
        if en <= st: raise HTTPException(400, 'O fim precisa ser depois do início.')
    await db.agenda_blocks.insert_one({'id': uid(), 'company_id': user['company_id'], 'pro_id': body.pro_id or None, 'start': st.astimezone(ZoneInfo('UTC')), 'end': en.astimezone(ZoneInfo('UTC')),
                                       'all_day': all_day, 'kind': body.kind, 'reason': body.reason.strip(), 'by': user.get('impersonated_by') or user['name'], 'created_at': now()})
    await audit(request, user, 'Bloqueou horários na agenda', body.reason or 'bloqueio')
    return await clash(user, st, en, body.pro_id, 1)

async def clash(user, st, en, pro_id, n):
    """Avisa quantos horários já marcados caem dentro do bloqueio (eles continuam marcados; o dono decide)."""
    q = {'company_id': user['company_id'], 'status': {'$in': OCCUPY}, 'start': {'$lt': en.astimezone(ZoneInfo('UTC'))}, 'end': {'$gt': st.astimezone(ZoneInfo('UTC'))}}
    if pro_id: q['pro_id'] = pro_id
    return {'ok': True, 'blocks': n, 'conflicts': await db.appointments.count_documents(q)}

@router.delete('/agenda/blocks/{block_id}')
async def del_block(block_id: str, request: Request, all: bool = False, user=Depends(managers)):
    b = await db.agenda_blocks.find_one({'id': block_id, 'company_id': user['company_id']}, {'_id': 0})
    if not b: raise HTTPException(404, 'Bloqueio não encontrado.')
    if all and b.get('group'): await db.agenda_blocks.delete_many({'company_id': user['company_id'], 'group': b['group']})
    else: await db.agenda_blocks.delete_one({'id': block_id})
    await audit(request, user, 'Liberou horários na agenda', b.get('reason') or 'bloqueio')
    return {'ok': True}
