"""Kits de cuidados pós-procedimento: cada serviço da agenda pode ter um kit de produtos de revenda (só uso em casa).

Ao concluir a sessão, a paciente recebe no WhatsApp os produtos indicados, com o "como usar" que a clínica escreveu e o recado
da profissional, e responde com um toque: retirar na recepção, receber em casa ou agora não. Cada envio vira um pedido
(`care_orders`) que a recepção acompanha e transforma em venda; a venda dá baixa no estoque.

Regras: a Nanda repete só o que a clínica e a profissional escreveram, não orienta uso nem responde dúvida clínica.
Insumos e medicamentos do procedimento não entram em kit (só itens do catálogo do tipo "produto").
Fora da janela de 24 h do WhatsApp a mensagem livre não sai: o pedido fica como "não saiu" para a recepção mandar pela conversa.
"""
import re, logging
from datetime import timedelta
from typing import Optional, List
from fastapi import APIRouter, Request, Depends, HTTPException
from pydantic import BaseModel, Field
from core import db, now, uid, audit, current_user, managers
from whatsapp import aware, note

router = APIRouter()
log = logging.getLogger('kits')
PICK, SHIP, NOPE = 'Retiro na recepção', 'Entrega em casa', 'Agora não'
OPEN = ('review', 'sent', 'ask_addr', 'pickup', 'delivery', 'unsent')
LABEL = {'review': 'Aguardando a profissional', 'sent': 'Ainda não respondeu', 'ask_addr': 'Mandando o endereço', 'pickup': 'Vai retirar',
         'delivery': 'Entrega', 'unsent': 'Não saiu', 'declined': 'Agora não', 'sold': 'Vendido', 'expired': 'Sem resposta'}
EXPIRE = timedelta(days=3)


def brl(v):
    s = f'{float(v or 0):,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
    return 'R$ ' + (s[:-3] if s.endswith(',00') else s)


class KitItem(BaseModel):
    product_id: str
    required: bool = True
    how: str = Field(default='', max_length=140)


class KitIn(BaseModel):
    active: bool = True
    items: List[KitItem] = Field(default_factory=list, max_length=12)
    discount_pct: float = Field(default=0, ge=0, le=90)
    send_on_done: bool = True
    review: bool = False


async def _services(company):
    import agenda
    s = await agenda.settings_for(company)
    return [x for x in s.get('services') or [] if x.get('active', True) is not False]


async def _products(cid, ids=None):
    q = {'company_id': cid, 'kind': 'produto'}
    if ids is not None: q['id'] = {'$in': list(ids)}
    return {p['id']: p for p in await db.products.find(q, {'_id': 0}).to_list(1000)}


def _kit_out(k, prods):
    items = []
    for it in k.get('items') or []:
        p = prods.get(it['product_id'])
        if not p or p.get('active') is False: continue
        items.append({**it, 'name': p['name'], 'price': p.get('price') or 0, 'stock': p.get('stock_qty') if p.get('stock_on') else None})
    full = round(sum(i['price'] for i in items), 2)
    req = round(sum(i['price'] for i in items if i['required']), 2)
    disc = k.get('discount_pct') or 0
    return {**{x: k.get(x) for x in ('service_id', 'service_name', 'active', 'discount_pct', 'send_on_done', 'review')}, 'items': items,
            'full': full, 'full_price': round(full * (1 - disc / 100), 2), 'required_price': req}


@router.get('/kits')
async def kits(user=Depends(current_user)):
    cid = user['company_id']
    svs = await _services(user['company'])
    prods = await _products(cid)
    ks = {k['service_id']: k for k in await db.kits.find({'company_id': cid}, {'_id': 0}).to_list(500)}
    return {'services': [{'id': s['id'], 'name': s['name'], 'kit': _kit_out(ks[s['id']], prods) if s['id'] in ks else None} for s in svs],
            'products': [{'id': p['id'], 'name': p['name'], 'price': p.get('price'), 'stock': p.get('stock_qty') if p.get('stock_on') else None}
                         for p in sorted(prods.values(), key=lambda x: x['name'].lower()) if p.get('active') is not False]}


@router.put('/kits/{service_id}')
async def save_kit(service_id: str, body: KitIn, request: Request, user=Depends(managers)):
    cid = user['company_id']
    sv = next((s for s in await _services(user['company']) if s['id'] == service_id), None)
    if not sv: raise HTTPException(404, 'Serviço não encontrado na agenda.')
    ids = [i.product_id for i in body.items]
    if len(set(ids)) != len(ids): raise HTTPException(400, 'O mesmo produto aparece duas vezes no kit.')
    prods = await _products(cid, ids)
    if any(i not in prods for i in ids): raise HTTPException(400, 'Só produtos de revenda (tipo Produto) entram no kit. Insumos do procedimento ficam de fora.')
    k = {'company_id': cid, 'service_id': service_id, 'service_name': sv['name'], **body.model_dump(), 'updated_at': now()}
    k['items'] = [{**i, 'how': i['how'].strip()} for i in k['items']]
    await db.kits.update_one({'company_id': cid, 'service_id': service_id}, {'$set': k}, upsert=True)
    await audit(request, user, 'Salvou kit de cuidados', sv['name'])
    return _kit_out(k, prods)


@router.delete('/kits/{service_id}')
async def del_kit(service_id: str, user=Depends(managers)):
    await db.kits.delete_one({'company_id': user['company_id'], 'service_id': service_id})
    return {'ok': True}


async def _kit_for(cid, service_id):
    k = await db.kits.find_one({'company_id': cid, 'service_id': service_id, 'active': True}, {'_id': 0})
    if not k or not k.get('items'): return None
    out = _kit_out(k, await _products(cid, [i['product_id'] for i in k['items']]))
    return out if out['items'] else None


@router.get('/kits/appointment/{appt_id}')
async def kit_for_appt(appt_id: str, user=Depends(current_user)):
    a = await db.appointments.find_one({'id': appt_id, 'company_id': user['company_id']}, {'_id': 0})
    if not a: raise HTTPException(404, 'Horário não encontrado.')
    k = await _kit_for(user['company_id'], a.get('service_id'))
    sent = await db.care_orders.find_one({'company_id': user['company_id'], 'appointment_id': appt_id}, {'_id': 0, 'id': 1, 'status': 1})
    return {'kit': k, 'sent': sent}


# ---------- montar e enviar ----------
def _pro_title(name):
    return (name or '').strip()


def _message(contact, svc, pro, items, note_txt, total, full):
    first = ((contact.get('name') or '').split(' ') or [''])[0]
    lines = [f'{first}, seus cuidados pós {svc.lower()} 💛' if first else f'Seus cuidados pós {svc.lower()} 💛', '']
    lines.append(f'{pro} indicou:' if pro else 'Indicados para você:')
    for i in items:
        lines.append(f'• {i["name"]}: {brl(i["price"])}')
        if i.get('how'): lines.append(f'   {i["how"]}')
    if note_txt: lines += ['', f'Recado: {note_txt}']
    lines += ['', f'Total: {brl(total)}' + (' (kit completo com desconto)' if full else '')]
    return '\n'.join(lines)


async def _send(company, order, by):
    import wachoice
    c = await db.contacts.find_one({'id': order['contact_id'], 'company_id': company['id']}, {'_id': 0})
    if not c: return order
    body = _message(c, order['service_name'], order.get('pro_name'), order['items'], order.get('note'), order['total'], order.get('full_kit'))
    try:
        who = await wachoice.nanda_name(company['id'])
        import restock
        tpl = None if wachoice.in_window(c) else await restock.care_template(company['id'])
        if tpl:  # fora das 24 h: modelo aprovado pela Meta, com respostas rápidas (chegam como texto)
            import automations
            first = ((c.get('name') or '').split(' ') or [''])[0] or 'tudo bem'
            await automations.send_template(company['id'], c, tpl, {'primeiro_nome': first, 'servico': order['service_name'].lower(),
                                                                    'produto': ', '.join(i['name'] for i in order['items']), 'valor': brl(order['total'])}, who)
        else:
            await wachoice.send_choices(company['id'], c, body, who, buttons=[(f'care_pick:{order["id"]}', PICK), (f'care_ship:{order["id"]}', SHIP), (f'care_no:{order["id"]}', NOPE)])
        upd = {'status': 'sent', 'sent_at': now(), 'why': None}
    except HTTPException as e:
        upd = {'status': 'unsent', 'why': e.detail}
    except Exception as e:
        log.exception('cuidados pós'); upd = {'status': 'unsent', 'why': 'Não deu para enviar agora.'}
    await db.care_orders.update_one({'id': order['id']}, {'$set': upd})
    if upd['status'] == 'sent': await note(company['id'], c['id'], f'Cuidados pós de {order["service_name"]} enviados: ' + ', '.join(i['name'] for i in order['items']) + '.')
    return {**order, **upd}


async def create_order(company, appt, product_ids, note_txt, by, review=False):
    cid = company['id']
    if (company.get('segment') or 'outro') not in KIT_SEG: raise HTTPException(400, 'Kits de cuidados pós são para clínicas e salões.')
    k = await _kit_for(cid, appt.get('service_id'))
    if not k: raise HTTPException(400, 'Este serviço não tem kit de cuidados ativo.')
    pick = [i for i in k['items'] if i['product_id'] in set(product_ids)]
    if not pick: raise HTTPException(400, 'Marque pelo menos um produto.')
    full = len(pick) == len(k['items']) and (k.get('discount_pct') or 0) > 0 and len(pick) > 1
    raw = round(sum(i['price'] for i in pick), 2)
    total = round(raw * (1 - (k['discount_pct'] or 0) / 100), 2) if full else raw
    ct = await db.contacts.find_one({'id': appt['contact_id'], 'company_id': cid}, {'_id': 0, 'name': 1})
    o = {'id': uid(), 'company_id': cid, 'contact_id': appt['contact_id'], 'contact_name': (ct or {}).get('name') or appt.get('contact_name'),
         'appointment_id': appt['id'], 'service_id': appt.get('service_id'), 'service_name': appt.get('service_name') or k['service_name'],
         'pro_id': appt.get('pro_id'), 'pro_name': appt.get('pro_name'), 'unit_name': appt.get('unit_name'), 'unit_address': appt.get('unit_address'),
         'items': [{'product_id': i['product_id'], 'name': i['name'], 'price': i['price'], 'how': i.get('how') or ''} for i in pick],
         'note': (note_txt or '').strip()[:300], 'raw': raw, 'total': total, 'full_kit': full, 'discount_pct': k['discount_pct'] if full else 0,
         'status': 'review' if review else 'sent', 'created_at': now(), 'by': by}
    await db.care_orders.delete_many({'company_id': cid, 'appointment_id': appt['id'], 'status': {'$in': ['review', 'unsent']}})
    await db.care_orders.insert_one(o.copy())
    return o if review else await _send(company, o, by)


KIT_SEG = ('clinica', 'salao')  # cuidados pós só fazem sentido nesses segmentos


async def on_done(company, appt, by):
    """Atendimento concluído: se o kit manda sozinho (sem a profissional conferir), sai com os itens obrigatórios."""
    if (company.get('segment') or 'outro') not in KIT_SEG: return None
    try:
        k = await _kit_for(company['id'], appt.get('service_id'))
        if not k or not k.get('send_on_done') or k.get('review'): return None
        if await db.care_orders.find_one({'company_id': company['id'], 'appointment_id': appt['id']}, {'_id': 1}): return None
        ids = [i['product_id'] for i in k['items'] if i['required']] or [i['product_id'] for i in k['items']]
        return await create_order(company, appt, ids, '', by)
    except Exception:
        log.exception('cuidados pós ao concluir'); return None


class CareIn(BaseModel):
    product_ids: List[str] = Field(min_length=1, max_length=12)
    note: str = Field(default='', max_length=300)


@router.post('/appointments/{appt_id}/care')
async def send_care(appt_id: str, body: CareIn, user=Depends(current_user)):
    a = await db.appointments.find_one({'id': appt_id, 'company_id': user['company_id']}, {'_id': 0})
    if not a: raise HTTPException(404, 'Horário não encontrado.')
    o = await create_order(user['company'], a, body.product_ids, body.note, user.get('impersonated_by') or user['name'])
    return _order_out(o)


# ---------- resposta da paciente ----------
async def on_choice(company_id, contact, kind, oid):
    from whatsapp import deliver
    import wachoice
    o = await db.care_orders.find_one({'id': oid, 'company_id': company_id, 'contact_id': contact['id']}, {'_id': 0})
    if not o: return False
    who = await wachoice.nanda_name(company_id)
    if o['status'] not in ('sent', 'unsent', 'ask_addr', 'pickup', 'delivery', 'declined'): return True
    if kind == 'care_pick':
        await db.care_orders.update_one({'id': oid}, {'$set': {'status': 'pickup', 'answered_at': now()}})
        where = f' na recepção da unidade {o["unit_name"]}' if o.get('unit_name') else ' na recepção'
        await note(company_id, contact['id'], 'Cuidados pós: vai retirar na recepção.')
        await deliver(company_id, contact, f'Perfeito! Deixamos separado{where}. Você paga na hora de retirar. 😊', None, who)
    elif kind == 'care_ship':
        await db.care_orders.update_one({'id': oid}, {'$set': {'status': 'ask_addr', 'answered_at': now()}})
        await deliver(company_id, contact, 'Combinado! Me manda o endereço completo para a entrega (rua, número, bairro e complemento). A recepção confirma com você o frete e o pagamento. 😊', None, who)
    else:
        await db.care_orders.update_one({'id': oid}, {'$set': {'status': 'declined', 'answered_at': now()}})
        await note(company_id, contact['id'], 'Cuidados pós: tocou em "Agora não".')
        await deliver(company_id, contact, 'Tudo bem! Se mudar de ideia, é só me chamar aqui. 😊', None, who)
    return True


async def on_text(company_id, contact, text):
    """Botão que chegou como texto, ou o endereço depois de "Entrega em casa". Devolve True se cuidou."""
    t = (text or '').strip()
    if not t: return False
    since = now() - EXPIRE
    o = await db.care_orders.find_one({'company_id': company_id, 'contact_id': contact['id'], 'status': 'ask_addr', 'answered_at': {'$gte': since}}, {'_id': 0}, sort=[('answered_at', -1)])
    if o and len(t) >= 8 and re.search(r'\d', t):
        from whatsapp import deliver
        import wachoice
        await db.care_orders.update_one({'id': o['id']}, {'$set': {'status': 'delivery', 'address': t[:300]}})
        await note(company_id, contact['id'], f'Cuidados pós: entrega em {t[:300]}.')
        await deliver(company_id, contact, 'Anotado! ✅ A recepção vai te chamar para combinar o frete e o pagamento.', None, await wachoice.nanda_name(company_id))
        return True
    low = t.lower()
    if low in (PICK.lower(), SHIP.lower(), NOPE.lower()):
        o = await db.care_orders.find_one({'company_id': company_id, 'contact_id': contact['id'], 'status': 'sent', 'sent_at': {'$gte': since}}, {'_id': 0}, sort=[('sent_at', -1)])
        if o:
            return await on_choice(company_id, contact, {PICK.lower(): 'care_pick', SHIP.lower(): 'care_ship'}.get(low, 'care_no'), o['id'])
    return False


# ---------- recepção ----------
def _order_out(o):
    out = {k: v for k, v in o.items() if k != '_id'}
    out['label'] = LABEL.get(o['status'], o['status'])
    return out


@router.get('/care/orders')
async def orders(user=Depends(current_user)):
    cid = user['company_id']
    await db.care_orders.update_many({'company_id': cid, 'status': 'sent', 'sent_at': {'$lt': now() - EXPIRE}}, {'$set': {'status': 'expired'}})
    rows = await db.care_orders.find({'company_id': cid, 'status': {'$in': list(OPEN)}}, {'_id': 0}).sort('created_at', -1).to_list(200)
    order = {'pickup': 0, 'delivery': 0, 'ask_addr': 1, 'unsent': 2, 'review': 3, 'sent': 4}
    rows.sort(key=lambda r: order.get(r['status'], 9))
    return [_order_out(r) for r in rows]


class OrderPatch(BaseModel):
    status: Optional[str] = Field(default=None, pattern='^(declined|pickup|delivery|resend)$')


@router.patch('/care/orders/{oid}')
async def patch_order(oid: str, body: OrderPatch, user=Depends(current_user)):
    o = await db.care_orders.find_one({'id': oid, 'company_id': user['company_id']}, {'_id': 0})
    if not o: raise HTTPException(404, 'Pedido não encontrado.')
    if body.status == 'resend':
        return _order_out(await _send(user['company'], o, user.get('impersonated_by') or user['name']))
    if body.status:
        await db.care_orders.update_one({'id': oid}, {'$set': {'status': body.status}})
        o['status'] = body.status
    return _order_out(o)


async def mark_sold(company_id, care_id, sale_id):
    if care_id:
        await db.care_orders.update_one({'id': care_id, 'company_id': company_id}, {'$set': {'status': 'sold', 'sale_id': sale_id, 'sold_at': now()}})


async def indicated_by(company, care_id):
    """Usuário do time ligado à profissional que indicou (se ela tiver um)."""
    o = await db.care_orders.find_one({'id': care_id, 'company_id': company['id']}, {'_id': 0, 'pro_id': 1})
    if not o or not o.get('pro_id'): return None
    import agenda
    s = await agenda.settings_for(company)
    p = next((x for x in s.get('pros') or [] if x.get('id') == o['pro_id']), None)
    return (p or {}).get('user_id')
