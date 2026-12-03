"""Agenda por link (Outlook, iPhone): compromissos de lá bloqueiam horários; o link do Oi Nanda mostra os horários marcados."""
import os
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient
import icsfeed
from main import app

def ics(day):
    d = day.strftime('%Y%m%d')
    return f'''BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Microsoft//Outlook//EN
BEGIN:VEVENT
UID:a1
DTSTART;TZID=E. South America Standard Time:{d}T100000
DTEND;TZID=E. South America Standard Time:{d}T113000
SUMMARY:Dentista
END:VEVENT
BEGIN:VEVENT
UID:a2
DTSTART:{d}T170000Z
DTEND:{d}T180000Z
TRANSP:TRANSPARENT
SUMMARY:Livre
END:VEVENT
BEGIN:VEVENT
UID:a3
DTSTART:{d}T190000Z
DTEND:{d}T193000Z
RRULE:FREQ=DAILY;COUNT=3
SUMMARY:Reunião diária
END:VEVENT
END:VCALENDAR
'''.encode()

def test_parse_busy():
    day = (datetime.now(timezone.utc) + timedelta(days=3)).date()
    st = datetime.combine(day, datetime.min.time(), timezone.utc); en = st + timedelta(days=5)
    b = icsfeed.parse_busy(ics(day), st, en)
    assert len(b) == 4  # dentista + 3 repetições; o "livre" não bloqueia

def test_link_entra_e_sai(monkeypatch):
    day = datetime.now(timezone.utc).date() + timedelta(days=2)
    while day.weekday() > 4: day += timedelta(days=1)
    async def fake_fetch(url): return ics(day)
    monkeypatch.setattr(icsfeed, 'fetch', fake_fetch)
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Lívia', 'email': 'ag1@x.com', 'password': 'senha-forte-1', 'company': 'Bella', 'segment': 'clinica'})
        assert c.get('/api/agenda/ical').json() == {'in_set': False, 'in_error': None, 'in_ok_at': None, 'out_url': None}
        r = c.put('/api/agenda/ical', json={'url': 'webcal://outlook.office365.com/owa/calendar/x/calendar.ics'}); assert r.status_code == 200
        assert c.get('/api/agenda/settings').json()['ical']['in_set'] is True
        assert 'ics_in' not in c.get('/api/auth/me').json()['company']
        out = c.post('/api/agenda/ical/out').json()['out_url']; assert out.endswith('.ics')
        tok = out.rsplit('/', 1)[1]
        f = c.get('/api/agenda/feed/' + tok); assert f.status_code == 200 and f.text.startswith('BEGIN:VCALENDAR') and 'text/calendar' in f.headers['content-type']
        assert c.get('/api/agenda/feed/' + 'x' * 32 + '.ics').status_code == 404
        out2 = c.post('/api/agenda/ical/out').json()['out_url']
        assert c.get('/api/agenda/feed/' + tok).status_code == 404 and out2 != out  # trocar o link desliga o antigo
        assert c.delete('/api/agenda/ical').json()['ok'] and c.get('/api/agenda/ical').json()['in_set'] is False
