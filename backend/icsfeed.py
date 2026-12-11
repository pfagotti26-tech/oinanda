"""Agenda por link (Outlook, iPhone, qualquer agenda), sem login na Microsoft ou na Apple.
Entrada: o dono cola o link publicado da agenda dele (.ics); os compromissos de lá bloqueiam horários aqui (atualiza a cada 5 min).
Saída: um link secreto com os horários marcados no Oi Nanda, para ele assinar no Outlook ou no iPhone. Trocar o link desliga o antigo."""
import logging, re, secrets, time
from datetime import datetime, date, timedelta, timezone
from urllib.parse import urljoin, urlparse
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from core import db, now, current_user, owners, audit
from whatsapp import encrypt, decrypt, PUBLIC_URL

log = logging.getLogger('icsfeed')
router = APIRouter()
_cache = {}  # company_id -> (intervalos, expira)
MAX = 3_000_000

def _norm(url):
    url = (url or '').strip()
    if url.lower().startswith('webcal://'): url = 'https://' + url[9:]
    if not re.match(r'^https?://', url, re.I): url = 'https://' + url
    return url

async def fetch(url):
    from describe import _public
    async with httpx.AsyncClient(timeout=10, follow_redirects=False, headers={'User-Agent': 'OiNanda-Agenda'}) as c:
        for _ in range(4):
            u = urlparse(url)
            if u.scheme not in ('http', 'https') or not u.hostname or not _public(u.hostname): raise HTTPException(400, 'Esse link não abriu. Confira se é o link publicado da sua agenda (termina em .ics).')
            try:
                async with c.stream('GET', url) as r:
                    if r.status_code in (301, 302, 303, 307, 308) and r.headers.get('location'):
                        url = urljoin(url, r.headers['location']); continue
                    if r.status_code >= 400: raise HTTPException(400, 'A agenda não abriu por esse link. Confira se ela está publicada.')
                    body = b''
                    async for ch in r.aiter_bytes():
                        body += ch
                        if len(body) > MAX: raise HTTPException(400, 'Essa agenda é grande demais para ler pelo link.')
            except httpx.HTTPError:
                raise HTTPException(400, 'A agenda não abriu por esse link agora. Tente de novo.')
            if b'BEGIN:VCALENDAR' not in body[:2000]: raise HTTPException(400, 'Esse link não é de uma agenda. Use o link que termina em .ics.')
            return body
    raise HTTPException(400, 'Esse link redireciona demais.')

def parse_busy(raw, start, end):
    """Intervalos ocupados (UTC) entre start e end, com as repetições abertas. Dia inteiro bloqueia o dia; 'livre' e cancelado não bloqueiam."""
    import icalendar, recurring_ical_events
    from zoneinfo import ZoneInfo
    cal = icalendar.Calendar.from_ical(raw)
    out = []
    for ev in recurring_ical_events.of(cal).between(start, end):
        if str(ev.get('TRANSP', '')).upper() == 'TRANSPARENT' or str(ev.get('STATUS', '')).upper() == 'CANCELLED': continue
        if str(ev.get('X-MICROSOFT-CDO-BUSYSTATUS', '')).upper() == 'FREE': continue
        a = ev.get('DTSTART'); b = ev.get('DTEND')
        if not a: continue
        a = a.dt; b = b.dt if b else None
        if isinstance(a, datetime):
            if a.tzinfo is None: a = a.replace(tzinfo=ZoneInfo('America/Sao_Paulo'))
            if b is None: b = a + timedelta(minutes=30)
            elif b.tzinfo is None: b = b.replace(tzinfo=ZoneInfo('America/Sao_Paulo'))
        else:  # dia inteiro
            tz = ZoneInfo('America/Sao_Paulo')
            bd = b if isinstance(b, date) and not isinstance(b, datetime) else a + timedelta(days=1)
            a = datetime(a.year, a.month, a.day, tzinfo=tz); b = datetime(bd.year, bd.month, bd.day, tzinfo=tz)
        out.append((a.astimezone(timezone.utc), b.astimezone(timezone.utc)))
    return out

async def busy(company_id, start, end):
    co = await db.ical_links.find_one({'company_id': company_id}, {'_id': 0, 'ics_in': 1})
    enc = (co or {}).get('ics_in')
    if not enc: return []
    hit = _cache.get(company_id)
    if hit and hit[1] > time.time(): raw = hit[0]
    else:
        try:
            raw = await fetch(decrypt(enc))
            await db.ical_links.update_one({'company_id': company_id}, {'$set': {'ics_ok_at': now()}, '$unset': {'ics_error': 1}})
        except Exception as e:
            log.warning('agenda por link não abriu: %s', getattr(e, 'detail', e))
            await db.ical_links.update_one({'company_id': company_id}, {'$set': {'ics_error': getattr(e, 'detail', 'não abriu')}})
            raw = hit[0] if hit else None
        if raw is None: return []
        _cache[company_id] = (raw, time.time() + 300)
    try: return parse_busy(raw, start, end)
    except Exception:
        log.warning('agenda por link com formato que não deu para ler'); return []

async def status(company):
    co = await db.ical_links.find_one({'company_id': company['id']}, {'_id': 0}) or {}
    out = co.get('ics_out')
    return {'in_set': bool(co.get('ics_in')), 'in_error': co.get('ics_error'), 'in_ok_at': co.get('ics_ok_at'),
            'out_url': f'{PUBLIC_URL}/api/agenda/feed/{out}.ics' if out else None}

class InUrl(BaseModel):
    url: str = Field(min_length=8, max_length=1000)

@router.get('/agenda/ical')
async def get_status(user=Depends(current_user)):
    return await status(user['company'])

@router.put('/agenda/ical')
async def set_in(body: InUrl, request: Request, user=Depends(owners)):
    url = _norm(body.url)
    raw = await fetch(url)
    try:
        n = len(parse_busy(raw, datetime.now(timezone.utc), datetime.now(timezone.utc) + timedelta(days=30)))
    except Exception:
        raise HTTPException(400, 'Não consegui ler essa agenda. Confira se é o link .ics publicado.')
    await db.ical_links.update_one({'company_id': user['company_id']}, {'$set': {'ics_in': encrypt(url), 'ics_ok_at': now()}, '$unset': {'ics_error': 1}}, upsert=True)
    _cache.pop(user['company_id'], None)
    await audit(request, user, 'agenda.ics_in')
    return {'ok': True, 'next30': n}

@router.delete('/agenda/ical')
async def del_in(request: Request, user=Depends(owners)):
    await db.ical_links.update_one({'company_id': user['company_id']}, {'$unset': {'ics_in': 1, 'ics_error': 1, 'ics_ok_at': 1}})
    _cache.pop(user['company_id'], None)
    await audit(request, user, 'agenda.ics_in_off')
    return {'ok': True}

@router.post('/agenda/ical/out')
async def new_out(request: Request, user=Depends(owners)):
    """Cria (ou troca) o link da agenda do Oi Nanda. O link antigo para de funcionar."""
    tok = secrets.token_urlsafe(24)
    await db.ical_links.update_one({'company_id': user['company_id']}, {'$set': {'ics_out': tok}}, upsert=True)
    await audit(request, user, 'agenda.ics_out')
    return await status(user['company'])

@router.delete('/agenda/ical/out')
async def del_out(request: Request, user=Depends(owners)):
    await db.ical_links.update_one({'company_id': user['company_id']}, {'$unset': {'ics_out': 1}})
    return {'ok': True}

def _esc(t): return str(t or '').replace('\\', '\\\\').replace(';', '\;').replace(',', '\\,').replace('\n', '\\n')
def _ts(d): return d.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')

@router.get('/agenda/feed/{tok}.ics')
async def feed(tok: str):
    if not re.fullmatch(r'[A-Za-z0-9_-]{20,64}', tok): raise HTTPException(404)
    link = await db.ical_links.find_one({'ics_out': tok}, {'_id': 0, 'company_id': 1})
    co = link and await db.companies.find_one({'id': link['company_id']}, {'_id': 0, 'id': 1, 'name': 1})
    if not co: raise HTTPException(404)
    t0 = now() - timedelta(days=30)
    rows = await db.appointments.find({'company_id': co['id'], 'status': {'$in': ['scheduled', 'confirmed', 'arrived', 'in_service']}, 'start': {'$gte': t0}}, {'_id': 0}).sort('start', 1).to_list(3000)
    names = {}
    for a in rows:
        cid = a.get('contact_id')
        if cid and cid not in names:
            c = await db.contacts.find_one({'id': cid}, {'_id': 0, 'name': 1})
            names[cid] = ((c or {}).get('name') or '').split(' ')[0]
    L = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//Oi Nanda//Agenda//PT', 'CALSCALE:GREGORIAN', 'METHOD:PUBLISH',
         f'X-WR-CALNAME:{_esc((co.get("name") or "Agenda") + " · Oi Nanda")}', 'X-PUBLISHED-TTL:PT15M', 'REFRESH-INTERVAL;VALUE=DURATION:PT15M']
    stamp = _ts(now())
    for a in rows:
        st = a['start'] if isinstance(a['start'], datetime) else datetime.fromisoformat(str(a['start']))
        en = a['end'] if isinstance(a['end'], datetime) else datetime.fromisoformat(str(a['end']))
        if st.tzinfo is None: st = st.replace(tzinfo=timezone.utc)
        if en.tzinfo is None: en = en.replace(tzinfo=timezone.utc)
        who = names.get(a.get('contact_id')) or ''
        L += ['BEGIN:VEVENT', f'UID:{a["id"]}@oinanda.com.br', f'DTSTAMP:{stamp}', f'DTSTART:{_ts(st)}', f'DTEND:{_ts(en)}',
              f'SUMMARY:{_esc((a.get("service_name") or "Horário marcado") + (" · " + who if who else ""))}', 'END:VEVENT']
    L.append('END:VCALENDAR')
    body = '\r\n'.join(L) + '\r\n'
    return Response(body, media_type='text/calendar; charset=utf-8', headers={'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex'})
