"""Equipes e transferência de conversas.

Equipe: grupo de pessoas com fila própria (ex.: Pré-vendas, Vendas, Suporte, Gerência).
Transferir: qualquer pessoa do time passa a conversa para uma equipe (vai para a fila ou, em rodízio,
direto para alguém dela) ou para uma pessoa, com um motivo que vira nota interna. Quem recebe vê o aviso
até abrir a conversa.

Regras por equipe:
- stages: quando o contato entra numa dessas etapas do funil, a conversa vai para a equipe;
- topics: quando a Nanda passa a conversa para o time e o assunto bate com uma dessas palavras, vai para a equipe;
- handoff_default: equipe que recebe os demais repasses da Nanda;
- sla_minutes: cliente esperando mais que isso na fila da equipe gera alerta para a gerência.
"""
import re, unicodedata
from datetime import timedelta
from typing import Optional, List, Literal
from fastapi import APIRouter, Request, Depends, HTTPException
from pydantic import BaseModel, Field
from core import db, now, uid, audit, current_user, managers
from whatsapp import get_contact, note, aware

router = APIRouter()
COLORS = ['#5B7DB1', '#8E6CC9', '#2F9AA0', '#D99A1E', '#C2557A', '#4F8A5B', '#E8603F', '#7A6A58']

def norm(t): return unicodedata.normalize('NFKD', (t or '').lower()).encode('ascii', 'ignore').decode()

async def teams_of(company_id):
    return await db.teams.find({'company_id': company_id}, {'_id': 0}).sort('created_at', 1).to_list(50)

async def my_team_ids(user):
    return [t['id'] for t in await db.teams.find({'company_id': user['company_id'], 'member_ids': user['id']}, {'_id': 0, 'id': 1}).to_list(50)]

class TeamIn(BaseModel):
    name: str = Field(min_length=2, max_length=40)
    member_ids: List[str] = Field(default_factory=list, max_length=200)
    distribution: Literal['queue', 'roundrobin'] = 'queue'
    stages: List[str] = Field(default_factory=list, max_length=12)
    topics: str = Field(default='', max_length=300)
    handoff_default: bool = False
    sla_minutes: Optional[int] = Field(default=None, ge=5, le=24 * 60)
    max_open: Optional[int] = Field(default=None, ge=1, le=500)
    color: Optional[str] = Field(default=None, pattern=r'^#[0-9A-Fa-f]{6}$')

async def check_team(user, body, skip_id=None):
    users = {u['id'] for u in await db.users.find({'company_id': user['company_id']}, {'_id': 0, 'id': 1}).to_list(500)}
    if any(m not in users for m in body.member_ids): raise HTTPException(400, 'Pessoa não encontrada no time.')
    from funnel import stages_for
    ids = {s['id'] for s in await stages_for(user['company'])}
    if any(s not in ids for s in body.stages): raise HTTPException(400, 'Etapa não existe.')
    others = [t for t in await teams_of(user['company_id']) if t['id'] != skip_id]
    if any(norm(t['name']) == norm(body.name) for t in others): raise HTTPException(409, 'Já existe uma equipe com esse nome.')
    clash = [s for t in others for s in t.get('stages') or [] if s in body.stages]
    if clash: raise HTTPException(409, 'Essa etapa já leva para outra equipe.')
    if body.handoff_default:  # só uma equipe recebe os repasses gerais da Nanda
        await db.teams.update_many({'company_id': user['company_id'], 'id': {'$ne': skip_id}}, {'$set': {'handoff_default': False}})

@router.get('/teams')
async def list_teams(user=Depends(current_user)):
    rows = await teams_of(user['company_id'])
    for t in rows:
        t['mine'] = user['id'] in (t.get('member_ids') or [])
        t['queue'] = await db.contacts.count_documents({'company_id': user['company_id'], 'team_id': t['id'], 'assigned_to': None})
    return rows

@router.post('/teams')
async def add_team(body: TeamIn, request: Request, user=Depends(managers)):
    from billing import require; require(user, 'equipes')
    if await db.teams.count_documents({'company_id': user['company_id']}) >= 20: raise HTTPException(400, 'Limite de 20 equipes.')
    await check_team(user, body)
    n = await db.teams.count_documents({'company_id': user['company_id']})
    t = {'id': uid(), 'company_id': user['company_id'], **body.model_dump(), 'name': body.name.strip(), 'color': body.color or COLORS[n % len(COLORS)],
         'rr': 0, 'created_at': now()}
    await db.teams.insert_one(t.copy())
    await audit(request, user, 'Criou equipe', t['name'])
    t.pop('_id', None)
    return t

@router.put('/teams/{tid}')
async def edit_team(tid: str, body: TeamIn, request: Request, user=Depends(managers)):
    t = await db.teams.find_one({'id': tid, 'company_id': user['company_id']}, {'_id': 0})
    if not t: raise HTTPException(404, 'Equipe não encontrada.')
    await check_team(user, body, tid)
    upd = {**body.model_dump(), 'name': body.name.strip(), 'color': body.color or t.get('color')}
    await db.teams.update_one({'id': tid}, {'$set': upd})
    await audit(request, user, 'Editou equipe', upd['name'])
    return {**t, **upd}

@router.delete('/teams/{tid}')
async def del_team(tid: str, request: Request, user=Depends(managers)):
    t = await db.teams.find_one({'id': tid, 'company_id': user['company_id']}, {'_id': 0})
    if not t: raise HTTPException(404, 'Equipe não encontrada.')
    await db.teams.delete_one({'id': tid})
    await db.contacts.update_many({'company_id': user['company_id'], 'team_id': tid}, {'$set': {'team_id': None}})
    await audit(request, user, 'Apagou equipe', t['name'])
    return {'ok': True}

# ---------- transferir ----------
def is_open(c):
    """Conversa em aberto: nunca foi resolvida ou o cliente voltou a escrever depois."""
    r, li = aware(c.get('resolved_at')), aware(c.get('last_in_at'))
    return not r or bool(li and li > r)

async def open_load(company_id, user_ids):
    rows = await db.contacts.find({'company_id': company_id, 'assigned_to': {'$in': list(user_ids)}}, {'_id': 0, 'assigned_to': 1, 'resolved_at': 1, 'last_in_at': 1}).to_list(20000)
    load = {i: 0 for i in user_ids}
    for c in rows:
        if is_open(c): load[c['assigned_to']] = load.get(c['assigned_to'], 0) + 1
    return load

def on_shift(u, tz):
    """Quem tem turno cadastrado só recebe conversa do rodízio dentro dele. Sem turno: sempre."""
    sh = u.get('shift') or {}
    if not sh.get('days') or not sh.get('start') or not sh.get('end'): return True
    t = now().astimezone(tz); hm = t.strftime('%H:%M'); wd = t.weekday()
    if sh['start'] <= sh['end']: return wd in sh['days'] and sh['start'] <= hm < sh['end']
    # turno que vira a noite (ex.: 22:00 às 06:00): conta o dia em que começou
    return (wd in sh['days'] and hm >= sh['start']) or (((wd - 1) % 7) in sh['days'] and hm < sh['end'])

async def pick_member(team, exclude=None):
    """Rodízio entre quem está ativo, disponível, no turno e abaixo do limite de conversas abertas. Ninguém livre: fica na fila."""
    from agenda import tz_of
    ids = team.get('member_ids') or []
    tz = tz_of(await db.companies.find_one({'id': team['company_id']}, {'_id': 0, 'timezone': 1}) or {})
    ok = {u['id'] for u in await db.users.find({'id': {'$in': ids}, 'active': True, 'away': {'$ne': True}}, {'_id': 0, 'id': 1, 'shift': 1}).to_list(200) if on_shift(u, tz)}
    cand = [i for i in ids if i in ok and i != exclude]
    if cand and team.get('max_open'):
        load = await open_load(team['company_id'], cand)
        cand = [i for i in cand if load.get(i, 0) < team['max_open']]
    if not cand: return None
    start = team.get('rr') or 0
    order = ids[start % len(ids):] + ids[:start % len(ids)] if ids else []
    pick = next(i for i in order if i in cand)
    await db.teams.update_one({'id': team['id']}, {'$set': {'rr': ids.index(pick) + 1}})
    return pick

async def do_transfer(company, contact, by_name, by_id, team=None, to_user=None, reason='', auto=False):
    """Passa a conversa para uma equipe e/ou pessoa. Devolve a descrição de para onde foi."""
    assignee = to_user['id'] if to_user else (await pick_member(team, by_id) if team and team.get('distribution') == 'roundrobin' else None)
    names = {u['id']: u['name'] for u in await db.users.find({'company_id': company['id']}, {'_id': 0, 'id': 1, 'name': 1}).to_list(500)}
    upd = {'team_id': team['id'] if team else contact.get('team_id'), 'assigned_to': assignee, 'transfer_by': by_name, 'transfer_by_id': by_id,
           'transfer_at': now(), 'transfer_reason': reason, 'transfer_seen': assignee is None}
    if team and not to_user: upd['team_id'] = team['id']
    if by_id and not contact.get('origin_by_id'): upd['origin_by_id'] = by_id  # quem trouxe a oportunidade (crédito do pré-vendas)
    await db.contacts.update_one({'id': contact['id']}, {'$set': upd})
    await db.transfers.insert_one({'id': uid(), 'company_id': company['id'], 'contact_id': contact['id'], 'by_id': by_id, 'by': by_name,
                                   'from_team': contact.get('team_id'), 'to_team': upd['team_id'], 'to_user': assignee, 'reason': reason, 'auto': auto, 'at': now()})
    contact.update(upd)
    where = (team['name'] if team else '') + ((' · ' if team else '') + names.get(assignee, '') if assignee else (' (fila)' if team else ''))
    await note(company['id'], contact['id'], f'{by_name} transferiu para {where}' + (f' · {reason}' if auto and reason else ''))
    if reason and not auto:
        await db.messages.insert_one({'id': uid(), 'company_id': company['id'], 'contact_id': contact['id'], 'dir': 'note', 'type': 'note',
                                      'text': f'Motivo da transferência: {reason}', 'by': by_name, 'by_id': by_id, 'at': now()})
    if assignee and assignee != by_id:
        try:
            from notify import transfer_alert
            await transfer_alert(company, assignee, contact, by_name, reason)
            from push import later, on_transfer
            later(on_transfer(assignee, contact, by_name, reason))
        except Exception as e:  # aviso nunca trava a transferência
            import logging; logging.getLogger('oinanda').warning('aviso de transferência falhou: %s', e)
    return where

class TransferIn(BaseModel):
    team_id: Optional[str] = None
    user_id: Optional[str] = None
    reason: str = Field(min_length=3, max_length=500)
    stage_id: Optional[str] = None

@router.post('/conversations/{contact_id}/transfer')
async def transfer(contact_id: str, body: TransferIn, request: Request, user=Depends(current_user)):
    c = await get_contact(user, contact_id)
    if not body.team_id and not body.user_id: raise HTTPException(400, 'Escolha uma equipe ou uma pessoa.')
    team = await db.teams.find_one({'id': body.team_id, 'company_id': user['company_id']}, {'_id': 0}) if body.team_id else None
    if body.team_id and not team: raise HTTPException(404, 'Equipe não encontrada.')
    to_user = await db.users.find_one({'id': body.user_id, 'company_id': user['company_id'], 'active': True}, {'_id': 0, 'id': 1, 'name': 1}) if body.user_id else None
    if body.user_id and not to_user: raise HTTPException(404, 'Pessoa não encontrada.')
    if to_user and to_user['id'] == user['id'] and not team: raise HTTPException(400, 'A conversa já pode ficar com você: use Assumir.')
    who = user.get('impersonated_by') or user['name']
    if body.stage_id:
        from funnel import move_stage
        await move_stage(user['company'], c, body.stage_id, who, route=False)
    where = await do_transfer(user['company'], c, who, user['id'], team, to_user, body.reason.strip())
    await audit(request, user, 'Transferiu conversa', f'{c["name"]} → {where}')
    return {'ok': True, 'to': where, 'assigned_to': c.get('assigned_to'), 'team_id': c.get('team_id')}

@router.post('/conversations/{contact_id}/take')
async def take(contact_id: str, user=Depends(current_user)):
    """Pegar a próxima conversa da fila da equipe (ou esta)."""
    c = await get_contact(user, contact_id)
    if c.get('assigned_to') and c['assigned_to'] != user['id'] and user['role'] == 'agent': raise HTTPException(409, 'Outra pessoa já pegou esta conversa.')
    await db.contacts.update_one({'id': c['id']}, {'$set': {'assigned_to': user['id'], 'transfer_seen': True}})
    await note(user['company_id'], c['id'], f'{user.get("impersonated_by") or user["name"]} pegou a conversa')
    return {'ok': True}

# ---------- regras ----------
async def route_by_stage(company, contact, stage_id):
    team = await db.teams.find_one({'company_id': company['id'], 'stages': stage_id}, {'_id': 0})
    if team and contact.get('team_id') != team['id']:
        await do_transfer(company, contact, 'Regra da equipe', None, team, None, 'mudou de etapa', auto=True)

# ---------- disponibilidade ----------
class StatusIn(BaseModel):
    away: bool

@router.put('/me/status')
async def my_status(body: StatusIn, user=Depends(current_user)):
    await db.users.update_one({'id': user['id']}, {'$set': {'away': body.away, 'away_at': now() if body.away else None}})
    back = 0 if body.away else await give_back(user['company_id'], user)  # voltou: as conversas emprestadas voltam
    return {'away': body.away, 'returned': back}

# ---------- tour do primeiro acesso ----------
class TourIn(BaseModel):
    step: int = Field(default=0, ge=0, le=30)
    done: bool = False

@router.put('/me/tour')
async def my_tour(body: TourIn, user=Depends(current_user)):
    """Onde a pessoa parou no tour (para continuar depois) e se terminou. O tour pode ser visto de novo quando quiser."""
    prev = user.get('tour') or {}
    t = {'step': body.step, 'at': now(), 'done_at': now() if body.done else prev.get('done_at')}
    await db.users.update_one({'id': user['id']}, {'$set': {'tour': t}})
    return t

async def route_handoff(company, contact, reason, last_text=''):
    """Para onde vai a conversa que a Nanda passou para o time."""
    text = norm(f'{reason} {last_text}')
    active = {u['id'] for u in await db.users.find({'company_id': company['id'], 'active': True}, {'_id': 0, 'id': 1}).to_list(500)}
    teams = [t for t in await teams_of(company['id']) if any(m in active for m in t.get('member_ids') or [])]  # equipe vazia não recebe repasse
    target = next((t for t in teams if any(w.strip() and norm(w.strip()) in text for w in (t.get('topics') or '').split(','))), None)
    target = target or next((t for t in teams if t.get('handoff_default')), None)
    if target and contact.get('team_id') != target['id']:
        await do_transfer(company, contact, 'Nanda (IA)', None, target, None, reason or 'pediu uma pessoa', auto=True)

async def check_sla():
    """Cliente esperando demais na fila de uma equipe: alerta (uma vez por mensagem do cliente)."""
    from inbox import waiting
    n = 0
    for t in await db.teams.find({'sla_minutes': {'$gt': 0}}, {'_id': 0}).to_list(2000):
        cut = now() - timedelta(minutes=t['sla_minutes'])
        for c in await db.contacts.find({'company_id': t['company_id'], 'team_id': t['id'], 'last_dir': 'in', 'last_in_at': {'$lte': cut}}, {'_id': 0}).to_list(500):
            if not waiting(c) or (aware(c.get('sla_alert_for')) and aware(c['sla_alert_for']) >= aware(c['last_in_at'])): continue
            mins = int((now() - aware(c['last_in_at'])).total_seconds() // 60)
            await db.contacts.update_one({'id': c['id']}, {'$set': {'sla_alert_for': c['last_in_at'], 'sla_alert_at': now()}})
            await note(t['company_id'], c['id'], f'Alerta: esperando há {mins} min na fila de {t["name"]} (limite {t["sla_minutes"]} min)')
            n += 1
    return n

# ---------- comissão e turno de cada pessoa ----------
class ShiftIn(BaseModel):
    days: List[int] = Field(default_factory=list)
    start: str = Field(pattern=r'^([01]\d|2[0-3]):[0-5]\d$')
    end: str = Field(pattern=r'^([01]\d|2[0-3]):[0-5]\d$')

class WorkIn(BaseModel):
    commission_pct: Optional[float] = Field(default=None, ge=0, le=100)
    shift: Optional[ShiftIn] = None
    clear_shift: bool = False

@router.put('/team/{member_id}/work')
async def set_work(member_id: str, body: WorkIn, request: Request, user=Depends(managers)):
    m = await db.users.find_one({'id': member_id, 'company_id': user['company_id']}, {'_id': 0, 'id': 1, 'name': 1})
    if not m: raise HTTPException(404, 'Pessoa não encontrada.')
    upd, uns = {}, {}
    if body.commission_pct is not None: upd['commission_pct'] = round(body.commission_pct, 2)
    if body.clear_shift: uns['shift'] = ''
    elif body.shift:
        if not body.shift.days or any(d not in range(7) for d in body.shift.days): raise HTTPException(400, 'Escolha pelo menos um dia do turno.')
        if body.shift.start == body.shift.end: raise HTTPException(400, 'O turno precisa de um início e um fim diferentes.')
        upd['shift'] = {'days': sorted(set(body.shift.days)), 'start': body.shift.start, 'end': body.shift.end}
    if upd or uns:
        await db.users.update_one({'id': member_id}, {**({'$set': upd} if upd else {}), **({'$unset': uns} if uns else {})})
        await audit(request, user, 'Ajustou comissão e turno de ' + m['name'])
    return await db.users.find_one({'id': member_id}, {'_id': 0, 'id': 1, 'commission_pct': 1, 'shift': 1})

# ---------- carteira: as conversas são da empresa, não de quem atende ----------
"""Quando alguém sai, entra de férias ou está sobrecarregado, a gestão passa as conversas dessa pessoa para o time
num clique: distribuídas por quem está com menos conversas, para uma pessoa ou para a fila. O histórico vai junto
e cada conversa ganha uma nota. Se for temporário (férias, atestado), guarda 'back_to' e as conversas voltam
quando a pessoa volta. Rede de segurança: cliente que escreve numa conversa de alguém desativado não fica sem
resposta, a conversa é liberada na hora (rescue_orphan)."""

class ReassignIn(BaseModel):
    mode: Literal['spread', 'user', 'queue'] = 'spread'
    to_user_id: Optional[str] = None
    scope: Literal['open', 'all'] = 'open'
    temporary: bool = False
    reason: str = Field(default='', max_length=200)
    deactivate: bool = False

W_FIELDS = {'_id': 0, 'id': 1, 'name': 1, 'resolved_at': 1, 'last_in_at': 1, 'stage': 1, 'value': 1, 'team_id': 1, 'back_to': 1}

def first_name(n): return (n or '').split(' ')[0] or 'A pessoa'

async def wallet_counts(company_id):
    """Conversas abertas por pessoa e quantas estão emprestadas a outros (para a tela de Equipe)."""
    rows = await db.contacts.find({'company_id': company_id, '$or': [{'assigned_to': {'$ne': None}}, {'back_to': {'$exists': True, '$ne': None}}]},
                                  {'_id': 0, 'assigned_to': 1, 'back_to': 1, 'resolved_at': 1, 'last_in_at': 1}).to_list(50000)
    out = {}
    for c in rows:
        a, b = c.get('assigned_to'), c.get('back_to')
        if a:
            o = out.setdefault(a, {'open': 0, 'total': 0, 'lent': 0}); o['total'] += 1
            if is_open(c): o['open'] += 1
        if b and b != a: out.setdefault(b, {'open': 0, 'total': 0, 'lent': 0})['lent'] += 1
    return out

async def spread_pool(company_id, member_id):
    """Quem recebe na distribuição: os colegas de equipe disponíveis; sem equipe, o time todo disponível."""
    users = await db.users.find({'company_id': company_id, 'active': True, 'id': {'$ne': member_id}},
                                {'_id': 0, 'id': 1, 'name': 1, 'away': 1, 'role': 1}).sort('created_at', 1).to_list(500)
    mates = {i for t in await db.teams.find({'company_id': company_id, 'member_ids': member_id}, {'_id': 0, 'member_ids': 1}).to_list(50)
             for i in t.get('member_ids') or []}
    free = [u for u in users if not u.get('away')]
    return [u for u in free if u['id'] in mates] or [u for u in free if u['role'] != 'owner'] or free or users

async def member_of(user, member_id):
    m = await db.users.find_one({'id': member_id, 'company_id': user['company_id']}, {'_id': 0, 'password_hash': 0, 'mfa_secret': 0})
    if not m: raise HTTPException(404, 'Pessoa não encontrada.')
    return m

@router.get('/team/{member_id}/wallet')
async def wallet(member_id: str, user=Depends(managers)):
    m = await member_of(user, member_id)
    from funnel import stages_for
    stg = await stages_for(user['company'])
    kinds = {s['id']: s['kind'] for s in stg}
    kinds[None] = stg[0]['kind'] if stg else 'open'  # sem etapa = primeira etapa do funil
    rows = await db.contacts.find({'company_id': user['company_id'], 'assigned_to': member_id}, W_FIELDS).to_list(20000)
    deals = [c for c in rows if kinds.get(c.get('stage')) == 'open' and float(c.get('value') or 0) > 0]
    pool = await spread_pool(user['company_id'], member_id)
    load = await open_load(user['company_id'], [u['id'] for u in pool])
    others = await db.users.find({'company_id': user['company_id'], 'active': True, 'id': {'$ne': member_id}}, {'_id': 0, 'id': 1, 'name': 1, 'away': 1}).sort('name', 1).to_list(500)
    oload = await open_load(user['company_id'], [u['id'] for u in others])
    lent = await db.contacts.count_documents({'company_id': user['company_id'], 'back_to': member_id, 'assigned_to': {'$ne': member_id}})
    return {'member': {'id': m['id'], 'name': m['name'], 'active': m.get('active', True), 'role': m['role']},
            'open': sum(1 for c in rows if is_open(c)), 'total': len(rows), 'deals': len(deals), 'deals_value': round(sum(float(c['value']) for c in deals), 2),
            'lent': lent, 'pool': [{'id': u['id'], 'name': u['name'], 'open': load.get(u['id'], 0)} for u in pool],
            'people': [{'id': u['id'], 'name': u['name'], 'away': bool(u.get('away')), 'open': oload.get(u['id'], 0)} for u in others]}

async def move_wallet(company, member, body, by):
    rows = await db.contacts.find({'company_id': company['id'], 'assigned_to': member['id']}, W_FIELDS).to_list(20000)
    if body.scope == 'open': rows = [c for c in rows if is_open(c)]
    rows.sort(key=lambda c: aware(c.get('last_in_at')) or now(), reverse=True)  # quem escreveu por último é distribuído primeiro
    if body.mode == 'user':
        to = await db.users.find_one({'id': body.to_user_id, 'company_id': company['id'], 'active': True}, {'_id': 0, 'id': 1, 'name': 1})
        if not to or to['id'] == member['id']: raise HTTPException(404, 'Escolha outra pessoa ativa do time.')
        pick = lambda c: to
    elif body.mode == 'spread':
        pool = await spread_pool(company['id'], member['id'])
        if not pool: raise HTTPException(400, 'Não há outra pessoa ativa para receber. Convide alguém ou deixe na fila.')
        load = await open_load(company['id'], [u['id'] for u in pool])
        def pick(c):
            u = min(pool, key=lambda u: (load.get(u['id'], 0), pool.index(u)))
            load[u['id']] = load.get(u['id'], 0) + 1
            return u
    else: pick = lambda c: None
    fn = first_name(member['name'])
    reason = body.reason.strip() or (f'{fn} saiu da equipe' if body.deactivate else f'{fn} está fora' if body.temporary else f'Conversas de {fn} redistribuídas')
    got = {}
    for c in rows:
        u = pick(c)
        upd = {'assigned_to': u['id'] if u else None, 'transfer_by': by['name'], 'transfer_by_id': by['id'], 'transfer_at': now(),
               'transfer_reason': reason, 'transfer_seen': False if u else True}
        if body.temporary and not c.get('back_to'): upd['back_to'] = member['id']
        await db.contacts.update_one({'id': c['id']}, {'$set': upd})
        await db.transfers.insert_one({'id': uid(), 'company_id': company['id'], 'contact_id': c['id'], 'by_id': by['id'], 'by': by['name'], 'from_user': member['id'],
                                       'from_team': c.get('team_id'), 'to_team': c.get('team_id'), 'to_user': upd['assigned_to'], 'reason': reason, 'bulk': True, 'at': now()})
        where = u['name'] if u else 'a fila (sem responsável)'
        await note(company['id'], c['id'], f'{by["name"]} passou a conversa de {member["name"]} para {where} · {reason}' + (f' · volta para {fn} quando voltar' if upd.get('back_to') else ''))
        k = u['id'] if u else None
        g = got.setdefault(k, {'id': k, 'name': u['name'] if u else 'Fila', 'n': 0}); g['n'] += 1
    try:
        from push import later, send_user
        for g in got.values():
            if g['id'] and g['id'] != by['id']:
                later(send_user(g['id'], f'Você recebeu {g["n"]} conversa{"s" if g["n"] > 1 else ""} de {fn}', reason, '/conversas', 'w-' + member['id']))
    except Exception as e:
        import logging; logging.getLogger('oinanda').warning('aviso da reatribuição falhou: %s', e)
    return {'moved': len(rows), 'to': sorted(got.values(), key=lambda g: -g['n'])}

@router.post('/team/{member_id}/reassign')
async def reassign(member_id: str, body: ReassignIn, request: Request, user=Depends(managers)):
    m = await member_of(user, member_id)
    if body.deactivate and (m['role'] == 'owner' or m['id'] == user['id']): raise HTTPException(400, 'Essa pessoa não pode ser desativada aqui.')
    r = await move_wallet(user['company'], m, body, user)
    if body.deactivate:
        await db.users.update_one({'id': m['id']}, {'$set': {'active': False}})
        await db.sessions.delete_many({'user_id': m['id']})
    await audit(request, user, ('Desativou ' + m['name'] + ' e passou as conversas' if body.deactivate else 'Passou as conversas de ' + m['name']),
                f'{r["moved"]} conversas · ' + ', '.join(f'{g["name"]} {g["n"]}' for g in r['to']) + (' · temporário' if body.temporary else ''))
    return r

async def give_back(company_id, member, by_name='Oi Nanda'):
    """A pessoa voltou: as conversas emprestadas voltam para ela, com o histórico do que o colega fez."""
    if not member.get('active', True): return 0
    rows = await db.contacts.find({'company_id': company_id, 'back_to': member['id']}, {'_id': 0, 'id': 1, 'assigned_to': 1}).to_list(20000)
    fn = first_name(member['name'])
    for c in rows:
        await db.contacts.update_one({'id': c['id']}, {'$set': {'assigned_to': member['id'], 'transfer_by': by_name, 'transfer_at': now(),
                                                               'transfer_reason': f'{fn} voltou', 'transfer_seen': False}, '$unset': {'back_to': 1}})
        if c.get('assigned_to') != member['id']: await note(company_id, c['id'], f'{fn} voltou: a conversa voltou para {member["name"]}')
    return len(rows)

@router.post('/team/{member_id}/giveback')
async def giveback(member_id: str, request: Request, user=Depends(managers)):
    m = await member_of(user, member_id)
    if not m.get('active', True): raise HTTPException(400, 'Reative o acesso antes de devolver as conversas.')
    n = await give_back(user['company_id'], m, user['name'])
    if n: await audit(request, user, 'Devolveu as conversas de ' + m['name'], f'{n} conversas')
    return {'returned': n}

async def rescue_orphan(company_id, c):
    """Cliente escreveu numa conversa de quem foi desativado: ninguém pode ficar sem ver. Vai para o rodízio da equipe ou para a fila."""
    a = c.get('assigned_to')
    if not a: return c
    u = await db.users.find_one({'id': a}, {'_id': 0, 'active': 1, 'name': 1})
    if u and u.get('active', True): return c
    team = await db.teams.find_one({'id': c['team_id']}, {'_id': 0}) if c.get('team_id') else None
    new = await pick_member(team) if team and team.get('distribution') == 'roundrobin' else None
    name = (u or {}).get('name') or 'A pessoa responsável'
    upd = {'assigned_to': new, 'transfer_by': 'Oi Nanda', 'transfer_by_id': None, 'transfer_at': now(),
           'transfer_reason': f'{first_name(name)} não está mais no time', 'transfer_seen': False if new else True}
    await db.contacts.update_one({'id': c['id']}, {'$set': upd})
    nn = (await db.users.find_one({'id': new}, {'_id': 0, 'name': 1}) or {}).get('name') if new else None
    await note(company_id, c['id'], f'{name} não está mais no time. O cliente escreveu e a conversa foi para ' + (nn or 'a fila, para quem pegar primeiro'))
    return {**c, **upd}
