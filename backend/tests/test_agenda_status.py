"""Agenda: Chegou e Em atendimento continuam ocupando o horário; sessão conta quantas vezes a pessoa fez o serviço."""
import os
from datetime import date, timedelta
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from fastapi.testclient import TestClient
from main import app

def test_chegou_em_atendimento_e_sessao():
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dra Rê', 'email': 're@ag.com', 'password': 'senha-forte-1', 'company': 'Clínica Rê', 'segment': 'clinica'})
        sv = c.get('/api/agenda/settings').json()['services'][0]
        cid = c.post('/api/contacts', json={'name': 'Lia', 'phone': '11955550000'}).json()['id']
        d = date.today() + timedelta(days=7); d = d - timedelta(days=d.weekday())
        a1 = c.post('/api/appointments', json={'contact_id': cid, 'service_id': sv['id'], 'date': str(d), 'time': '09:00'}).json()
        a2 = c.post('/api/appointments', json={'contact_id': cid, 'service_id': sv['id'], 'date': str(d + timedelta(days=1)), 'time': '09:00'}).json()
        r = c.patch(f"/api/appointments/{a1['id']}", json={'status': 'arrived'}).json()
        assert r['status'] == 'arrived' and r['status_label'] == 'Chegou' and r['arrived_at']
        assert '09:00' not in c.get('/api/agenda/slots', params={'service_id': sv['id'], 'date': str(d)}).json()  # continua ocupado
        r = c.patch(f"/api/appointments/{a1['id']}", json={'status': 'in_service'}).json()
        assert r['status_label'] == 'Em atendimento' and r['started_at']
        rows = {x['id']: x for x in c.get('/api/appointments', params={'start': str(d), 'end': str(d + timedelta(days=2))}).json()}
        assert 'session_n' not in rows[a1['id']] or rows[a1['id']]['session_n'] == 1
        assert rows[a2['id']]['session_n'] == 2
        r = c.patch(f"/api/appointments/{a2['id']}", json={'status': 'canceled'}).json()
        assert r['canceled_at']
