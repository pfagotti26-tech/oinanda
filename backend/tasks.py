"""Tarefas: o que o vendedor precisa fazer e quando (ligar, mandar mensagem, orçamento, retornar).
A Nanda sugere retornos a partir das conversas (cliente pediu para pensar, sumiu depois do preço); nunca cria sozinha."""
import re, logging
from datetime import timedelta, datetime, time as dtime
from typing import Optional, List, Literal
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from core import db, now, uid, current_user

log = logging.getLogger('tarefas')
router = APIRouter()
TZ = ZoneInfo('America/Sao_Paulo')
KINDS = ('ligar', 'mensagem', 'orcamento', 'retornar', 'outro')

THINK = re.compile(r"\b(vou pensar|vou ver|deixa eu ver|deixa eu pensar|te (falo|aviso|retorno|dou um retorno)|depois (eu )?(te )?(falo|vejo|aviso)|vou (conversar|falar) com|preciso (pensar|ver)|mais tarde (eu )?(vejo|falo)|semana que vem)\b", re.I)
PRICE = re.compile(r"R\$\s?\d")

def aware(d):
    if d is None: return None
    if isinstance(d, str):
        try: d = datetime.fromisoformat(d)
        except ValueError: return None
    return d if d.tzinfo else d.replace(tzinfo=ZoneInfo('UTC'))

def at_local(days, hh=10):
    """Data daqui a N dias, no horário local hh:00 (devolvida em UTC)."""
    d = (now().astimezone(TZ) + timedelta(days=days)).date()
    return datetime.combine(d, dtime(hh, 0), TZ).astimezone(ZoneInfo('UTC'))

def mgr(user): return user['role'] in ('owner', 'manager')

class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    kind: Literal['ligar', 'mensagem', 'orcamento', 'retornar', 'outro'] = 'outro'
    contact_id: Optional[str] = None
    due_at: datetime
    owner_id: Optional[str] = None
    remind_min: Optional[int] = Field(default=15, ge=0, le=1440)
    source: Literal['manual', 'nanda'] = 'manual'
    reason: str = Field(default='', max_length=200)

class TaskPatch(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    kind: Optional[Literal['ligar', 'mensagem', 'orcamento', 'retornar', 'outro']] = None
    due_at: Optional[datetime] = None
    done: Optional[bool] = None
    owner_id: Optional[str] = None

async def _contact(user, cid):
    if not cid: return None
    c = await db.contacts.find_one({'id': cid, 'company_id': user['company_id']}, {'_id': 0, 'id': 1, 'name': 1, 'phone': 1, 'assigned_to': 1, 'stage': 1})
    if not c or not (mgr(user) or c.get('assigned_to') in (None, user['id'])): raise HTTPException(404, 'Cliente não encontrado.')
    return c

async def _owner(user, oid):
    if not oid or oid == user['id']: return user['id'], user['name']
    if not mgr(user): raise HTTPException(403, 'Só o gestor passa tarefa para outra pessoa.')
    u = await db.users.find_one({'id': oid, 'company_id': user['company_id']}, {'_id': 0, 'id': 1, 'name': 1})
    if not u: raise HTTPException(404, 'Pessoa não encontrada.')
    return u['id'], u['name']

def _out(t):
    t.pop('_id', None)
    for k in ('due_at', 'done_at', 'created_at', 'reminded_at'):
        if t.get(k): t[k] = aware(t[k]).isoformat()
    return t

@router.get('/tasks')
async def list_tasks(scope: str = 'mine', user=Depends(current_user)):
    q = {'company_id': user['company_id']}
    if scope != 'team' or not mgr(user): q['owner_id'] = user['id']
    since = now() - timedelta(days=1)
    rows = await db.tasks.find({**q, '$or': [{'done_at': None}, {'done_at': {'$gte': since}}]}, {'_id': 0}).sort('due_at', 1).to_list(500)
    return [_out(t) for t in rows]

@router.get('/tasks/count')
async def count_tasks(user=Depends(current_user)):
    end = at_local(1, 0)  # meia-noite de hoje para amanhã
    n = await db.tasks.count_documents({'company_id': user['company_id'], 'owner_id': user['id'], 'done_at': None, 'due_at': {'$lt': end}})
    return {'due': n}

@router.post('/tasks')
async def add_task(body: TaskIn, user=Depends(current_user)):
    c = await _contact(user, body.contact_id)
    oid, oname = await _owner(user, body.owner_id)
    t = {'id': uid(), 'company_id': user['company_id'], 'title': body.title.strip(), 'kind': body.kind, 'due_at': aware(body.due_at),
         'contact_id': c['id'] if c else None, 'contact_name': (c or {}).get('name') or '', 'owner_id': oid, 'owner_name': oname,
         'remind_min': body.remind_min, 'source': body.source, 'reason': body.reason.strip(), 'done_at': None,
         'created_by': user['id'], 'created_at': now()}
    await db.tasks.insert_one(t.copy())
    if c: await db.task_skip.delete_many({'company_id': user['company_id'], 'contact_id': c['id']})
    return _out(t)

@router.put('/tasks/{tid}')
async def edit_task(tid: str, body: TaskPatch, user=Depends(current_user)):
    t = await db.tasks.find_one({'id': tid, 'company_id': user['company_id']}, {'_id': 0})
    if not t or not (mgr(user) or t['owner_id'] == user['id']): raise HTTPException(404, 'Tarefa não encontrada.')
    upd = {}
    if body.title is not None: upd['title'] = body.title.strip()
    if body.kind is not None: upd['kind'] = body.kind
    if body.due_at is not None: upd['due_at'] = aware(body.due_at); upd['reminded_at'] = None
    if body.done is not None: upd['done_at'] = now() if body.done else None; upd['done_by'] = user['name'] if body.done else None
    if body.owner_id is not None: upd['owner_id'], upd['owner_name'] = await _owner(user, body.owner_id)
    if upd: await db.tasks.update_one({'id': tid}, {'$set': upd})
    return _out({**t, **upd})

@router.delete('/tasks/{tid}')
async def del_task(tid: str, user=Depends(current_user)):
    t = await db.tasks.find_one({'id': tid, 'company_id': user['company_id']}, {'_id': 0})
    if not t or not (mgr(user) or t['owner_id'] == user['id']): raise HTTPException(404, 'Tarefa não encontrada.')
    await db.tasks.delete_one({'id': tid})
    return {'ok': True}

@router.get('/tasks/contacts')
async def find_contacts(q: str = '', user=Depends(current_user)):
    q = q.strip()
    if len(q) < 2: return []
    rx = {'$regex': re.escape(q), '$options': 'i'}
    f = {'company_id': user['company_id'], '$or': [{'name': rx}, {'phone': {'$regex': re.escape(re.sub(r'\D', '', q) or q)}}]}
    if not mgr(user): f['assigned_to'] = {'$in': [None, user['id']]}
    rows = await db.contacts.find(f, {'_id': 0, 'id': 1, 'name': 1, 'phone': 1, 'stage': 1}).limit(8).to_list(8)
    return rows

# ---------- sugestões da Nanda ----------
async def suggestions(user, contact_id=None, limit=6):
    """Quem merece um retorno: disse que ia pensar, ou recebeu preço e sumiu. Sem tarefa aberta e sem recusa recente."""
    cid = user['company_id']; t0 = now()
    open_c = {t['contact_id'] for t in await db.tasks.find({'company_id': cid, 'done_at': None, 'contact_id': {'$ne': None}}, {'_id': 0, 'contact_id': 1}).to_list(2000)}
    skip = {s['contact_id'] for s in await db.task_skip.find({'company_id': cid, 'at': {'$gte': t0 - timedelta(days=14)}}, {'_id': 0, 'contact_id': 1}).to_list(2000)}
    f = {'company_id': cid, 'dir': {'$in': ['in', 'out']}, 'at': {'$gte': t0 - timedelta(days=7)}}
    if contact_id: f['contact_id'] = contact_id
    last = {}
    for m in await db.messages.find(f, {'_id': 0, 'contact_id': 1, 'dir': 1, 'text': 1, 'at': 1}).sort('at', -1).to_list(3000):
        ls = last.setdefault(m['contact_id'], [])
        if len(ls) < 4: ls.append(m)
    out = []
    for c_id, ms in last.items():
        if c_id in open_c or c_id in skip: continue
        lin = next((m for m in ms if m['dir'] == 'in'), None); lout = next((m for m in ms if m['dir'] == 'out'), None)
        reason = None
        if lin and THINK.search(lin.get('text') or '') and (not lout or aware(lout['at']) - aware(lin['at']) < timedelta(hours=2)) and t0 - aware(lin['at']) > timedelta(minutes=30):
            reason = 'pediu para pensar'
        elif ms[0]['dir'] == 'out' and PRICE.search(ms[0].get('text') or '') and timedelta(hours=20) < t0 - aware(ms[0]['at']) < timedelta(days=6):
            reason = 'não respondeu depois do preço'
        if not reason: continue
        c = await db.contacts.find_one({'id': c_id, 'company_id': cid}, {'_id': 0, 'id': 1, 'name': 1, 'assigned_to': 1})
        if not c or not (mgr(user) or c.get('assigned_to') in (None, user['id'])): continue
        days = 2 if reason == 'pediu para pensar' else 1
        out.append({'contact_id': c_id, 'contact_name': c.get('name') or 'Cliente', 'reason': reason, 'title': f"Retornar {(c.get('name') or 'cliente').split(' ')[0]}",
                    'kind': 'retornar', 'due_at': at_local(days).isoformat(), 'days': days})
        if len(out) >= limit: break
    return out

@router.get('/tasks/suggestions')
async def get_suggestions(contact_id: Optional[str] = None, user=Depends(current_user)):
    return await suggestions(user, contact_id)

class SkipIn(BaseModel):
    contact_id: str

@router.post('/tasks/suggestions/skip')
async def skip_suggestion(body: SkipIn, user=Depends(current_user)):
    await _contact(user, body.contact_id)
    await db.task_skip.update_one({'company_id': user['company_id'], 'contact_id': body.contact_id}, {'$set': {'at': now()}}, upsert=True)
    return {'ok': True}

# ---------- lembrete ----------
async def tick():
    """Avisa no celular de quem faz, alguns minutos antes da hora da tarefa."""
    t0 = now()
    rows = await db.tasks.find({'done_at': None, 'reminded_at': None, 'due_at': {'$lte': t0 + timedelta(hours=24), '$gte': t0 - timedelta(hours=2)}}, {'_id': 0}).to_list(500)
    from push import send_user
    for t in rows:
        due = aware(t['due_at'])
        if due - timedelta(minutes=t.get('remind_min') or 0) > t0: continue
        await db.tasks.update_one({'id': t['id']}, {'$set': {'reminded_at': t0}})
        try: await send_user(t['owner_id'], 'Tarefa: ' + t['title'], (t.get('contact_name') or '') + ' · ' + due.astimezone(TZ).strftime('%H:%M'),
                             url=f"/conversas/{t['contact_id']}" if t.get('contact_id') else '/tarefas', tag='tarefa-' + t['id'])
        except Exception: log.exception('falha no lembrete da tarefa')
