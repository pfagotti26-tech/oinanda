"""Temperatura do cliente: Quente, Morno ou Frio, sempre com o motivo.
Regras dão a base (o que o cliente escreveu, horário marcado, compra), a Nanda ajusta lendo a conversa,
e o tempo esfria quem parou de responder. Pensado para pequeno negócio: interesse em comprar ou marcar, não 'perfil de empresa'."""
import re
from datetime import timedelta
from core import db, now
from whatsapp import aware

LEVELS = ('quente', 'morno', 'frio')
LABEL = {'quente': 'Quente', 'morno': 'Morno', 'frio': 'Frio'}
HOT = [(re.compile(r'\b(pix|cart[aã]o|parcel\w*|boleto|link (de|pra|para) pagar|como (eu )?pago|forma(s)? de pagamento)\b', re.I), 'perguntou como pagar'),
       (re.compile(r'\b(quero|vou|pode|posso|gostaria de|queria) (marcar|agendar|reservar|fechar|comprar|levar|pedir)\b|\bpode ser\b.*\b(\d{1,2}h|\d{1,2}:\d{2}|segunda|ter[cç]a|quarta|quinta|sexta|s[aá]bado|domingo)', re.I), 'quer marcar ou fechar'),
       (re.compile(r'\b(tem|teria|qual|quais|que) (hor[aá]rio|vaga|data|dia)\b|\bque horas\b|\bhor[aá]rio (livre|dispon[ií]vel)\b', re.I), 'pediu horário')]
URGENT = re.compile(r'\b(hoje|amanh[aã]|ess?a semana|esta semana|agora|urgente|o quanto antes|o mais r[aá]pido)\b', re.I)
PRICE = re.compile(r'\b(quanto (custa|[eé]|fica|sai|t[aá])|qual (o )?(valor|pre[cç]o)|pre[cç]o|valores)\b', re.I)
COLD = [(re.compile(r'\b(n[aã]o tenho interesse|n[aã]o quero mais|deixa pra l[aá]|n[aã]o precisa|j[aá] (fechei|resolvi|marquei) (com|em) outr)', re.I), 'frio', 'disse que não quer'),
        (re.compile(r'\b(vou pensar|vou ver|depois (eu )?(vejo|falo|te falo)|s[oó] pesquisando|s[oó] queria saber)\b', re.I), 'morno', 'disse que vai pensar'),
        (re.compile(r'\b(t[aá]|achei|muito|bem) caro\b|\bfora do (meu )?or[cç]amento\b', re.I), 'morno', 'achou caro')]
STALE = timedelta(hours=48)

def from_texts(texts, booked=False, bought=False):
    """Base pelas regras. texts: mensagens do cliente, da mais antiga para a mais nova."""
    if booked: return 'quente', 'tem horário marcado'
    recent = texts[-3:]
    for rx, lvl, why in COLD:
        if any(rx.search(t or '') for t in recent[-2:]): return lvl, why
    why = next((w for rx, w in HOT if any(rx.search(t or '') for t in texts[-5:])), None)
    urg = any(URGENT.search(t or '') for t in texts[-5:])
    if why: return 'quente', why + (' e tem pressa' if urg else '')
    if bought: return None, ''  # cliente: só ganha etiqueta quando quer comprar de novo (quente)
    if any(PRICE.search(t or '') for t in texts[-5:]): return 'morno', 'perguntou o preço'
    if len(texts) >= 3: return 'morno', 'conversando'
    return None, ''

def effective(c):
    """Como mostrar agora: quem parou de responder esfria um nível (some a etiqueta se já era frio)."""
    t = c.get('temp')
    if t not in LEVELS: return None, ''
    if c.get('sales_count') and t != 'quente': return None, ''  # já é cliente: morno e frio não ajudam, só a vontade de comprar de novo
    li, lo = aware(c.get('last_in_at')), aware(c.get('last_out_at'))
    if c.get('last_dir') == 'out' and li and now() - li > STALE and t != 'frio' and c.get('temp_why') != 'tem horário marcado':
        d = (now() - li).days
        return ('morno' if t == 'quente' else 'frio'), f'sem responder há {d} dias'
    return t, c.get('temp_why') or ''

async def on_inbound(company_id, contact):
    """Toda mensagem nova do cliente: recalcula pelas regras (barato, sem IA). Vale em qualquer modo da Nanda."""
    cid = contact['id']
    rows = await db.messages.find({'contact_id': cid, 'dir': 'in'}, {'_id': 0, 'text': 1, 'transcript': 1, 'caption': 1}).sort('at', -1).to_list(10)
    texts = [r.get('text') or r.get('transcript') or r.get('caption') or '' for r in reversed(rows)]
    booked = bool(await db.appointments.find_one({'company_id': company_id, 'contact_id': cid, 'status': {'$in': ['scheduled', 'confirmed']}, 'start': {'$gte': now()}}, {'_id': 1}))
    lvl, why = from_texts(texts, booked, bool(contact.get('sales_count')))
    await save(cid, lvl, why, 'regras', contact)

async def from_ai(contact, lvl, why):
    """A Nanda leu a conversa: vale a leitura dela, menos contra um fato (horário marcado)."""
    if lvl not in LEVELS: return
    fresh = await db.contacts.find_one({'id': contact['id']}, {'_id': 0, 'temp': 1, 'temp_why': 1, 'sales_count': 1}) or {}
    if fresh.get('sales_count') and lvl != 'quente': return
    if fresh.get('temp_why') == 'tem horário marcado' and lvl != 'quente': return
    await save(contact['id'], lvl, (why or '').strip()[:80] or fresh.get('temp_why') or '', 'nanda', fresh)

async def save(cid, lvl, why, by, cur):
    if not lvl:
        if cur.get('temp') and by == 'regras' and cur.get('sales_count'): await db.contacts.update_one({'id': cid}, {'$unset': {'temp': 1, 'temp_why': 1}})
        return
    if cur.get('temp') == lvl and cur.get('temp_why') == why: return
    upd = {'temp': lvl, 'temp_why': why, 'temp_by': by, 'temp_at': now()}
    if lvl == 'quente' and cur.get('temp') != 'quente': upd['temp_hot_at'] = now()
    await db.contacts.update_one({'id': cid}, {'$set': upd})
