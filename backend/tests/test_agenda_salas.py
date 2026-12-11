"""Salas e aparelhos: a sala diz o que acontece nela; o aparelho limita quantos atendimentos ao mesmo tempo; a limpeza prende a sala."""
import os
from datetime import date, timedelta
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from fastapi.testclient import TestClient
from main import app

def test_salas_aparelho_e_limpeza():
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dra Sol', 'email': 'sol@sl.com', 'password': 'senha-forte-1', 'company': 'Clínica Sol', 'segment': 'clinica'})
        svs = [{'id': 'laser', 'name': 'Laser', 'duration': 30, 'capacity': 5, 'cleanup': 10}, {'id': 'botox', 'name': 'Botox', 'duration': 30, 'capacity': 5}]
        r = c.put('/api/agenda/settings', json={'services': svs, 'rooms': [{'name': 'Sala 1', 'services': ['botox']}, {'name': 'Sala 2', 'services': ['laser']}, {'name': 'Sala 3', 'services': []}],
                                                'devices': [{'name': 'Laser Soprano', 'qty': 1, 'services': ['laser']}]})
        assert r.status_code == 200, r.text
        st = c.get('/api/agenda/settings').json()
        assert [x['name'] for x in st['rooms']] == ['Sala 1', 'Sala 2', 'Sala 3'] and st['devices'][0]['qty'] == 1 and st['services'][0]['cleanup'] == 10
        d = date.today() + timedelta(days=7); d = d - timedelta(days=d.weekday())
        ids = [c.post('/api/contacts', json={'name': n, 'phone': '1195555000' + str(i)}).json()['id'] for i, n in enumerate(['Ana', 'Bia', 'Cris', 'Duda'])]
        a = c.post('/api/appointments', json={'contact_id': ids[0], 'service_id': 'laser', 'date': str(d), 'time': '09:00'}).json()
        assert a['room_name'] in ('Sala 2', 'Sala 3')
        sl = c.get('/api/agenda/slots', params={'service_id': 'laser', 'date': str(d)}).json()
        assert '09:00' not in sl and '09:30' in sl  # um aparelho só; a limpeza não prende o aparelho
        # botox ao mesmo tempo: Sala 1 livre
        b = c.post('/api/appointments', json={'contact_id': ids[1], 'service_id': 'botox', 'date': str(d), 'time': '09:00'}).json()
        assert b['room_name'] in ('Sala 1', 'Sala 3') and b['room_name'] != a['room_name']
        # mais um botox às 09:00: só sobra a Sala 3 se ela não foi usada; terceiro não cabe
        c3 = c.post('/api/appointments', json={'contact_id': ids[2], 'service_id': 'botox', 'date': str(d), 'time': '09:00'})
        used = {a['room_name'], b['room_name']}
        if {'Sala 1', 'Sala 3'} <= used: assert c3.status_code == 409
        else: assert c3.status_code == 200 and c3.json()['room_name'] not in used
        r4 = c.post('/api/appointments', json={'contact_id': ids[3], 'service_id': 'botox', 'date': str(d), 'time': '09:00'})
        assert r4.status_code == 409
