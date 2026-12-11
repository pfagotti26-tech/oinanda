"""Unidades: cada uma com horário e salas; a escala diz onde a profissional está; o horário leva a unidade e o endereço."""
import os
from datetime import date, timedelta
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from fastapi.testclient import TestClient
from main import app

def test_unidades():
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dra Uma', 'email': 'uma@un.com', 'password': 'senha-forte-1', 'company': 'Clínica Uma', 'segment': 'clinica'})
        d = date.today() + timedelta(days=7); d = d - timedelta(days=d.weekday())
        wk = {str(i): [['08:00', '19:00']] for i in range(5)}
        sched = {'0': {'turns': [{'a': '08:00', 'b': '12:00', 'unit': 'js'}, {'a': '14:00', 'b': '19:00', 'unit': 'bt'}], 'pauses': []}}
        r = c.put('/api/agenda/settings', json={'services': [{'id': 'bt', 'name': 'Botox', 'duration': 60, 'capacity': 5}],
            'rooms': [{'id': 'r1', 'name': 'Sala 1'}, {'id': 'r4', 'name': 'Sala 4'}],
            'units': [{'id': 'js', 'name': 'Jardim Social', 'address': 'Rua A, 1', 'hours': wk, 'rooms': ['r1']},
                      {'id': 'bt', 'name': 'Batel', 'address': 'Av. B, 2', 'hours': {str(i): [['09:00', '20:00']] for i in range(5)}, 'rooms': ['r4']}],
            'pros': [{'id': 'ma', 'name': 'Dra. Marina', 'hours': {'0': [['08:00', '12:00'], ['14:00', '19:00']]}, 'sched': sched}]})
        assert r.status_code == 200, r.text
        js = c.get('/api/agenda/slots', params={'service_id': 'bt', 'date': str(d), 'unit_id': 'js'}).json()
        bt = c.get('/api/agenda/slots', params={'service_id': 'bt', 'date': str(d), 'unit_id': 'bt'}).json()
        assert '09:00' in js and '15:00' not in js  # à tarde ela está no Batel
        assert '15:00' in bt and '09:00' not in bt
        cid = c.post('/api/contacts', json={'name': 'Lia', 'phone': '11955552222'}).json()['id']
        a = c.post('/api/appointments', json={'contact_id': cid, 'service_id': 'bt', 'date': str(d), 'time': '15:00'}).json()
        assert a['unit_name'] == 'Batel' and a['unit_address'] == 'Av. B, 2' and a['room_id'] == 'r4'
        b = c.post('/api/appointments', json={'contact_id': cid, 'service_id': 'bt', 'date': str(d), 'time': '09:00'}).json()
        assert b['unit_name'] == 'Jardim Social' and b['room_id'] == 'r1'
