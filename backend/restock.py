"""Reposição: avisar a paciente quando o produto que ela comprou deve estar acabando, com botões para pedir outro.

"Quando acaba" = última compra + ritmo. Ritmo é o intervalo médio entre as compras dela daquele produto; na primeira compra
vale "quanto dura na paciente" do produto (`last_days`). Sem nenhum dos dois, o produto não entra.
Quem tem sessão marcada antes de acabar não recebe mensagem (a recepção oferece na hora), se a clínica quiser assim.
Máximo de 2 avisos por compra. Por padrão nada sai sem alguém aprovar; a clínica pode deixar sair sozinho.
Dentro das 24 h a mensagem vai com botões; fora, vai pelo modelo aprovado pela Meta (criado por aqui), com respostas rápidas.
As respostas viram pedido na recepção (os mesmos pedidos dos cuidados pós) ou adiam 10 dias.
"""
import re, logging
from datetime import datetime, timedelta, time as dtime
from typing import Optional, List
from fastapi import APIRouter, Request, Depends, HTTPException
from pydantic import BaseModel, Field
from core import db, now, uid, audit, current_user, managers
from whatsapp import aware, note

router = APIRouter()
log = logging.getLogger('restock')
SHIP, PICK, HAVE = 'Quero, entrega em casa', 'Retiro na clínica', 'Ainda tenho'
CARE_BTNS = ['Retiro na recepção', 'Entrega em casa', 'Agora não']
DEF = {'active': True, 'text1': 'Oi, {primeiro_nome}! Tudo bem? 🙂 Seu {produto} deve estar acabando. Fica {valor}. Quer que a gente separe outro?',
       'text2': 'Oi, {primeiro_nome}! Passando de novo 🙂 Seu {produto} deve estar no fim. Fica {valor}. Quer que a gente separe outro?',
       'care_text': 'Oi, {primeiro_nome}! Seus cuidados pós {servico} ficaram prontos: {produto}. Total: {valor}. Como prefere receber?',
       'days_before': 3, 'second_after': 4, 'hour': '10:00', 'approve': True, 'skip_with_session': True}
SNOOZE = 10
LOOK_BACK = 30  # acabou há mais de 30 dias: sai da lista


def brl(v):
    s = f'{float(v or 0):,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
    return 'R$ ' + (s[:-3] if s.endswith(',00') else s)


async def settings(cid):
    s = await db.restock_settings.find_one({'company_id': cid}, {'_id': 0}) or {}
    return {**DEF, **s}


def _tz(company):
    import agenda
    return agenda.tz_of(company)


async def items(company, contact_id=None):
    """Uma linha por paciente+produto: a compra mais recente, o ritmo e quando deve acabar."""
    cid = company['id']
    prods = {p['id']: p for p in await db.products.find({'company_id': cid, 'kind': 'produto'}, {'_id': 0}).to_list(1000)}
    if not prods: return []
    q = {'company_id': cid, 'status': {'$ne': 'cancelled'}, 'items.product_id': {'$in': list(prods)}}
    if contact_id: q['contact_id'] = contact_id
    buys = {}
    for s in await db.sales.find(q, {'_id': 0, 'contact_id': 1, 'contact_name': 1, 'date': 1, 'items': 1}).to_list(20000):
        for it in s.get('items') or []:
            if it.get('product_id') in prods:
                buys.setdefault((s['contact_id'], it['product_id']), []).append((aware(s['date']), s.get('contact_name'), it.get('qty') or 1))
    out = []
    for (ct, pid), lst in buys.items():
        lst.sort(key=lambda x: x[0]); p = prods[pid]
        dates = sorted({d.date() for d, _, _ in lst})
        if len(dates) >= 2:
            gaps = [(b - a).days for a, b in zip(dates, dates[1:]) if (b - a).days >= 5]
            rhythm, src = (round(sum(gaps) / len(gaps)), 'ritmo') if gaps else (p.get('last_days'), 'padrao')
        else:
            rhythm, src = p.get('last_days'), 'padrao'
        if not rhythm: continue
        last = lst[-1][0]; qty = lst[-1][2] or 1
        ends = last + timedelta(days=rhythm * (qty if src == 'padrao' else 1))
        out.append({'contact_id': ct, 'contact_name': lst[-1][1], 'product_id': pid, 'product': p['name'], 'price': p.get('price'),
                    'buys': len(dates), 'rhythm': rhythm, 'rhythm_src': src, 'last': last, 'ends': ends, 'ref': last.isoformat()})
    return out


def _at(company, day, hour):
    h, m = (hour or '10:00').split(':')
    return datetime.combine(day, dtime(int(h), int(m)), _tz(company))


def _ctx_for(contact, it, name=None):
    first = name or ((contact.get('name') or '').split(' ') or [''])[0] or 'tudo bem'
    return {'primeiro_nome': first, 'produto': (it['product'][:1].lower() + it['product'][1:]) if it['product'][1:2].islower() else it['product'], 'valor': brl(it.get('price'))}


def render(text, ctx):
    return re.sub(r'\{(\w+)\}', lambda m: str(ctx.get(m.group(1), m.group(0))), text or '')


async def _contact(cid, ct):
    return await db.contacts.find_one({'id': ct, 'company_id': cid}, {'_id': 0})


async def plan(company, cfg=None):
    """Cria os avisos que já chegaram na hora (pendentes de aprovação ou aprovados). Devolve quantos criou."""
    cid = company['id']; cfg = cfg or await settings(cid)
    if not cfg.get('active'): return 0
    made = 0; t = now()
    offs = {(o['contact_id'], o['product_id']) for o in await db.restock_off.find({'company_id': cid}, {'_id': 0}).to_list(5000)}
    for it in await items(company):
        key = (it['contact_id'], it['product_id'])
        if key in offs or it['ends'] < t - timedelta(days=LOOK_BACK): continue
        prev = await db.restock_msgs.find({'company_id': cid, 'contact_id': it['contact_id'], 'product_id': it['product_id'], 'ref': it['ref']}, {'_id': 0}).sort('n', 1).to_list(5)
        if cfg.get('skip_with_session'):
            ap = await db.appointments.find_one({'company_id': cid, 'contact_id': it['contact_id'], 'status': {'$in': ['scheduled', 'confirmed']},
                                                 'start': {'$gte': t, '$lte': it['ends'] + timedelta(days=2)}}, {'_id': 1})
            if ap: continue
        if not prev:
            when = _at(company, (it['ends'] - timedelta(days=cfg['days_before'])).astimezone(_tz(company)).date(), cfg['hour'])
            if when - t > timedelta(hours=36): continue  # ainda não é hora: aparece em "para aprovar" desde a véspera
            n = 1
        else:
            last = prev[-1]
            if len(prev) >= 2 or last['status'] not in ('sent',) or last.get('reply'): continue
            when = _at(company, (aware(last['sent_at']) + timedelta(days=cfg['second_after'])).astimezone(_tz(company)).date(), cfg['hour'])
            if when - t > timedelta(hours=36): continue
            n = 2
        m = {'id': uid(), 'company_id': cid, 'contact_id': it['contact_id'], 'contact_name': it['contact_name'], 'product_id': it['product_id'],
             'product': it['product'], 'price': it['price'], 'ref': it['ref'], 'ends': it['ends'], 'n': n, 'send_at': max(when, t) if when < t else when,
             'status': 'pending' if cfg.get('approve') else 'approved', 'created_at': t}
        await db.restock_msgs.insert_one(m.copy()); made += 1
    return made


async def _send(company, m, cfg):
    import wachoice, automations
    cid = company['id']
    c = await _contact(cid, m['contact_id'])
    if not c: return 'failed', 'Contato não encontrado.'
    it = {'product': m['product'], 'price': m['price']}
    ctx = {**_ctx_for(c, it, m.get('name')), 'nome': c.get('name') or ''}
    text = render(cfg['text2' if m['n'] == 2 else 'text1'], ctx)
    who = await wachoice.nanda_name(cid)
    try:
        if wachoice.in_window(c):
            await wachoice.send_choices(cid, c, text, who, buttons=[(f'rs_ship:{m["id"]}', SHIP), (f'rs_pick:{m["id"]}', PICK), (f'rs_have:{m["id"]}', HAVE)])
            how = 'na conversa'
        else:
            tid = cfg.get('tpl2_id' if m['n'] == 2 else 'tpl1_id')
            tpl = await db.templates.find_one({'id': tid, 'company_id': cid}, {'_id': 0}) if tid else None
            if not tpl or tpl.get('status') != 'APPROVED':
                return 'failed', 'Ela não falou com a clínica nas últimas 24 h e o modelo de reposição ainda não foi aprovado pela Meta.'
            await automations.send_template(cid, c, tpl, ctx, who)
            how = 'pelo modelo aprovado'
    except HTTPException as e:
        return 'failed', e.detail
    except Exception:
        log.exception('reposição'); return 'failed', 'Não deu para enviar agora.'
    await note(cid, c['id'], f'Aviso de reposição ({m["n"]}º) de {m["product"]} enviado {how}.')
    return 'sent', None


async def deliver_due(company, cfg=None):
    cid = company['id']; cfg = cfg or await settings(cid); sent = 0
    import automations
    if automations.in_quiet(company): return 0
    for m in await db.restock_msgs.find({'company_id': cid, 'status': 'approved', 'send_at': {'$lte': now()}}, {'_id': 0}).to_list(200):
        st, why = await _send(company, m, cfg)
        await db.restock_msgs.update_one({'id': m['id']}, {'$set': {'status': st, 'why': why, 'sent_at': now() if st == 'sent' else None}})
        sent += st == 'sent'
    return sent


async def tick():
    for cid in await db.products.distinct('company_id', {'kind': 'produto', 'last_days': {'$ne': None}}):
        co = await db.companies.find_one({'id': cid, 'status': 'active'}, {'_id': 0})
        if not co or not await db.wa_numbers.find_one({'company_id': cid}, {'_id': 1}): continue
        try:
            cfg = await settings(cid)
            await plan(co, cfg); await deliver_due(co, cfg)
        except Exception: log.exception('reposição %s', cid)


# ---------- lista ----------
@router.get('/restock')
async def restock(user=Depends(current_user)):
    company = user['company']; cid = company['id']; t = now(); tz = _tz(company)
    cfg = await settings(cid)
    try: await plan(company, cfg)
    except Exception: log.exception('planejar reposição')
    offs = {(o['contact_id'], o['product_id']) for o in await db.restock_off.find({'company_id': cid}, {'_id': 0}).to_list(5000)}
    rows = []
    for it in await items(company):
        if (it['contact_id'], it['product_id']) in offs: continue
        left = (it['ends'].astimezone(tz).date() - t.astimezone(tz).date()).days
        if left < -LOOK_BACK or left > 45: continue
        msgs = await db.restock_msgs.find({'company_id': cid, 'contact_id': it['contact_id'], 'product_id': it['product_id'], 'ref': it['ref']}, {'_id': 0}).sort('n', 1).to_list(5)
        ap = await db.appointments.find_one({'company_id': cid, 'contact_id': it['contact_id'], 'status': {'$in': ['scheduled', 'confirmed']}, 'start': {'$gte': t}},
                                            {'_id': 0, 'start': 1, 'pro_name': 1}, sort=[('start', 1)])
        sent = [m for m in msgs if m['status'] == 'sent']
        pend = next((m for m in msgs if m['status'] == 'pending'), None)
        fail = next((m for m in msgs if m['status'] == 'failed'), None)
        reply = next((m.get('reply') for m in msgs if m.get('reply')), None)
        if reply == 'have': say, act = 'Disse que ainda tem · aviso de novo em breve', ''
        elif reply in ('ship', 'pick'): say, act = 'Pediu outro · está nos pedidos do Estoque', ''
        elif pend: say, act = 'Mensagem esperando aprovação', 'approve'
        elif fail: say, act = 'Não saiu: ' + (fail.get('why') or ''), 'chat'
        elif len(sent) >= 2 or (sent and left < 0): say, act = f'{len(sent)} aviso' + ('s' if len(sent) > 1 else '') + ' sem resposta', 'call'
        elif sent: say, act = f'Avisada {aware(sent[-1]["sent_at"]).astimezone(tz):%d/%m} · sem resposta', 'chat'
        elif ap and aware(ap['start']) <= it['ends'] + timedelta(days=2):
            st = aware(ap['start']).astimezone(tz)
            import agenda
            say, act = f'Tem sessão {agenda.WEEK[st.weekday()][:3]} {st:%d/%m %H:%M}'.replace(':00', 'h') + ' · oferecer na hora', ''
        else:
            d = (it['ends'] - timedelta(days=cfg['days_before'])).astimezone(tz)
            say, act = (f'Aviso sai em {d:%d/%m}' if cfg.get('active') else 'Avisos desligados'), ''
        c = await db.contacts.find_one({'id': it['contact_id']}, {'_id': 0, 'wa_id': 1})
        rows.append({**{k: it[k] for k in ('contact_id', 'contact_name', 'product_id', 'product', 'price', 'buys', 'rhythm', 'rhythm_src')},
                     'last': it['last'], 'ends': it['ends'], 'left': left, 'say': say, 'act': act, 'phone': (c or {}).get('wa_id'),
                     'group': 'now' if left <= 7 else 'later'})
    rows.sort(key=lambda r: r['left'])
    month0 = t.astimezone(tz).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    back = [m for m in await db.restock_msgs.find({'company_id': cid, 'status': 'sent', 'sent_at': {'$gte': month0 - timedelta(days=60)}}, {'_id': 0}).to_list(2000)]
    won, won_v = set(), 0.0
    for m in back:
        s = await db.sales.find_one({'company_id': cid, 'contact_id': m['contact_id'], 'status': {'$ne': 'cancelled'}, 'items.product_id': m['product_id'],
                                     'date': {'$gte': max(aware(m['sent_at']), month0)}}, {'_id': 0, 'id': 1, 'items': 1})
        if s and s['id'] not in won:
            won.add(s['id']); won_v += sum(i.get('total') or 0 for i in s['items'] if i.get('product_id') == m['product_id'])
    now_rows = [r for r in rows if r['group'] == 'now']
    queue = await db.restock_msgs.count_documents({'company_id': cid, 'status': 'pending'})
    return {'rows': rows, 'queue': queue, 'at_stake': round(sum(r['price'] or 0 for r in now_rows), 2), 'at_stake_names': [r['contact_name'] for r in now_rows][:3],
            'won': len(won), 'won_value': round(won_v, 2), 'active': cfg.get('active'), 'approve': cfg.get('approve'), 'hour': cfg.get('hour')}


# ---------- aprovar ----------
def _msg_out(m, contact, cfg, tz):
    it = {'product': m['product'], 'price': m['price']}
    ctx = _ctx_for(contact or {}, it, m.get('name'))
    return {**{k: v for k, v in m.items() if k != '_id'}, 'text': render(cfg['text2' if m['n'] == 2 else 'text1'], ctx),
            'first': ctx['primeiro_nome'], 'left': (aware(m['ends']).astimezone(tz).date() - now().astimezone(tz).date()).days,
            'window': bool(contact) and __import__('wachoice').in_window(contact)}


@router.get('/restock/queue')
async def queue(user=Depends(current_user)):
    cid = user['company_id']; cfg = await settings(cid); tz = _tz(user['company'])
    out = []
    for m in await db.restock_msgs.find({'company_id': cid, 'status': 'pending'}, {'_id': 0}).sort('send_at', 1).to_list(200):
        out.append(_msg_out(m, await _contact(cid, m['contact_id']), cfg, tz))
    return out


async def _get(user, mid, st=('pending',)):
    m = await db.restock_msgs.find_one({'id': mid, 'company_id': user['company_id']}, {'_id': 0})
    if not m or m['status'] not in st: raise HTTPException(404, 'Mensagem não encontrada ou já enviada.')
    return m


@router.post('/restock/msgs/{mid}/approve')
async def approve(mid: str, request: Request, user=Depends(current_user)):
    m = await _get(user, mid)
    await db.restock_msgs.update_one({'id': mid}, {'$set': {'status': 'approved', 'approved_by': user.get('impersonated_by') or user['name'], 'approved_at': now()}})
    await deliver_due(user['company'])
    m = await db.restock_msgs.find_one({'id': mid}, {'_id': 0})
    return {'status': m['status'], 'why': m.get('why'), 'send_at': m['send_at']}


@router.post('/restock/approve_all')
async def approve_all(user=Depends(current_user)):
    n = (await db.restock_msgs.update_many({'company_id': user['company_id'], 'status': 'pending'},
                                           {'$set': {'status': 'approved', 'approved_by': user.get('impersonated_by') or user['name'], 'approved_at': now()}})).modified_count
    await deliver_due(user['company'])
    return {'ok': True, 'approved': n}


class MsgPatch(BaseModel):
    name: Optional[str] = Field(default=None, max_length=40)
    send_at: Optional[str] = Field(default=None, pattern=r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$')


@router.patch('/restock/msgs/{mid}')
async def patch_msg(mid: str, body: MsgPatch, user=Depends(current_user)):
    await _get(user, mid)
    upd = {}
    if body.name is not None: upd['name'] = body.name.strip() or None
    if body.send_at:
        when = datetime.fromisoformat(body.send_at).replace(tzinfo=_tz(user['company']))
        if when < now() - timedelta(minutes=5): raise HTTPException(400, 'Escolha um horário que ainda não passou.')
        upd['send_at'] = when
    if upd: await db.restock_msgs.update_one({'id': mid}, {'$set': upd})
    return {'ok': True}


@router.post('/restock/msgs/{mid}/snooze')
async def snooze(mid: str, user=Depends(current_user)):
    m = await _get(user, mid)
    await db.restock_msgs.update_one({'id': mid}, {'$set': {'send_at': max(aware(m['send_at']), now()) + timedelta(days=SNOOZE)}})
    return {'ok': True}


@router.post('/restock/msgs/{mid}/skip')
async def skip(mid: str, request: Request, user=Depends(current_user)):
    m = await _get(user, mid, ('pending', 'approved', 'failed', 'sent'))
    await db.restock_off.update_one({'company_id': user['company_id'], 'contact_id': m['contact_id'], 'product_id': m['product_id']},
                                    {'$set': {'by': user['name'], 'at': now()}}, upsert=True)
    await db.restock_msgs.update_many({'company_id': user['company_id'], 'contact_id': m['contact_id'], 'product_id': m['product_id'], 'status': {'$in': ['pending', 'approved', 'failed']}},
                                      {'$set': {'status': 'skipped'}})
    await audit(request, user, 'Tirou paciente da reposição', f'{m.get("contact_name")} · {m["product"]}')
    return {'ok': True}


# ---------- resposta ----------
async def on_choice(company_id, contact, kind, mid):
    from whatsapp import deliver
    import wachoice, kits
    m = await db.restock_msgs.find_one({'id': mid, 'company_id': company_id, 'contact_id': contact['id']}, {'_id': 0})
    if not m: return False
    if m.get('reply'): return True
    who = await wachoice.nanda_name(company_id)
    reply = {'rs_ship': 'ship', 'rs_pick': 'pick', 'rs_have': 'have'}[kind]
    await db.restock_msgs.update_one({'id': mid}, {'$set': {'reply': reply, 'reply_at': now()}})
    if reply == 'have':
        if m['n'] < 2:
            await db.restock_msgs.insert_one({**{k: v for k, v in m.items() if k not in ('_id', 'reply', 'reply_at', 'sent_at', 'why', 'approved_by', 'approved_at')},
                                              'id': uid(), 'n': 2, 'status': 'pending' if (await settings(company_id)).get('approve') else 'approved',
                                              'send_at': now() + timedelta(days=SNOOZE), 'created_at': now(), 'after_have': True})
        await note(company_id, contact['id'], f'Reposição de {m["product"]}: a paciente disse que ainda tem.')
        await deliver(company_id, contact, 'Que bom! Daqui uns dias eu passo aqui de novo. 😊', None, who)
        return True
    o = {'id': uid(), 'company_id': company_id, 'contact_id': contact['id'], 'contact_name': contact.get('name'), 'appointment_id': None,
         'service_id': None, 'service_name': 'Reposição', 'source': 'restock', 'restock_id': mid,
         'items': [{'product_id': m['product_id'], 'name': m['product'], 'price': m['price'] or 0, 'how': ''}], 'note': '', 'raw': m['price'] or 0,
         'total': m['price'] or 0, 'full_kit': False, 'discount_pct': 0, 'status': 'sent', 'created_at': now(), 'sent_at': now(), 'by': who}
    await db.care_orders.insert_one(o.copy())
    return await kits.on_choice(company_id, contact, 'care_pick' if reply == 'pick' else 'care_ship', o['id'])


async def on_text(company_id, contact, text):
    low = (text or '').strip().lower()
    if low not in (SHIP.lower(), PICK.lower(), HAVE.lower()): return False
    m = await db.restock_msgs.find_one({'company_id': company_id, 'contact_id': contact['id'], 'status': 'sent', 'reply': {'$exists': False},
                                        'sent_at': {'$gte': now() - timedelta(days=7)}}, {'_id': 0}, sort=[('sent_at', -1)])
    if not m: return False
    return await on_choice(company_id, contact, {SHIP.lower(): 'rs_ship', PICK.lower(): 'rs_pick'}.get(low, 'rs_have'), m['id'])


# ---------- configuração ----------
class CfgIn(BaseModel):
    active: bool = True
    text1: str = Field(min_length=20, max_length=600)
    text2: str = Field(min_length=20, max_length=600)
    care_text: str = Field(min_length=20, max_length=600)
    days_before: int = Field(default=3, ge=0, le=30)
    second_after: int = Field(default=4, ge=1, le=30)
    hour: str = Field(default='10:00', pattern=r'^([01]\d|2[0-3]):[0-5]\d$')
    approve: bool = True
    skip_with_session: bool = True


async def _tpl_state(cid, tid):
    if not tid: return None
    t = await db.templates.find_one({'id': tid, 'company_id': cid}, {'_id': 0, 'status': 1, 'body': 1})
    if not t: return None
    return {'status': t.get('status'), 'label': {'APPROVED': 'aprovado', 'PENDING': 'em análise', 'REJECTED': 'recusado'}.get(t.get('status'), (t.get('status') or '').lower())}


@router.get('/restock/settings')
async def get_cfg(user=Depends(current_user)):
    cid = user['company_id']; s = await settings(cid)
    out = {k: s.get(k) for k in CfgIn.model_fields}
    out['tpl'] = {k: await _tpl_state(cid, s.get(k + '_id')) for k in ('tpl1', 'tpl2', 'care_tpl')}
    out['wa'] = bool(await db.wa_numbers.find_one({'company_id': cid}, {'_id': 1}))
    return out


@router.put('/restock/settings')
async def put_cfg(body: CfgIn, request: Request, user=Depends(managers)):
    import automations
    cid = user['company_id']; old = await settings(cid)
    for k in ('text1', 'text2', 'care_text'): automations.to_meta(getattr(body, k))  # mesma regra da Meta: variável conhecida, não começa nem termina com ela
    new = body.model_dump()
    notes = []
    if await db.wa_numbers.find_one({'company_id': cid}, {'_id': 1}):
        for k, tk, label, quick in (('text1', 'tpl1_id', 'Reposição 1º aviso', [SHIP, PICK, HAVE]), ('text2', 'tpl2_id', 'Reposição 2º aviso', [SHIP, PICK, HAVE]),
                                    ('care_text', 'care_tpl_id', 'Cuidados pós', CARE_BTNS)):
            if old.get(tk) and old.get(k) == new[k]: continue
            try:
                t = await automations.create_template(cid, label, new[k], 'MARKETING', quick)
                new[tk] = t['id']
            except HTTPException as e:
                notes.append(f'{label}: {e.detail}')
    await db.restock_settings.update_one({'company_id': cid}, {'$set': {'company_id': cid, **new, 'updated_at': now()}}, upsert=True)
    await audit(request, user, 'Salvou mensagens de reposição', '')
    return {**(await get_cfg(user)), 'notes': notes}


async def care_template(company_id):
    s = await settings(company_id)
    t = await db.templates.find_one({'id': s.get('care_tpl_id'), 'company_id': company_id}, {'_id': 0}) if s.get('care_tpl_id') else None
    return t if t and t.get('status') == 'APPROVED' else None
