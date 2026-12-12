"""Ficha clínica e antes e depois (só para clínicas de estética e saúde).

A clínica manda pelo WhatsApp um link para a paciente responder a anamnese, ler os termos, marcar o que
autoriza sobre as fotos e assinar com o dedo. Fica guardado: as respostas, o texto exato dos termos que ela leu
(com a versão), a assinatura, a data, o IP e o aparelho.

Fotos de antes e depois só entram com a autorização de prontuário assinada. Ficam fora da pasta pública,
sem os dados escondidos do arquivo (local, aparelho), e cada vez que alguém do time abre a ficha ou uma foto
fica registrado. A paciente recebe as fotos dela por um link pessoal que vence em 7 dias, se autorizou.
Não existe botão de publicar: a autorização de divulgação é só registrada, para a clínica consultar.

Os termos vêm com um modelo inicial. Cada clínica revisa com o próprio jurídico, completa o que está entre
colchetes e confirma a revisão antes do primeiro envio.
"""
import re, secrets, logging, hashlib, base64, io, json, html as H
from datetime import timedelta, date
from typing import Optional, List, Literal
from fastapi import APIRouter, Request, Depends, HTTPException, UploadFile, File, Form
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field
from core import db, now, uid, audit, current_user, client_ip
from whatsapp import aware, note, get_contact

router = APIRouter()
log = logging.getLogger('clinical')
SEGS = ('clinica',)
LINK_DAYS = 7
MAX_PHOTO = 15 * 1024 * 1024

QUESTIONS = [
    {'id': 'alergia', 'text': 'Tem alergia a algum medicamento, anestésico, cosmético ou alimento?', 'kind': 'yn', 'detail': 'Qual?', 'alert': True, 'label': 'Alergia'},
    {'id': 'remedio', 'text': 'Usa algum medicamento ou suplemento hoje?', 'kind': 'yn', 'detail': 'Quais?', 'alert': True, 'label': 'Medicamento'},
    {'id': 'gestante', 'text': 'Está gestante ou amamentando?', 'kind': 'yn', 'detail': '', 'alert': True, 'label': 'Gestante ou amamentando'},
    {'id': 'doenca', 'text': 'Tem alguma doença ou condição de saúde (por exemplo diabetes, pressão alta, doença autoimune, problema de cicatrização)?', 'kind': 'yn', 'detail': 'Qual?', 'alert': True, 'label': 'Condição de saúde'},
    {'id': 'herpes', 'text': 'Já teve herpes na região que vai ser tratada?', 'kind': 'yn', 'detail': '', 'alert': True, 'label': 'Herpes na região'},
    {'id': 'implante', 'text': 'Tem marca-passo, prótese metálica ou implante na região?', 'kind': 'yn', 'detail': 'Qual?', 'alert': True, 'label': 'Implante'},
    {'id': 'antes', 'text': 'Fez algum procedimento estético nos últimos 6 meses?', 'kind': 'yn', 'detail': 'Qual e quando?', 'alert': False, 'label': 'Já fez antes'},
    {'id': 'objetivo', 'text': 'O que você espera do tratamento?', 'kind': 'text', 'detail': '', 'alert': False, 'label': 'Objetivo'},
]

TERM_FICHA = """Eu, {paciente}, autorizo {clinica} a coletar, guardar e usar as informações de saúde que respondi nesta ficha (como alergias, medicamentos e condições de saúde) para avaliar e realizar os meus atendimentos com segurança.

Declaro que as informações são verdadeiras e que vou avisar a clínica se alguma delas mudar.

Essas informações ficam guardadas com acesso só dos profissionais que me atendem. Não são vendidas nem repassadas a terceiros, a não ser quando a lei exigir.

As informações ficam guardadas por [PRAZO DE GUARDA, definido com o seu jurídico conforme a profissão de quem atende].

Posso pedir a qualquer momento para ver, corrigir ou receber uma cópia dos meus dados, e tirar dúvidas sobre como são usados, pelo contato da clínica: {contato}.

Este consentimento segue a Lei Geral de Proteção de Dados (Lei 13.709/2018)."""

TERM_IMG = """Eu, {paciente}, autorizo {clinica} a fotografar as áreas tratadas antes, durante e depois dos meus procedimentos, somente para os usos que marquei nesta ficha:

• Prontuário: acompanhar a evolução do meu tratamento. As fotos ficam guardadas com acesso só dos profissionais que me atendem.
• Receber as minhas fotos: a clínica pode me mandar as minhas fotos por um link pessoal, que vence em alguns dias.
• Divulgação: a clínica pode usar as fotos em materiais e redes sociais da própria clínica, [COMO: por exemplo, sem mostrar o meu rosto e sem o meu nome].

Esta autorização é gratuita. Posso mudar ou cancelar qualquer uma dessas opções quando quiser, pelo link que recebo da clínica ou falando com ela. Se eu cancelar a divulgação, a clínica para de usar as fotos em novas publicações e retira as já publicadas em até [PRAZO PARA RETIRAR].

Esta autorização segue o Código Civil (art. 20) e a Lei Geral de Proteção de Dados (Lei 13.709/2018)."""

IMG_KEYS = ('prontuario', 'paciente', 'divulgacao')
IMG_LABEL = {'prontuario': 'Fotos no prontuário', 'paciente': 'Receber as fotos', 'divulgacao': 'Divulgação nas redes da clínica'}
PH = re.compile(r'\[[^\]\n]{3,}\]')


def placeholders(*texts):
    return [m.group(0) for t in texts for m in PH.finditer(t or '')]


def clinic_only(company):
    if (company.get('segment') or '') not in SEGS:
        raise HTTPException(404, 'A ficha clínica é só para clínicas.')


async def settings(cid):
    s = await db.clinical_settings.find_one({'company_id': cid}, {'_id': 0}) or {}
    if not s.get('color'):
        ps = await db.plan_settings.find_one({'company_id': cid}, {'_id': 0, 'color': 1}) or {}
        s['color'] = ps.get('color')
    return {'questions': s.get('questions') or QUESTIONS, 'term_ficha': s.get('term_ficha') or TERM_FICHA, 'term_img': s.get('term_img') or TERM_IMG,
            'version': s.get('version') or 1, 'reviewed': bool(s.get('reviewed')), 'reviewed_by': s.get('reviewed_by'), 'reviewed_at': s.get('reviewed_at'),
            'contact': s.get('contact') or '', 'color': s.get('color') or '#2F7D74', 'tpl_id': s.get('tpl_id')}


async def can_see(user):
    """Ficha clínica é para quem atende: dono, gestor ou quem está ligado a um profissional da agenda."""
    clinic_only(user['company'])
    if user['role'] in ('owner', 'manager'): return True
    import agenda
    s = await agenda.settings_for(user['company'])
    if any(p.get('user_id') == user['id'] for p in s.get('pros') or []): return True
    raise HTTPException(403, 'A ficha clínica é só para os profissionais que atendem.')


async def pro_user(user=Depends(current_user)):
    await can_see(user)
    return user


async def mgr_user(user=Depends(current_user)):
    clinic_only(user['company'])
    if user['role'] not in ('owner', 'manager'): raise HTTPException(403, 'Só o dono ou um gestor muda a ficha e os termos.')
    return user


async def log_access(request, user, contact_id, what):
    await db.clinical_access.insert_one({'id': uid(), 'company_id': user['company_id'], 'contact_id': contact_id, 'user_id': user['id'],
                                         'user': user.get('impersonated_by') or user['name'], 'what': what, 'ip': client_ip(request) if request else None, 'at': now()})


def fill(text, paciente, clinica, contato):
    return (text or '').replace('{paciente}', paciente or '[nome da paciente]').replace('{clinica}', clinica or 'a clínica').replace('{contato}', contato or 'WhatsApp da clínica')


# ---------- configurar ----------
class QIn(BaseModel):
    id: Optional[str] = Field(None, max_length=24)
    text: str = Field(min_length=3, max_length=300)
    kind: Literal['yn', 'text'] = 'yn'
    detail: str = Field('', max_length=60)
    alert: bool = False
    label: str = Field('', max_length=40)


class SetIn(BaseModel):
    questions: List[QIn] = Field(min_length=1, max_length=30)
    term_ficha: str = Field(min_length=40, max_length=8000)
    term_img: str = Field(min_length=40, max_length=8000)
    reviewed: bool = False
    contact: str = Field('', max_length=120)


@router.get('/clinical/settings')
async def get_settings(user=Depends(pro_user)):
    s = await settings(user['company_id'])
    s.pop('tpl_id', None)
    return {**s, 'defaults': {'questions': QUESTIONS, 'term_ficha': TERM_FICHA, 'term_img': TERM_IMG},
            'pending': placeholders(s['term_ficha'], s['term_img']), 'company': user['company'].get('name') or ''}


@router.put('/clinical/settings')
async def put_settings(body: SetIn, request: Request, user=Depends(mgr_user)):
    cid = user['company_id']; old = await settings(cid)
    qs, seen = [], set()
    for q in body.questions:
        d = q.model_dump()
        d['id'] = re.sub(r'[^a-z0-9_]', '', (d['id'] or '').lower())[:24] or uid()[:8]
        if d['id'] in seen: d['id'] = uid()[:8]
        seen.add(d['id']); d['text'] = d['text'].strip(); d['label'] = (d['label'] or '').strip() or d['text'][:40]
        if d['kind'] == 'text': d['alert'] = False
        qs.append(d)
    changed = (body.term_ficha.strip() != old['term_ficha'].strip() or body.term_img.strip() != old['term_img'].strip()
               or [(q['id'], q['text'], q['kind']) for q in qs] != [(q['id'], q['text'], q['kind']) for q in old['questions']])
    pend = placeholders(body.term_ficha, body.term_img)
    rev = bool(body.reviewed) and not pend
    d = {'company_id': cid, 'questions': qs, 'term_ficha': body.term_ficha.strip(), 'term_img': body.term_img.strip(), 'contact': body.contact.strip(),
         'version': old['version'] + (1 if changed and old.get('reviewed') else 0), 'reviewed': rev, 'updated_at': now()}
    if rev and not old['reviewed'] or rev and changed: d.update(reviewed_by=user.get('impersonated_by') or user['name'], reviewed_at=now())
    await db.clinical_settings.update_one({'company_id': cid}, {'$set': d}, upsert=True)
    await audit(request, user, 'Mudou a ficha clínica e os termos', f'versão {d["version"]}' + (' · revisados' if rev else ''))
    return await get_settings(user)


# ---------- ficha da paciente ----------
def link(kind, token):
    from whatsapp import PUBLIC_URL
    return f'{PUBLIC_URL}/{kind}/{token}'


def alerts_of(rec):
    return [{'label': a.get('label') or a['text'][:40], 'detail': a.get('detail') or ''} for a in rec.get('answers') or [] if a.get('alert') and a.get('value') == 'sim']


def rec_out(r, full=False):
    d = {'id': r['id'], 'status': r['status'], 'sent_at': r.get('sent_at'), 'viewed_at': r.get('viewed_at'), 'signed_at': r.get('signed_at'),
         'expires_at': r.get('expires_at'), 'version': r.get('version'), 'sent_by': r.get('sent_by'), 'how': r.get('how'),
         'img': r.get('img') or {}, 'alerts': alerts_of(r), 'link': link('f', r['token']) if r['status'] in ('sent', 'viewed') else None}
    if full:
        d.update(answers=r.get('answers') or [], full_name=r.get('full_name'), term_ficha=r.get('term_ficha'), term_img=r.get('term_img'),
                 ip=r.get('ip'), ua=r.get('ua'), hash=r.get('hash'), events=r.get('events') or [], has_sign=bool(r.get('sign_path')))
    return d


async def active(cid, contact_id):
    return await db.clinical_records.find_one({'company_id': cid, 'contact_id': contact_id, 'status': 'signed'}, {'_id': 0}, sort=[('signed_at', -1)])


def photo_out(p):
    return {'id': p['id'], 'procedure': p['procedure'], 'region': p.get('region') or '', 'day': p['day'], 'by': p.get('by'), 'w': p.get('w'), 'h': p.get('h')}


@router.get('/clinical/c/{contact_id}')
async def get_clinical(contact_id: str, request: Request, user=Depends(pro_user)):
    c = await get_contact(user, contact_id); cid = user['company_id']
    s = await settings(cid)
    recs = await db.clinical_records.find({'company_id': cid, 'contact_id': c['id'], 'status': {'$ne': 'cancelled'}}, {'_id': 0}).sort('created_at', -1).to_list(30)
    act = next((r for r in recs if r['status'] == 'signed'), None)
    pend = next((r for r in recs if r['status'] in ('sent', 'viewed') and aware(r['expires_at']) > now()), None)
    photos = await db.clinical_photos.find({'company_id': cid, 'contact_id': c['id'], 'deleted_at': None}, {'_id': 0}).sort([('day', 1), ('created_at', 1)]).to_list(600)
    procs = {}
    for p in photos: procs.setdefault(p['procedure'], []).append(photo_out(p))
    gal = await db.clinical_gallery.find({'company_id': cid, 'contact_id': c['id']}, {'_id': 0, 'token': 0}).sort('created_at', -1).to_list(10)
    await log_access(request, user, c['id'], 'abriu a ficha clínica')
    acc = []
    if user['role'] in ('owner', 'manager'):
        acc = await db.clinical_access.find({'company_id': cid, 'contact_id': c['id']}, {'_id': 0, 'user': 1, 'what': 1, 'at': 1}).sort('at', -1).to_list(40)
    import wachoice, agenda
    tz = agenda.tz_of(user['company']); d0 = now().astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    ap = await db.appointments.find_one({'company_id': cid, 'contact_id': c['id'], 'start': {'$gte': d0, '$lt': d0 + timedelta(days=1)}, 'status': {'$nin': ['canceled']}},
                                        {'_id': 0, 'service_name': 1}, sort=[('start', 1)])
    return {'contact': {'id': c['id'], 'name': c.get('name') or '', 'window': wachoice.in_window(c)}, 'today_service': (ap or {}).get('service_name'), 'ready': s['reviewed'], 'version': s['version'],
            'active': rec_out(act, True) if act else None, 'pending': rec_out(pend) if pend else None,
            'history': [rec_out(r) for r in recs if r['status'] == 'signed'][1:],
            'procedures': [{'name': k, 'photos': v} for k, v in sorted(procs.items(), key=lambda kv: kv[1][-1]['day'], reverse=True)],
            'galleries': [{'procedure': g.get('procedure'), 'created_at': g['created_at'], 'expires_at': g['expires_at'], 'views': g.get('views', 0), 'by': g.get('by')} for g in gal],
            'access': acc, 'can_edit': user['role'] in ('owner', 'manager'), 'procedure_names': await _proc_names(cid)}


async def _proc_names(cid):
    names = await db.products.find({'company_id': cid, 'active': {'$ne': False}, 'kind': {'$ne': 'produto'}}, {'_id': 0, 'name': 1}).sort('name', 1).to_list(300)
    used = await db.clinical_photos.distinct('procedure', {'company_id': cid})
    out, seen = [], set()
    for n in list(used) + [x['name'] for x in names]:
        if n and n.lower() not in seen: seen.add(n.lower()); out.append(n)
    return out[:300]


@router.get('/clinical/alerts')
async def alerts(contact_id: str, user=Depends(current_user)):
    """Os pontos de atenção da ficha, para aparecer na agenda e na conversa (só para quem pode ver a ficha)."""
    if (user['company'].get('segment') or '') not in SEGS: return {'alerts': [], 'signed': False}
    try: await can_see(user)
    except HTTPException: return {'alerts': [], 'signed': False, 'hidden': True}
    r = await active(user['company_id'], contact_id)
    return {'alerts': alerts_of(r) if r else [], 'signed': bool(r), 'signed_at': (r or {}).get('signed_at')}


def _ev(what, by=None):
    return {'at': now(), 'what': what, 'by': by}


TPL_BODY = 'Oi, {primeiro_nome}! Antes do seu atendimento, preencha a sua ficha por este link, leva uns 3 minutos: {link} Qualquer dúvida, é só responder aqui.'


async def ensure_template(company):
    cid = company['id']; s = await settings(cid)
    if s.get('tpl_id') and await db.templates.find_one({'id': s['tpl_id'], 'company_id': cid, 'status': {'$ne': 'REJECTED'}}, {'_id': 1}): return
    if not await db.wa_numbers.find_one({'company_id': cid}, {'_id': 1}): return
    import automations
    try:
        t = await automations.create_template(cid, 'Ficha antes do atendimento', TPL_BODY, 'UTILITY')
        await db.clinical_settings.update_one({'company_id': cid}, {'$set': {'company_id': cid, 'tpl_id': t['id']}}, upsert=True)
    except HTTPException as e:
        log.warning('modelo da ficha: %s', e.detail)


async def deliver(company, c, text, url, button):
    """Dentro das 24 h: mensagem com botão. Fora: o modelo aprovado pela Meta (só para a ficha)."""
    import wachoice, automations, whatsapp
    cid = company['id']; who = await wachoice.nanda_name(cid)
    if wachoice.in_window(c):
        n = await db.wa_numbers.find_one({'company_id': cid}, {'_id': 0})
        try:
            inter = {'type': 'cta_url', 'body': {'text': text[:1024]}, 'action': {'name': 'cta_url', 'parameters': {'display_text': button[:20], 'url': url}}}
            res = await whatsapp.graph('POST', f'/{n["phone_number_id"]}/messages', whatsapp.decrypt(n['token_enc']),
                                       {'messaging_product': 'whatsapp', **whatsapp.wa_to(c), 'type': 'interactive', 'interactive': inter})
            msg = {'id': uid(), 'company_id': cid, 'contact_id': c['id'], 'dir': 'out', 'type': 'interactive', 'text': text + '\n' + url,
                   'wa_msg_id': ((res.get('messages') or [{}])[0]).get('id'), 'status': 'sent', 'by_id': None, 'by': who, 'at': now()}
            await db.messages.insert_one(msg.copy())
            await db.contacts.update_one({'id': c['id']}, {'$set': {'last_at': msg['at'], 'last_text': text[:200], 'last_dir': 'out', 'last_by': who}})
        except (HTTPException, TypeError, KeyError):
            await whatsapp.deliver(cid, c, text + '\n' + url, None, who)
        return 'na conversa'
    if button != 'Preencher ficha':
        raise HTTPException(400, f'{(c.get("name") or "A paciente").split(" ")[0]} não fala com você há mais de 24 horas. Copie o link e mande quando ela chamar.')
    await ensure_template(company)
    s = await settings(cid)
    tpl = await db.templates.find_one({'id': s.get('tpl_id'), 'company_id': cid}, {'_id': 0}) if s.get('tpl_id') else None
    if not tpl or tpl.get('status') != 'APPROVED':
        raise HTTPException(400, f'{(c.get("name") or "A paciente").split(" ")[0]} não fala com você há mais de 24 horas e a mensagem da ficha ainda não foi aprovada pela Meta. '
                                 'Copie o link e mande de outro jeito, ou espere ela chamar.')
    first = ((c.get('name') or '').split(' ') or [''])[0] or 'tudo bem'
    await automations.send_template(cid, c, tpl, {'primeiro_nome': first, 'link': url}, who)
    return 'pelo modelo aprovado'


class SendIn(BaseModel):
    how: Literal['wa', 'link'] = 'wa'


@router.post('/clinical/c/{contact_id}/send')
async def send_ficha(contact_id: str, body: SendIn, request: Request, user=Depends(pro_user)):
    company = user['company']; cid = company['id']
    c = await get_contact(user, contact_id)
    s = await settings(cid)
    if not s['reviewed']:
        raise HTTPException(400, 'Antes do primeiro envio, revise a ficha e os termos com o seu jurídico e confirme a revisão.')
    who = user.get('impersonated_by') or user['name']
    r = await db.clinical_records.find_one({'company_id': cid, 'contact_id': c['id'], 'status': {'$in': ['sent', 'viewed']}, 'version': s['version']}, {'_id': 0})
    if r and aware(r['expires_at']) <= now(): r = None
    if not r:
        r = {'id': uid(), 'company_id': cid, 'contact_id': c['id'], 'contact_name': c.get('name') or '', 'token': secrets.token_urlsafe(12), 'status': 'sent',
             'version': s['version'], 'created_at': now(), 'created_by': user['id'], 'events': []}
        await db.clinical_records.update_many({'company_id': cid, 'contact_id': c['id'], 'status': {'$in': ['sent', 'viewed']}}, {'$set': {'status': 'cancelled'}})
    how = 'link copiado'
    url = link('f', r['token'])
    if body.how == 'wa':
        if c.get('opt_out'): raise HTTPException(400, 'Esta paciente pediu para não receber mensagens automáticas. Copie o link.')
        first = ((c.get('name') or '').split(' ') or [''])[0]
        how = await deliver(company, c, f'Oi, {first}! Antes do seu atendimento, preencha a sua ficha por aqui. Leva uns 3 minutos e fica guardada com segurança.', url, 'Preencher ficha')
    r.update(sent_at=now(), expires_at=now() + timedelta(days=LINK_DAYS), sent_by=who, how=how)
    ev = _ev('ficha enviada ' + how, who)
    await db.clinical_records.update_one({'id': r['id']}, {'$set': {k: v for k, v in r.items() if k != 'events'}, '$push': {'events': ev}}, upsert=True)
    if body.how == 'wa': await note(cid, c['id'], f'{who} enviou a ficha clínica para preencher {how}.')
    await audit(request, user, 'Enviou a ficha clínica', c.get('name'))
    return rec_out(r)


class RevokeIn(BaseModel):
    what: Literal['prontuario', 'paciente', 'divulgacao']


@router.post('/clinical/c/{contact_id}/revoke')
async def revoke(contact_id: str, body: RevokeIn, request: Request, user=Depends(pro_user)):
    """A paciente pediu, pessoalmente ou por mensagem, para cancelar uma autorização de imagem."""
    c = await get_contact(user, contact_id); r = await active(user['company_id'], c['id'])
    if not r or not (r.get('img') or {}).get(body.what): raise HTTPException(400, 'Essa autorização já não está valendo.')
    who = user.get('impersonated_by') or user['name']
    await _revoke(r, body.what, f'registrado por {who}')
    await audit(request, user, 'Registrou que a paciente cancelou uma autorização', f'{c.get("name")} · {IMG_LABEL[body.what]}')
    return {'ok': True}


async def _revoke(r, what, by):
    img = dict(r.get('img') or {}); img[what] = False
    if what == 'prontuario': img['divulgacao'] = False
    await db.clinical_records.update_one({'id': r['id']}, {'$set': {'img': img, f'revoked.{what}': now()}, '$push': {'events': _ev(f'cancelou: {IMG_LABEL[what].lower()}', by)}})
    if what == 'paciente' or what == 'prontuario':
        await db.clinical_gallery.update_many({'company_id': r['company_id'], 'contact_id': r['contact_id'], 'expires_at': {'$gt': now()}}, {'$set': {'expires_at': now()}})
    await note(r['company_id'], r['contact_id'], f'A paciente cancelou a autorização: {IMG_LABEL[what].lower()}. Confira na ficha clínica.')


@router.get('/clinical/r/{rid}/sign')
async def sign_img(rid: str, request: Request, user=Depends(pro_user)):
    r = await db.clinical_records.find_one({'id': rid, 'company_id': user['company_id']}, {'_id': 0, 'sign_path': 1, 'contact_id': 1})
    if not r or not r.get('sign_path'): raise HTTPException(404, 'Assinatura não encontrada.')
    await log_access(request, user, r['contact_id'], 'viu a assinatura')
    from pathlib import Path
    return Response(Path(r['sign_path']).read_bytes(), media_type='image/png', headers={'Cache-Control': 'private, no-store'})


# ---------- fotos ----------
def _clean_image(data):
    """Abre, gira conforme o celular, tira os dados escondidos (local, aparelho) e reduz para no máximo 2000 px."""
    from PIL import Image, ImageOps
    try:
        try:
            import pillow_heif; pillow_heif.register_heif_opener()
        except Exception: pass
        im = Image.open(io.BytesIO(data)); im = ImageOps.exif_transpose(im)
    except Exception:
        raise HTTPException(400, 'Não consegui abrir essa foto. Mande em JPG ou PNG.')
    im = im.convert('RGB'); im.thumbnail((2000, 2000))
    out = io.BytesIO(); im.save(out, 'JPEG', quality=86, optimize=True)
    return out.getvalue(), im.size


def _dir():
    import media
    d = media.media_dir() / 'clinical'; d.mkdir(parents=True, exist_ok=True)
    return d


@router.post('/clinical/c/{contact_id}/photos')
async def add_photos(contact_id: str, request: Request, procedure: str = Form(..., min_length=2, max_length=80), region: str = Form('', max_length=40),
                     day: str = Form(''), files: List[UploadFile] = File(...), user=Depends(pro_user)):
    c = await get_contact(user, contact_id); cid = user['company_id']
    r = await active(cid, c['id'])
    if not r or not (r.get('img') or {}).get('prontuario'):
        raise HTTPException(400, 'A paciente ainda não autorizou fotos no prontuário. Mande a ficha para ela assinar antes.')
    if len(files) > 12: raise HTTPException(400, 'Mande até 12 fotos de cada vez.')
    try: d = date.fromisoformat(day) if day else None
    except ValueError: d = None
    import agenda
    today = now().astimezone(agenda.tz_of(user['company'])).date()
    d = d if d and d <= today else today
    who = user.get('impersonated_by') or user['name']; out = []
    for f in files:
        data = await f.read(MAX_PHOTO + 1)
        if len(data) > MAX_PHOTO: raise HTTPException(400, 'Foto grande demais (máximo 15 MB).')
        jpg, (w, h) = _clean_image(data)
        pid = uid(); path = _dir() / f'{pid}.jpg'; path.write_bytes(jpg)
        p = {'id': pid, 'company_id': cid, 'contact_id': c['id'], 'record_id': r['id'], 'procedure': procedure.strip(), 'region': region.strip(),
             'day': d.isoformat(), 'path': str(path), 'w': w, 'h': h, 'by': who, 'by_id': user['id'], 'created_at': now(), 'deleted_at': None}
        await db.clinical_photos.insert_one(p.copy()); out.append(photo_out(p))
    await log_access(request, user, c['id'], f'adicionou {len(out)} foto{"s" if len(out) > 1 else ""} ({procedure.strip()})')
    return {'photos': out}


@router.get('/clinical/photo/{pid}')
async def get_photo(pid: str, request: Request, user=Depends(pro_user)):
    p = await db.clinical_photos.find_one({'id': pid, 'company_id': user['company_id'], 'deleted_at': None}, {'_id': 0})
    if not p: raise HTTPException(404, 'Foto não encontrada.')
    key = f'ph:{user["id"]}:{p["contact_id"]}'
    if not await db.clinical_access.find_one({'key': key, 'at': {'$gt': now() - timedelta(minutes=30)}}, {'_id': 1}):
        await db.clinical_access.insert_one({'id': uid(), 'key': key, 'company_id': user['company_id'], 'contact_id': p['contact_id'], 'user_id': user['id'],
                                             'user': user.get('impersonated_by') or user['name'], 'what': 'viu as fotos', 'ip': client_ip(request), 'at': now()})
    from pathlib import Path
    return Response(Path(p['path']).read_bytes(), media_type='image/jpeg', headers={'Cache-Control': 'private, max-age=600'})


@router.delete('/clinical/photo/{pid}')
async def del_photo(pid: str, request: Request, user=Depends(pro_user)):
    p = await db.clinical_photos.find_one({'id': pid, 'company_id': user['company_id'], 'deleted_at': None}, {'_id': 0})
    if not p: raise HTTPException(404, 'Foto não encontrada.')
    if user['role'] not in ('owner', 'manager') and p.get('by_id') != user['id']: raise HTTPException(403, 'Só quem tirou a foto ou um gestor apaga.')
    await db.clinical_photos.update_one({'id': pid}, {'$set': {'deleted_at': now(), 'deleted_by': user['name']}})
    try:
        from pathlib import Path
        Path(p['path']).unlink(missing_ok=True)
    except OSError: pass
    await log_access(request, user, p['contact_id'], f'apagou uma foto ({p["procedure"]})')
    return {'ok': True}


class GalIn(BaseModel):
    procedure: str = Field(min_length=2, max_length=80)
    photo_ids: List[str] = Field(min_length=1, max_length=12)
    how: Literal['wa', 'link'] = 'wa'


@router.post('/clinical/c/{contact_id}/gallery')
async def send_gallery(contact_id: str, body: GalIn, request: Request, user=Depends(pro_user)):
    company = user['company']; cid = company['id']
    c = await get_contact(user, contact_id); r = await active(cid, c['id'])
    if not r or not (r.get('img') or {}).get('paciente'): raise HTTPException(400, 'A paciente não autorizou receber as fotos.')
    ph = await db.clinical_photos.find({'company_id': cid, 'contact_id': c['id'], 'id': {'$in': body.photo_ids}, 'deleted_at': None}, {'_id': 0, 'id': 1}).to_list(12)
    if not ph: raise HTTPException(400, 'Escolha as fotos.')
    who = user.get('impersonated_by') or user['name']
    g = {'id': uid(), 'company_id': cid, 'contact_id': c['id'], 'token': secrets.token_urlsafe(12), 'procedure': body.procedure, 'photo_ids': [x['id'] for x in ph],
         'created_at': now(), 'expires_at': now() + timedelta(days=LINK_DAYS), 'by': who, 'views': 0}
    await db.clinical_gallery.insert_one(g.copy())
    url = link('g', g['token']); how = 'link copiado'
    if body.how == 'wa':
        first = ((c.get('name') or '').split(' ') or [''])[0]
        how = await deliver(company, c, f'Oi, {first}! Separei as suas fotos de {body.procedure} para você acompanhar a evolução. O link é só seu e vale por {LINK_DAYS} dias.', url, 'Ver minhas fotos')
        await note(cid, c['id'], f'{who} enviou as fotos de {body.procedure} para a paciente {how}.')
    await log_access(request, user, c['id'], f'enviou as fotos de {body.procedure} para a paciente ({how})')
    return {'link': url, 'how': how, 'expires_at': g['expires_at']}


# ---------- páginas da paciente ----------
async def _rec_by_token(token):
    if not re.fullmatch(r'[A-Za-z0-9_-]{12,24}', token or ''): raise HTTPException(404, 'Link inválido.')
    r = await db.clinical_records.find_one({'token': token}, {'_id': 0})
    if not r or r['status'] == 'cancelled': raise HTTPException(404, 'Este link não está mais disponível. Peça um novo para a clínica.')
    if r['status'] != 'signed' and aware(r['expires_at']) <= now(): raise HTTPException(404, 'Este link venceu. Peça um novo para a clínica.')
    return r


async def _company(cid):
    co = await db.companies.find_one({'id': cid}, {'_id': 0, 'name': 1, 'legal_name': 1}) or {}
    n = await db.wa_numbers.find_one({'company_id': cid}, {'_id': 0, 'display_phone': 1})
    return co, re.sub(r'\D', '', (n or {}).get('display_phone') or '')


async def ficha_public(r):
    co, wa = await _company(r['company_id']); s = await settings(r['company_id'])
    name = r.get('full_name') or r.get('contact_name') or ''
    contato = s.get('contact') or (f'WhatsApp {wa}' if wa else 'WhatsApp da clínica')
    terms = r if r['status'] == 'signed' else {'term_ficha': fill(s['term_ficha'], name, co.get('name'), contato), 'term_img': fill(s['term_img'], name, co.get('name'), contato)}
    return {'company': co.get('name') or '', 'color': s['color'], 'first': (name.split(' ') or [''])[0], 'name': r.get('contact_name') or '',
            'questions': [{k: q.get(k) for k in ('id', 'text', 'kind', 'detail')} for q in s['questions']], 'status': r['status'],
            'term_ficha': terms['term_ficha'], 'term_img': terms['term_img'], 'img': r.get('img'), 'signed_at': r.get('signed_at'), 'wa': wa}


@router.get('/pub/f/{token}/data')
async def pub_ficha_data(token: str):
    return await ficha_public(await _rec_by_token(token))


@router.post('/pub/f/{token}/view')
async def pub_ficha_view(token: str):
    r = await _rec_by_token(token)
    if r['status'] == 'sent':
        await db.clinical_records.update_one({'id': r['id']}, {'$set': {'status': 'viewed', 'viewed_at': now()}, '$push': {'events': _ev('a paciente abriu')}})
    return {'ok': True}


class AnsIn(BaseModel):
    id: str = Field(max_length=24)
    value: str = Field('', max_length=1000)
    detail: str = Field('', max_length=300)


class SignIn(BaseModel):
    answers: List[AnsIn] = Field(max_length=30)
    img: dict = {}
    full_name: str = Field(min_length=5, max_length=100)
    agree: bool
    signature: str = Field(min_length=100, max_length=600_000)


@router.post('/pub/f/{token}/sign')
async def pub_sign(token: str, body: SignIn, request: Request):
    r = await _rec_by_token(token)
    if r['status'] == 'signed': raise HTTPException(400, 'Esta ficha já foi assinada.')
    if not body.agree: raise HTTPException(400, 'Para enviar, marque que leu e concorda com o termo.')
    if len(body.full_name.split()) < 2: raise HTTPException(400, 'Escreva o seu nome completo.')
    s = await settings(r['company_id'])
    if s['version'] != r['version']: raise HTTPException(400, 'A clínica atualizou a ficha. Peça um novo link.')
    got = {a.id: a for a in body.answers}; answers = []
    for q in s['questions']:
        a = got.get(q['id'])
        v = (a.value if a else '').strip()
        if q['kind'] == 'yn':
            if v not in ('sim', 'nao'): raise HTTPException(400, f'Responda: {q["text"]}')
        answers.append({'id': q['id'], 'text': q['text'], 'label': q.get('label') or q['text'][:40], 'kind': q['kind'], 'alert': q.get('alert'),
                        'value': v, 'detail': (a.detail.strip() if a and v == 'sim' else '')})
    img = {k: bool(body.img.get(k)) for k in IMG_KEYS}
    if not img['prontuario']: img['divulgacao'] = False
    m = re.fullmatch(r'data:image/png;base64,([A-Za-z0-9+/=]+)', body.signature)
    if not m: raise HTTPException(400, 'Assine no quadro antes de enviar.')
    png = base64.b64decode(m.group(1))
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(png)); im.verify()
    except Exception:
        raise HTTPException(400, 'Não consegui ler a assinatura. Tente de novo.')
    co, wa = await _company(r['company_id'])
    contato = s.get('contact') or (f'WhatsApp {wa}' if wa else 'WhatsApp da clínica')
    tf = fill(s['term_ficha'], body.full_name.strip(), co.get('name'), contato); ti = fill(s['term_img'], body.full_name.strip(), co.get('name'), contato)
    path = _dir() / f'sign-{r["id"]}.png'; path.write_bytes(png)
    ua = (request.headers.get('user-agent') or '')[:300]; ip = client_ip(request)
    t = now()
    hsh = hashlib.sha256(json.dumps({'answers': answers, 'img': img, 'name': body.full_name.strip(), 'tf': tf, 'ti': ti, 'at': t.isoformat(), 'sign': hashlib.sha256(png).hexdigest()},
                                    ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    st = {'status': 'signed', 'signed_at': t, 'answers': answers, 'img': img, 'full_name': body.full_name.strip(), 'term_ficha': tf, 'term_img': ti,
          'sign_path': str(path), 'ip': ip, 'ua': ua, 'hash': hsh}
    await db.clinical_records.update_one({'id': r['id']}, {'$set': st, '$push': {'events': _ev('a paciente assinou')}})
    n_al = len([a for a in answers if a.get('alert') and a['value'] == 'sim'])
    await note(r['company_id'], r['contact_id'], 'A paciente assinou a ficha clínica' + (f' ({n_al} ponto{"s" if n_al > 1 else ""} de atenção).' if n_al else '.') + ' Veja na ficha dela.')
    return await ficha_public({**r, **st})


async def _gal_by_token(token):
    if not re.fullmatch(r'[A-Za-z0-9_-]{12,24}', token or ''): raise HTTPException(404, 'Link inválido.')
    g = await db.clinical_gallery.find_one({'token': token}, {'_id': 0})
    if not g or aware(g['expires_at']) <= now(): raise HTTPException(404, 'Este link venceu. Peça um novo para a clínica.')
    return g


@router.get('/pub/g/{token}/data')
async def pub_gal_data(token: str):
    g = await _gal_by_token(token)
    co, wa = await _company(g['company_id']); s = await settings(g['company_id'])
    ph = await db.clinical_photos.find({'company_id': g['company_id'], 'id': {'$in': g['photo_ids']}, 'deleted_at': None}, {'_id': 0}).sort([('day', 1), ('created_at', 1)]).to_list(12)
    c = await db.contacts.find_one({'id': g['contact_id']}, {'_id': 0, 'name': 1}) or {}
    r = await active(g['company_id'], g['contact_id'])
    await db.clinical_gallery.update_one({'id': g['id']}, {'$inc': {'views': 1}})
    return {'company': co.get('name') or '', 'color': s['color'], 'first': ((c.get('name') or '').split(' ') or [''])[0], 'procedure': g['procedure'],
            'photos': [{'id': p['id'], 'day': p['day'], 'region': p.get('region') or ''} for p in ph], 'expires_at': g['expires_at'], 'wa': wa,
            'img': (r or {}).get('img') or {}}


@router.get('/pub/g/{token}/photo/{pid}')
async def pub_gal_photo(token: str, pid: str):
    g = await _gal_by_token(token)
    if pid not in g['photo_ids']: raise HTTPException(404, 'Foto não encontrada.')
    p = await db.clinical_photos.find_one({'id': pid, 'company_id': g['company_id'], 'deleted_at': None}, {'_id': 0, 'path': 1})
    if not p: raise HTTPException(404, 'Foto não encontrada.')
    from pathlib import Path
    return Response(Path(p['path']).read_bytes(), media_type='image/jpeg', headers={'Cache-Control': 'private, no-store', 'X-Robots-Tag': 'noindex'})


@router.post('/pub/g/{token}/revoke')
async def pub_gal_revoke(token: str, body: RevokeIn):
    g = await _gal_by_token(token)
    r = await active(g['company_id'], g['contact_id'])
    if not r or not (r.get('img') or {}).get(body.what): raise HTTPException(400, 'Essa autorização já não está valendo.')
    await _revoke(r, body.what, 'pela paciente, no link das fotos')
    return {'ok': True, 'img': {**r['img'], body.what: False, **({'divulgacao': False} if body.what == 'prontuario' else {})}}


FICHA_PAGE = open(__file__.replace('clinical.py', 'ficha_page.html'), encoding='utf-8').read()
GAL_PAGE = open(__file__.replace('clinical.py', 'galeria_page.html'), encoding='utf-8').read()


def _err(e):
    return HTMLResponse(f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Link indisponível</title>'
                        f'<body style="font-family:system-ui;padding:40px 20px;color:#17212B;background:#F6F8F7"><h2>{H.escape(e.detail)}</h2></body>', status_code=e.status_code)


def _page(tpl, title, color, data, token):
    return HTMLResponse(tpl.replace('__TITLE__', H.escape(title)).replace('__COLOR__', color).replace('__DATA__', json.dumps(data, default=str).replace('</', '<\\/')).replace('__TOKEN__', token),
                        headers={'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex', 'Referrer-Policy': 'no-referrer'})


@router.get('/pub/f/{token}', response_class=HTMLResponse)
async def pub_ficha_page(token: str):
    try: d = await ficha_public(await _rec_by_token(token))
    except HTTPException as e: return _err(e)
    return _page(FICHA_PAGE, f'Ficha · {d["company"]}', d['color'], d, token)


@router.get('/pub/g/{token}', response_class=HTMLResponse)
async def pub_gal_page(token: str):
    try: d = await pub_gal_data(token)
    except HTTPException as e: return _err(e)
    return _page(GAL_PAGE, f'Suas fotos · {d["company"]}', d['color'], d, token)
