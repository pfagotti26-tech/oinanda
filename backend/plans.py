"""Planos (plano de tratamento / orçamento): a clínica monta até 3 opções, a Nanda manda o link pelo WhatsApp,
a cliente escolhe na página dela, paga o sinal no Pix (ou combina cartão na clínica) e anexa o comprovante.
O time confirma o sinal e o plano vira venda (com quem atende como vendedora).

Andamento: rascunho -> enviado -> visto -> aceito -> comprovante -> pago. Fora disso: venceu, cancelado.
O Pix é o "copia e cola" estático da chave da clínica (com o valor): o sistema não fica sabendo sozinho que caiu,
por isso alguém do time confirma (com o comprovante na tela).
Sem resposta em 2 dias, a Nanda retoma uma vez, se a conversa estiver aberta (dentro das 24 h); senão o plano
aparece em "Precisa de você" para alguém chamar.
"""
import re, secrets, logging, unicodedata, json, html as H
from datetime import timedelta
from typing import Optional, List, Literal
from fastapi import APIRouter, Request, Depends, HTTPException, UploadFile, File
from fastapi.responses import HTMLResponse, FileResponse, Response
from pydantic import BaseModel, Field
from core import db, now, uid, audit, current_user, managers
from whatsapp import aware, note, get_contact

router = APIRouter()
log = logging.getLogger('plans')
OPEN = ('sent', 'viewed')
LIVE = ('sent', 'viewed', 'accepted', 'proof')
NUDGE_AFTER = timedelta(days=2)
DEF = {'discount_pct': 0, 'installments': 1, 'deposit_pct': 20, 'valid_days': 7, 'pix_key': '', 'pix_name': '', 'pix_city': '',
       'color': '#2F7D74', 'nudge': True}
COLORS = ('#2F7D74', '#E8603F', '#5B3E8C', '#2F5DA8', '#B4548C', '#17212B')
ORC_SEG = ('loja', 'restaurante', 'outro', 'imobiliaria', 'infoproduto', 'servicos', 'escola')


def word(company):
    """'plano' em clínica, salão e studio; 'orçamento' no resto."""
    return 'orçamento' if (company.get('segment') or '') in ORC_SEG else 'plano'


def brl(v):
    s = f'{float(v or 0):,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
    return 'R$ ' + (s[:-3] if s.endswith(',00') else s)


async def settings(cid):
    s = await db.plan_settings.find_one({'company_id': cid}, {'_id': 0}) or {}
    return {**DEF, **s}


# ---------- contas ----------
def calc_option(o, p):
    sub = round(sum((i.get('price') or 0) * (i.get('qty') or 1) for i in o.get('items') or []), 2)
    pct = p.get('discount_pct') or 0
    disc = round(sub * pct / 100, 2)
    total = round(sub - disc, 2)
    sessions = sum(int(i.get('qty') or 1) for i in o.get('items') or [])
    visits = max([int(i.get('qty') or 1) for i in o.get('items') or []] or [0])
    every = max([int(i.get('every_days') or 0) for i in o.get('items') or []] or [0])
    inst = max(1, int(p.get('installments') or 1))
    dep = round(total * (p.get('deposit_pct') or 0) / 100, 2)
    return {'subtotal': sub, 'discount': disc, 'total': total, 'sessions': sessions, 'visits': visits, 'every_days': every,
            'per_session': round(total / sessions, 2) if sessions else None, 'installment': round(total / inst, 2), 'deposit': dep}


def chosen(p):
    return next((o for o in p.get('options') or [] if o['id'] == p.get('chosen')), None)


def main_option(p):
    return chosen(p) or next((o for o in p.get('options') or [] if o['id'] == p.get('rec')), None) or (p.get('options') or [None])[0]


def value_of(p):
    o = main_option(p)
    return calc_option(o, p)['total'] if o else 0


# ---------- Pix (copia e cola estático) ----------
def _f(id_, v): return f'{id_}{len(v):02d}{v}'


def _plain(s, n):
    s = unicodedata.normalize('NFKD', s or '').encode('ascii', 'ignore').decode()
    return re.sub(r'[^A-Za-z0-9 ]', '', s).strip().upper()[:n] or 'X'


def crc16(s):
    c = 0xFFFF
    for b in s.encode():
        c ^= b << 8
        for _ in range(8):
            c = ((c << 1) ^ 0x1021) if c & 0x8000 else (c << 1)
            c &= 0xFFFF
    return f'{c:04X}'


def pix_code(key, name, city, amount, txid='***'):
    mai = _f('00', 'br.gov.bcb.pix') + _f('01', key.strip())
    p = (_f('00', '01') + _f('26', mai) + _f('52', '0000') + _f('53', '986') + (_f('54', f'{amount:.2f}') if amount else '')
         + _f('58', 'BR') + _f('59', _plain(name, 25)) + _f('60', _plain(city, 15)) + _f('62', _f('05', re.sub(r'[^A-Za-z0-9]', '', txid)[:25] or '***')) + '6304')
    return p + crc16(p)


def qr_svg(code):
    import segno, io
    buf = io.BytesIO(); segno.make(code, error='m').save(buf, kind='svg', scale=5, border=2, dark='#17212B', omitsize=True, xmldecl=False)
    return buf.getvalue().decode()


# ---------- modelos de dados ----------
class ItemIn(BaseModel):
    product_id: Optional[str] = None
    name: str = Field(min_length=1, max_length=80)
    price: float = Field(ge=0, le=10_000_000)
    qty: int = Field(default=1, ge=1, le=60)
    every_days: Optional[int] = Field(default=None, ge=1, le=365)


class OptionIn(BaseModel):
    id: Optional[str] = None
    name: str = Field(default='', max_length=60)
    items: List[ItemIn] = Field(min_length=1, max_length=12)


class PlanIn(BaseModel):
    contact_id: str
    title: str = Field(min_length=2, max_length=80)
    options: List[OptionIn] = Field(min_length=1, max_length=3)
    rec: Optional[int] = Field(default=None, ge=0, le=2)      # opção em destaque ("mais escolhido")
    discount_pct: float = Field(default=0, ge=0, le=90)
    installments: int = Field(default=1, ge=1, le=24)
    deposit_pct: float = Field(default=0, ge=0, le=100)
    valid_days: int = Field(default=7, ge=1, le=60)
    pro_id: Optional[str] = Field(default=None, max_length=40)
    nudge: bool = True


class SetIn(BaseModel):
    discount_pct: float = Field(default=0, ge=0, le=90)
    installments: int = Field(default=1, ge=1, le=24)
    deposit_pct: float = Field(default=20, ge=0, le=100)
    valid_days: int = Field(default=7, ge=1, le=60)
    pix_key: str = Field(default='', max_length=77)
    pix_name: str = Field(default='', max_length=60)
    pix_city: str = Field(default='', max_length=40)
    color: str = Field(default='#2F7D74', pattern=r'^#[0-9a-fA-F]{6}$')
    nudge: bool = True


def _clean_options(body):
    opts = []
    for i, o in enumerate(body.options):
        items = [it.model_dump() for it in o.items]
        nm = o.name.strip() or (' + '.join(x['name'] for x in items)[:60])
        opts.append({'id': o.id or uid()[:8], 'name': nm, 'items': items})
    return opts


async def _pro(company, pro_id):
    if not pro_id: return None
    import agenda
    s = await agenda.settings_for(company)
    p = next((x for x in s.get('pros') or [] if x.get('id') == pro_id), None)
    return {'id': p['id'], 'name': p['name'], 'color': p.get('color'), 'user_id': p.get('user_id')} if p else None


def stage(p):
    st = p['status']
    vu = aware(p.get('valid_until'))
    if st in OPEN and vu and vu < now(): return 'expired'
    return st


def out(p, full=True):
    x = {k: v for k, v in p.items() if k not in ('_id', 'proof_path')}
    x['status'] = stage(p)
    x['value'] = value_of(p)
    x['calc'] = {o['id']: calc_option(o, p) for o in p.get('options') or []}
    x['has_proof'] = bool(p.get('proof_path'))
    return x


# ---------- ajustes ----------
@router.get('/plans/settings')
async def get_settings(user=Depends(current_user)):
    s = await settings(user['company_id'])
    s.pop('company_id', None)
    s['word'] = word(user['company'])
    t = await db.templates.find_one({'id': s.get('tpl_id'), 'company_id': user['company_id']}, {'_id': 0, 'status': 1}) if s.get('tpl_id') else None
    s['tpl'] = (t or {}).get('status')
    return s


@router.put('/plans/settings')
async def put_settings(body: SetIn, request: Request, user=Depends(managers)):
    cid = user['company_id']
    d = body.model_dump()
    if d['pix_key'] and (not d['pix_name'].strip() or not d['pix_city'].strip()):
        raise HTTPException(400, 'Para o Pix, informe também o nome de quem recebe e a cidade (aparecem no app do banco).')
    await db.plan_settings.update_one({'company_id': cid}, {'$set': {'company_id': cid, **d, 'updated_at': now()}}, upsert=True)
    await ensure_template(user['company'])
    await audit(request, user, 'Ajustou o padrão dos planos', '')
    return await get_settings(user)


def tpl_body(company):
    w = word(company)
    return f'Oi, {{primeiro_nome}}! Seu {w} de {{plano}} está pronto, com os valores e as formas de pagamento: {{link}} Qualquer dúvida, é só responder aqui.'


async def ensure_template(company):
    """Mensagem aprovada pela Meta para mandar o plano a quem não fala com a clínica há mais de 24 h. Criada uma vez."""
    cid = company['id']; s = await settings(cid)
    if s.get('tpl_id') and await db.templates.find_one({'id': s['tpl_id'], 'company_id': cid, 'status': {'$ne': 'REJECTED'}}, {'_id': 1}): return
    if not await db.wa_numbers.find_one({'company_id': cid}, {'_id': 1}): return
    import automations
    try:
        t = await automations.create_template(cid, f'{word(company).capitalize()} enviado', tpl_body(company), 'UTILITY')
        await db.plan_settings.update_one({'company_id': cid}, {'$set': {'company_id': cid, 'tpl_id': t['id']}}, upsert=True)
    except HTTPException as e:
        log.warning('modelo do plano: %s', e.detail)


# ---------- montar ----------
@router.get('/plans/start')
async def start(contact_id: Optional[str] = None, user=Depends(current_user)):
    """O que a tela de montar precisa: padrão, catálogo, profissionais, modelos (planos já enviados) e o contato."""
    company = user['company']; cid = company['id']
    cat = await db.products.find({'company_id': cid, 'active': {'$ne': False}}, {'_id': 0, 'id': 1, 'name': 1, 'price': 1, 'kind': 1, 'category': 1}).sort('name', 1).to_list(1000)
    import agenda
    s = await agenda.settings_for(company)
    pros = [{'id': p['id'], 'name': p['name'], 'color': p.get('color')} for p in s.get('pros') or [] if p.get('active', True)]
    seen, models = set(), []
    for p in await db.plans.find({'company_id': cid, 'status': {'$ne': 'draft'}}, {'_id': 0, 'title': 1, 'options': 1, 'rec': 1}).sort('created_at', -1).to_list(60):
        k = p['title'].strip().lower()
        if k in seen: continue
        seen.add(k); models.append({'title': p['title'], 'options': p['options'], 'rec': p.get('rec')})
        if len(models) >= 6: break
    c = None
    if contact_id:
        cc = await get_contact(user, contact_id)
        import wachoice
        c = {'id': cc['id'], 'name': cc.get('name'), 'window': wachoice.in_window(cc)}
    return {'settings': await get_settings(user), 'catalog': cat, 'pros': pros, 'models': models, 'contact': c, 'company': company.get('name') or ''}


async def _save(user, body: PlanIn, p=None):
    c = await get_contact(user, body.contact_id)
    opts = _clean_options(body)
    rec = opts[body.rec]['id'] if body.rec is not None and body.rec < len(opts) else None
    d = {'contact_id': c['id'], 'contact_name': c.get('name') or '', 'title': body.title.strip(), 'options': opts, 'rec': rec,
         'discount_pct': body.discount_pct, 'installments': body.installments, 'deposit_pct': body.deposit_pct, 'valid_days': body.valid_days,
         'pro': await _pro(user['company'], body.pro_id), 'nudge': body.nudge, 'updated_at': now()}
    return c, d


@router.post('/plans')
async def create(body: PlanIn, request: Request, user=Depends(current_user)):
    c, d = await _save(user, body)
    p = {'id': uid(), 'company_id': user['company_id'], **d, 'status': 'draft', 'token': secrets.token_urlsafe(9), 'views': 0, 'events': [],
         'created_by': user['id'], 'created_by_name': user.get('impersonated_by') or user['name'], 'created_at': now()}
    await db.plans.insert_one(p.copy())
    await audit(request, user, f'Montou um {word(user["company"])}', f'{c.get("name")} · {d["title"]}')
    return out(p)


async def _get(user, pid):
    p = await db.plans.find_one({'id': pid, 'company_id': user['company_id']}, {'_id': 0})
    if not p: raise HTTPException(404, 'Plano não encontrado.')
    await get_contact(user, p['contact_id'])  # atendente só vê os dos clientes dele
    return p


@router.get('/plans/{pid}')
async def get_plan(pid: str, user=Depends(current_user)):
    return out(await _get(user, pid))


@router.put('/plans/{pid}')
async def edit(pid: str, body: PlanIn, request: Request, user=Depends(current_user)):
    p = await _get(user, pid)
    if stage(p) not in ('draft', 'sent', 'viewed', 'expired'): raise HTTPException(400, 'Este plano já foi aceito: não dá mais para mudar.')
    c, d = await _save(user, body, p)
    if p['status'] != 'draft': d['valid_until'] = now() + timedelta(days=body.valid_days)
    await db.plans.update_one({'id': pid}, {'$set': d})
    return out({**p, **d})


@router.delete('/plans/{pid}')
async def delete(pid: str, request: Request, user=Depends(current_user)):
    p = await _get(user, pid)
    if p['status'] != 'draft': raise HTTPException(400, 'Plano já enviado não se apaga: cancele.')
    await db.plans.delete_one({'id': pid})
    return {'ok': True}


def link(p):
    from whatsapp import PUBLIC_URL
    return f'{PUBLIC_URL}/p/{p["token"]}'


def _ev(what, by=None):
    return {'at': now(), 'what': what, 'by': by}


async def _deliver(company, p, c, text):
    """Dentro das 24 h: mensagem com botão "Ver meu plano". Fora: o modelo aprovado pela Meta."""
    import wachoice, automations, whatsapp
    cid = company['id']; who = await wachoice.nanda_name(cid)
    if wachoice.in_window(c):
        n = await db.wa_numbers.find_one({'company_id': cid}, {'_id': 0})
        try:
            inter = {'type': 'cta_url', 'body': {'text': text[:1024]}, 'action': {'name': 'cta_url', 'parameters': {'display_text': f'Ver meu {word(company)}'[:20], 'url': link(p)}}}
            res = await whatsapp.graph('POST', f'/{n["phone_number_id"]}/messages', whatsapp.decrypt(n['token_enc']),
                                       {'messaging_product': 'whatsapp', **whatsapp.wa_to(c), 'type': 'interactive', 'interactive': inter})
            msg = {'id': uid(), 'company_id': cid, 'contact_id': c['id'], 'dir': 'out', 'type': 'interactive', 'text': text + '\n' + link(p),
                   'wa_msg_id': ((res.get('messages') or [{}])[0]).get('id'), 'status': 'sent', 'by_id': None, 'by': who, 'at': now()}
            await db.messages.insert_one(msg.copy())
            await db.contacts.update_one({'id': c['id']}, {'$set': {'last_at': msg['at'], 'last_text': text[:200], 'last_dir': 'out', 'last_by': who}})
        except HTTPException:
            await whatsapp.deliver(cid, c, text + '\n' + link(p), None, who)
        return 'na conversa'
    await ensure_template(company)
    s = await settings(cid)
    tpl = await db.templates.find_one({'id': s.get('tpl_id'), 'company_id': cid}, {'_id': 0}) if s.get('tpl_id') else None
    if not tpl or tpl.get('status') != 'APPROVED':
        raise HTTPException(400, f'{(c.get("name") or "A cliente").split(" ")[0]} não fala com você há mais de 24 horas e a mensagem de {word(company)} ainda não foi aprovada pela Meta. '
                                 'Copie o link e mande de outro jeito, ou espere ela chamar.')
    first = ((c.get('name') or '').split(' ') or [''])[0] or 'tudo bem'
    await automations.send_template(cid, c, tpl, {'primeiro_nome': first, 'plano': p['title'], 'link': link(p)}, who)
    return 'pelo modelo aprovado'


def send_text(company, p, c):
    first = ((c.get('name') or '').split(' ') or [''])[0]
    o = main_option(p); k = calc_option(o, p) if o else {}
    extra = f', {k["visits"]} sessões' if k.get('visits', 0) > 1 else ''
    w = word(company)
    many = len(p.get('options') or []) > 1
    return (f'Oi, {first}! Seu {w} de {p["title"][:1].lower() + p["title"][1:] if p["title"][1:2].islower() else p["title"]}{extra} está pronto. '
            + ('Separei algumas opções para você escolher, com os valores e as formas de pagamento.' if many else 'Estão aí os valores e as formas de pagamento.'))


@router.post('/plans/{pid}/send')
async def send(pid: str, request: Request, user=Depends(current_user)):
    p = await _get(user, pid); company = user['company']
    if stage(p) not in ('draft', 'sent', 'viewed', 'expired'): raise HTTPException(400, 'Este plano já foi aceito.')
    c = await get_contact(user, p['contact_id'])
    if c.get('opt_out'): raise HTTPException(400, 'Este cliente pediu para não receber mensagens.')
    how = await _deliver(company, p, c, send_text(company, p, c))
    who = user.get('impersonated_by') or user['name']
    st = {'status': 'sent' if p['status'] in ('draft', 'sent', 'expired') else p['status'], 'sent_at': now(), 'valid_until': now() + timedelta(days=p['valid_days']), 'nudged_at': None}
    await db.plans.update_one({'id': pid}, {'$set': st, '$push': {'events': _ev('enviado ' + how, who)}})
    await note(company['id'], c['id'], f'{who} enviou o {word(company)} "{p["title"]}" ({brl(value_of(p))}) {how}.')
    await audit(request, user, f'Enviou {word(company)}', f'{c.get("name")} · {p["title"]}')
    return out({**p, **st})


class NudgeIn(BaseModel):
    text: str = Field(min_length=2, max_length=1000)


def nudge_text(company, p):
    first = ((p.get('contact_name') or '').split(' ') or [''])[0]
    w = word(company)
    if p['status'] == 'viewed':
        return f'Oi, {first}! Vi que você deu uma olhada no {w} de {p["title"]}. Ficou alguma dúvida? Se quiser, a gente ajusta do seu jeito.'
    return f'Oi, {first}! Conseguiu ver o {w} de {p["title"]} que te mandei? Qualquer dúvida, é só me chamar por aqui.'


@router.post('/plans/{pid}/nudge')
async def nudge(pid: str, body: NudgeIn, request: Request, user=Depends(current_user)):
    p = await _get(user, pid)
    c = await get_contact(user, p['contact_id'])
    import wachoice, whatsapp
    if not wachoice.in_window(c): raise HTTPException(400, 'Ela não fala com você há mais de 24 horas: o WhatsApp só deixa mandar mensagem livre dentro desse prazo. Mande o plano de novo (vai pelo modelo aprovado).')
    who = user.get('impersonated_by') or user['name']
    await whatsapp.deliver(user['company_id'], c, body.text.strip(), user['id'], who)
    await db.plans.update_one({'id': pid}, {'$set': {'nudged_at': now()}, '$push': {'events': _ev('chamou de novo', who)}})
    return {'ok': True}


class ExtendIn(BaseModel):
    days: int = Field(default=7, ge=1, le=60)


@router.post('/plans/{pid}/extend')
async def extend(pid: str, body: ExtendIn, user=Depends(current_user)):
    p = await _get(user, pid)
    if p['status'] not in OPEN: raise HTTPException(400, 'Só plano em aberto ganha mais prazo.')
    base = max(now(), aware(p.get('valid_until')) or now())
    vu = base + timedelta(days=body.days)
    await db.plans.update_one({'id': pid}, {'$set': {'valid_until': vu}, '$push': {'events': _ev(f'prazo até {vu:%d/%m}', user['name'])}})
    return out({**p, 'valid_until': vu})


@router.post('/plans/{pid}/cancel')
async def cancel(pid: str, request: Request, user=Depends(current_user)):
    p = await _get(user, pid)
    if p['status'] in ('paid', 'cancelled'): raise HTTPException(400, 'Este plano não pode ser cancelado.')
    await db.plans.update_one({'id': pid}, {'$set': {'status': 'cancelled'}, '$push': {'events': _ev('cancelado', user['name'])}})
    return {'ok': True}


class ConfirmIn(BaseModel):
    option_id: Optional[str] = None
    payment: Literal['pix', 'cartao_credito', 'cartao_debito', 'dinheiro', 'transferencia', 'outro', ''] = ''


@router.post('/plans/{pid}/confirm')
async def confirm(pid: str, body: ConfirmIn, request: Request, user=Depends(current_user)):
    """Sinal recebido: o plano vira venda (opção escolhida, com o desconto do plano) e sai das pendências."""
    p = await _get(user, pid)
    if p['status'] in ('paid', 'cancelled', 'draft'): raise HTTPException(400, 'Este plano não está esperando pagamento.')
    oid = body.option_id or p.get('chosen') or (p.get('rec') if len(p['options']) > 1 else p['options'][0]['id'])
    o = next((x for x in p['options'] if x['id'] == oid), None)
    if not o: raise HTTPException(400, 'Escolha qual opção a cliente fechou.')
    k = calc_option(o, p); pct = p.get('discount_pct') or 0
    import sales as S
    items = [S.ItemIn(product_id=i.get('product_id'), name=i['name'], qty=i['qty'], price=i['price'],
                      discount=round(i['price'] * i['qty'] * pct / 100, 2)) for i in o['items']]
    sellers = None
    uid_ = (p.get('pro') or {}).get('user_id')
    if uid_ and await db.users.find_one({'id': uid_, 'company_id': user['company_id']}, {'_id': 1}): sellers = [S.SellerIn(user_id=uid_, pct=100)]
    pay = body.payment or ('pix' if p.get('pay') == 'pix' else '')
    notes = f'{word(user["company"]).capitalize()} "{p["title"]}"' + (f' · sinal de {brl(k["deposit"])}' if k['deposit'] else '')
    sale = await S.create_sale(S.SaleIn(contact_id=p['contact_id'], items=items, payment=pay, sellers=sellers, notes=notes, promo_ids=[],
                                        installments=p.get('installments') or 1 if pay == 'cartao_credito' else 1), request, user)
    st = {'status': 'paid', 'chosen': oid, 'paid_at': now(), 'sale_id': sale['id']}
    await db.plans.update_one({'id': pid}, {'$set': st, '$push': {'events': _ev('sinal confirmado: virou venda', user['name'])}})
    return out({**p, **st})


@router.get('/plans/{pid}/proof')
async def proof(pid: str, user=Depends(current_user)):
    p = await db.plans.find_one({'id': pid, 'company_id': user['company_id']}, {'_id': 0})
    if not p or not p.get('proof_path'): raise HTTPException(404, 'Sem comprovante.')
    return FileResponse(p['proof_path'], media_type=p.get('proof_mime') or 'application/octet-stream')


# ---------- acompanhar ----------
def why(p, tz=None):
    st = stage(p); t = now()
    if st == 'proof': return ('proof', 'Anexou o comprovante', 1)
    if st == 'accepted' and p.get('pay') == 'card': return ('card', 'Vai pagar no cartão na clínica', 2)
    if st == 'accepted': return ('accepted', 'Escolheu e não mandou o comprovante', 3)
    vu = aware(p.get('valid_until'))
    if st in OPEN and vu and vu - t < timedelta(days=1):
        today = vu.astimezone(tz).date() == t.astimezone(tz).date() if tz else vu - t < timedelta(hours=12)
        return ('soon', 'Vence hoje' if today else 'Vence amanhã', 5)
    if st == 'viewed' and (p.get('views') or 0) >= 1 and aware(p.get('viewed_at')) and t - aware(p['viewed_at']) > timedelta(hours=20):
        return ('seen', f'Viu {p["views"]} vez' + ('es' if p['views'] > 1 else '') + ', não respondeu', 4)
    return None


@router.get('/plans')
async def list_plans(per: Literal['month', 'last'] = 'month', contact_id: Optional[str] = None, user=Depends(current_user)):
    company = user['company']; cid = company['id']
    import agenda
    tz = agenda.tz_of(company); t = now().astimezone(tz)
    m0 = t.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if per == 'last': m1 = m0; m0 = (m0 - timedelta(days=1)).replace(day=1)
    else: m1 = None
    q = {'company_id': cid}
    if contact_id: q['contact_id'] = contact_id
    if user['role'] == 'agent':
        mine = [c['id'] for c in await db.contacts.find({'company_id': cid, 'assigned_to': {'$in': [None, user['id']]}}, {'_id': 0, 'id': 1}).to_list(20000)]
        q['contact_id'] = {'$in': mine} if not contact_id else (contact_id if contact_id in mine else '-')
    rows = await db.plans.find(q, {'_id': 0}).sort('created_at', -1).to_list(2000)
    if contact_id: return {'items': [out(p) for p in rows], 'word': word(company)}
    sent = [p for p in rows if p.get('sent_at') and aware(p['sent_at']) >= m0 and (not m1 or aware(p['sent_at']) < m1)]
    f = {'sent': len(sent), 'viewed': sum(1 for p in sent if p.get('viewed_at')), 'accepted': sum(1 for p in sent if p.get('accepted_at')),
         'paid': sum(1 for p in sent if p['status'] == 'paid')}
    live = [p for p in rows if stage(p) in LIVE]
    need, wait = [], []
    for p in live:
        w = why(p, tz)
        (need if w else wait).append((w, p))
    need.sort(key=lambda x: (x[0][2], -(aware(x[1].get('sent_at')) or now()).timestamp()))
    return {'word': word(company), 'funnel': f, 'open_value': round(sum(value_of(p) for p in live), 2), 'open_count': len(live),
            'need': [{**out(p), 'why': w[0], 'why_txt': w[1]} for w, p in need], 'wait': [out(p) for _, p in wait],
            'drafts': [out(p) for p in rows if p['status'] == 'draft'][:10],
            'done': [out(p) for p in rows if stage(p) in ('paid', 'expired', 'cancelled')][:30]}


async def bell(user):
    """Para o sininho: planos esperando alguém do time."""
    cid = user['company_id']
    rows = await db.plans.find({'company_id': cid, 'status': {'$in': ['proof', 'accepted']}}, {'_id': 0, 'id': 1, 'contact_name': 1, 'status': 1, 'pay': 1, 'title': 1, 'proof_at': 1, 'accepted_at': 1}).to_list(50)
    return rows


# ---------- rotina ----------
async def tick():
    """Nanda retoma (uma vez, só dentro das 24 h) quem não respondeu em 2 dias."""
    import wachoice, whatsapp, automations
    t = now()
    for p in await db.plans.find({'status': {'$in': list(OPEN)}, 'nudge': True, 'nudged_at': None, 'sent_at': {'$lte': t - NUDGE_AFTER}, 'valid_until': {'$gt': t}}, {'_id': 0}).to_list(500):
        co = await db.companies.find_one({'id': p['company_id'], 'status': 'active'}, {'_id': 0})
        if not co or automations.in_quiet(co): continue
        c = await db.contacts.find_one({'id': p['contact_id'], 'company_id': p['company_id']}, {'_id': 0})
        if not c or c.get('opt_out'): continue
        li = aware(c.get('last_in_at'))
        if li and li > aware(p['sent_at']): # ela já respondeu depois do envio: conversa segue com o time
            await db.plans.update_one({'id': p['id']}, {'$set': {'nudged_at': t}}); continue
        if not wachoice.in_window(c): continue
        try:
            who = await wachoice.nanda_name(co['id'])
            await whatsapp.deliver(co['id'], c, nudge_text(co, p), None, who)
            await db.plans.update_one({'id': p['id']}, {'$set': {'nudged_at': t}, '$push': {'events': _ev('a Nanda retomou', who)}})
        except Exception:
            log.exception('retomar plano %s', p['id'])


# ---------- página da cliente ----------
async def _by_token(token):
    if not re.fullmatch(r'[A-Za-z0-9_-]{8,24}', token or ''): raise HTTPException(404, 'Link inválido.')
    p = await db.plans.find_one({'token': token}, {'_id': 0})
    if not p or p['status'] in ('draft', 'cancelled'): raise HTTPException(404, 'Este link não está mais disponível.')
    return p


async def public(p):
    co = await db.companies.find_one({'id': p['company_id']}, {'_id': 0, 'name': 1, 'segment': 1, 'legal_name': 1}) or {}
    s = await settings(p['company_id'])
    opts = [{'id': o['id'], 'name': o['name'], 'items': [{'name': i['name'], 'qty': i['qty'], 'every_days': i.get('every_days'), 'price': i['price']} for i in o['items']],
             **calc_option(o, p)} for o in p['options']]
    n = await db.wa_numbers.find_one({'company_id': p['company_id']}, {'_id': 0, 'display_phone': 1})
    st = stage(p)
    d = {'company': co.get('name') or '', 'word': word(co), 'color': s.get('color') or DEF['color'], 'first': ((p.get('contact_name') or '').split(' ') or [''])[0],
         'title': p['title'], 'options': opts, 'rec': p.get('rec'), 'chosen': p.get('chosen'), 'status': st, 'pay': p.get('pay'),
         'discount_pct': p.get('discount_pct') or 0, 'installments': p.get('installments') or 1, 'deposit_pct': p.get('deposit_pct') or 0,
         'valid_until': aware(p.get('valid_until')).isoformat() if p.get('valid_until') else None, 'pro': {'name': (p.get('pro') or {}).get('name'), 'color': (p.get('pro') or {}).get('color')} if p.get('pro') else None,
         'pix': bool(s.get('pix_key')), 'pix_name': s.get('pix_name') or co.get('legal_name') or co.get('name') or '',
         'wa': re.sub(r'\D', '', (n or {}).get('display_phone') or ''), 'has_proof': bool(p.get('proof_path'))}
    if p.get('chosen') and s.get('pix_key') and p.get('pay') == 'pix':
        o = chosen(p); dep = calc_option(o, p)['deposit'] or calc_option(o, p)['total']
        code = pix_code(s['pix_key'], s.get('pix_name') or co.get('name') or '', s.get('pix_city') or 'BRASIL', dep, 'PLANO' + p['token'][:10])
        d['pix_code'] = code; d['pix_qr'] = qr_svg(code); d['pix_value'] = dep
    return d


@router.get('/pub/p/{token}/data')
async def pub_data(token: str):
    return await public(await _by_token(token))


@router.post('/pub/p/{token}/view')
async def pub_view(token: str):
    p = await _by_token(token)
    st = {'views': (p.get('views') or 0) + 1, 'last_view_at': now()}
    ev = None
    if p['status'] == 'sent': st.update(status='viewed', viewed_at=now()); ev = _ev('a cliente abriu')
    await db.plans.update_one({'id': p['id']}, {'$set': st, **({'$push': {'events': ev}} if ev else {})})
    return {'ok': True}


class ChooseIn(BaseModel):
    option_id: str = Field(max_length=20)
    pay: Literal['pix', 'card'] = 'pix'


@router.post('/pub/p/{token}/choose')
async def pub_choose(token: str, body: ChooseIn):
    p = await _by_token(token)
    if stage(p) == 'expired': raise HTTPException(400, 'Este plano venceu. Fale com a clínica para receber um novo.')
    if p['status'] in ('proof', 'paid'): raise HTTPException(400, 'Este plano já foi fechado.')
    if not any(o['id'] == body.option_id for o in p['options']): raise HTTPException(400, 'Opção não encontrada.')
    s = await settings(p['company_id'])
    pay = body.pay if s.get('pix_key') else 'card'
    o = next(x for x in p['options'] if x['id'] == body.option_id)
    st = {'status': 'accepted', 'chosen': body.option_id, 'pay': pay, 'accepted_at': p.get('accepted_at') or now()}
    await db.plans.update_one({'id': p['id']}, {'$set': st, '$push': {'events': _ev(f'escolheu "{o["name"]}" · ' + ('Pix' if pay == 'pix' else 'cartão na clínica'))}})
    await note(p['company_id'], p['contact_id'], f'Aceitou o plano "{p["title"]}": {o["name"]} ({brl(calc_option(o, p)["total"])}), ' + ('vai pagar o sinal no Pix.' if pay == 'pix' else 'vai pagar no cartão na clínica.'))
    return await public({**p, **st})


@router.post('/pub/p/{token}/proof')
async def pub_proof(token: str, file: UploadFile = File(...)):
    p = await _by_token(token)
    if p['status'] not in ('accepted', 'proof'): raise HTTPException(400, 'Escolha a opção antes de mandar o comprovante.')
    mime = (file.content_type or '').lower()
    if mime not in ('image/jpeg', 'image/png', 'image/webp', 'image/heic', 'application/pdf'): raise HTTPException(400, 'Mande uma foto ou PDF do comprovante.')
    data = await file.read(8 * 1024 * 1024 + 1)
    if len(data) > 8 * 1024 * 1024: raise HTTPException(400, 'Arquivo grande demais (máximo 8 MB).')
    import media
    d = media.media_dir() / 'plans'; d.mkdir(parents=True, exist_ok=True)
    ext = {'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp', 'image/heic': 'heic', 'application/pdf': 'pdf'}[mime]
    path = d / f'{p["id"]}.{ext}'
    path.write_bytes(data)
    st = {'status': 'proof', 'proof_path': str(path), 'proof_mime': mime, 'proof_at': now()}
    await db.plans.update_one({'id': p['id']}, {'$set': st, '$push': {'events': _ev('mandou o comprovante')}})
    await note(p['company_id'], p['contact_id'], f'Mandou o comprovante do sinal do plano "{p["title"]}". Confira em Vendas › Planos.')
    return await public({**p, **st})


PAGE = open(__file__.replace('plans.py', 'plan_page.html'), encoding='utf-8').read() if __file__ else ''


@router.get('/pub/p/{token}', response_class=HTMLResponse)
async def pub_page(token: str):
    try:
        d = await public(await _by_token(token))
    except HTTPException as e:
        return HTMLResponse(f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Link indisponível</title>'
                            f'<body style="font-family:system-ui;padding:40px 20px;color:#17212B;background:#F6F8F7"><h2>{H.escape(e.detail)}</h2></body>', status_code=e.status_code)
    title = f'{d["word"].capitalize()} · {d["company"]}'
    return HTMLResponse(PAGE.replace('__TITLE__', H.escape(title)).replace('__DESC__', H.escape(f'{d["first"]}, seu {d["word"]} de {d["title"]} está pronto.'))
                        .replace('__COLOR__', d['color']).replace('__DATA__', json.dumps(d, default=str).replace('</', '<\\/')).replace('__TOKEN__', token),
                        headers={'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex'})
