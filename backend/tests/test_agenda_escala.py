"""Escala: sala preferida do turno; folga 'só um período'; lista de exceções com quem remarcar."""
import os
from datetime import date, timedelta
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from fastapi.testclient import TestClient
from main import app

def test_escala_e_excecoes():
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dra Ivi', 'email': 'ivi@es.com', 'password': 'senha-forte-1', 'company': 'Clínica Ivi', 'segment': 'clinica'})
        d = date.today() + timedelta(days=7); d = d - timedelta(days=d.weekday())  # segunda
        hours = {'0': [['08:00', '12:00'], ['13:00', '18:00']]}
        sched = {'0': {'turns': [{'a': '08:00', 'b': '18:00', 'room': 'r2'}], 'pauses': [{'a': '12:00', 'b': '13:00'}]}}
        r = c.put('/api/agenda/settings', json={'services': [{'id': 'bt', 'name': 'Botox', 'duration': 30, 'capacity': 5}],
                                                'rooms': [{'id': 'r1', 'name': 'Sala 1'}, {'id': 'r2', 'name': 'Sala 2'}],
                                                'pros': [{'id': 'ma', 'name': 'Dra. Marina', 'hours': hours, 'sched': sched}]})
        assert r.status_code == 200, r.text
        assert c.get('/api/agenda/settings').json()['pros'][0]['sched']['0']['turns'][0]['room'] == 'r2'
        sl = c.get('/api/agenda/slots', params={'service_id': 'bt', 'date': str(d)}).json()
        assert '12:00' not in sl and '12:30' not in sl and '13:00' in sl  # pausa do almoço
        cid = c.post('/api/contacts', json={'name': 'Lia', 'phone': '11955551111'}).json()['id']
        a = c.post('/api/appointments', json={'contact_id': cid, 'service_id': 'bt', 'date': str(d), 'time': '09:00'}).json()
        assert a['room_id'] == 'r2'  # sala preferida do turno
        # só à tarde nesse dia: a de 09:00 aparece para remarcar
        body = {'pro_id': 'ma', 'date': str(d), 'kind': 'only', 'start_time': '14:00', 'end_time': '18:00'}
        pv = c.post('/api/agenda/blocks/preview', json=body).json()['items']
        assert [x['id'] for x in pv] == [a['id']]
        r = c.post('/api/agenda/blocks', json=body).json()
        assert r['blocks'] == 2 and r['conflicts'] == 1
        assert '10:00' not in c.get('/api/agenda/slots', params={'service_id': 'bt', 'date': str(d)}).json()
        assert '14:00' in c.get('/api/agenda/slots', params={'service_id': 'bt', 'date': str(d)}).json()
        ex = c.get('/api/agenda/exceptions').json()
        assert len(ex) == 1 and ex[0]['kind'] == 'only' and ex[0]['only'] == ['14:00', '18:00'] and ex[0]['conflicts'] == 1
        # feriado da clínica
        c.post('/api/agenda/blocks', json={'date': str(d + timedelta(days=2)), 'kind': 'holiday', 'reason': 'Feriado'})
        assert len(c.get('/api/agenda/exceptions').json()) == 2
        c.delete(f"/api/agenda/blocks/{ex[0]['id']}?all=true")
        assert len(c.get('/api/agenda/exceptions').json()) == 1
