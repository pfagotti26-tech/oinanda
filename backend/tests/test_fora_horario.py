"""Só fora do horário: dentro do horário do time a Nanda só sugere; à noite e no fim de semana ela atende sozinha."""
import os, asyncio
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from datetime import datetime
from zoneinfo import ZoneInfo
from fastapi.testclient import TestClient
import inbox
from main import app

def test_fora_do_horario(monkeypatch):
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Lívia', 'email': 'fh1@x.com', 'password': 'senha-forte-1', 'company': 'Bella', 'segment': 'clinica'})
        s = c.put('/api/ai/settings', json={'default_mode': 'auto', 'off_hours_only': True}).json()
        assert s['off_hours_only'] is True and s['default_mode'] == 'auto'
        co = c.get('/api/auth/me').json()['company']
        tz = ZoneInfo('America/Sao_Paulo')
        # sem horário definido: segue atendendo
        assert c.portal.call(inbox.open_now, co) is False
        c.put('/api/agenda/settings', json={'hours': {'0': [['09:00', '18:00']], '1': [], '2': [], '3': [], '4': [], '5': [], '6': []}})
        monkeypatch.setattr(inbox, 'now', lambda: datetime(2026, 12, 7, 10, 0, tzinfo=tz))  # segunda 10h
        assert c.portal.call(inbox.open_now, co) is True
        monkeypatch.setattr(inbox, 'now', lambda: datetime(2026, 12, 7, 20, 0, tzinfo=tz))  # segunda 20h
        assert c.portal.call(inbox.open_now, co) is False
