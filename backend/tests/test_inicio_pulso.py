import os
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from datetime import timedelta
from fastapi.testclient import TestClient
from core import db, now, uid
from main import app

def test_pulso_do_inicio_dono_e_atendente():
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dona Rosa', 'email': 'rosa@pu.com', 'password': 'senha-forte-1', 'company': 'Loja Rosa', 'segment': 'loja'})
        me = c.get('/api/auth/me').json(); cid = me['company']['id']
        inv = c.post('/api/team', json={'name': 'Ana', 'email': 'ana@pu.com', 'role': 'agent'}).json()
        ana = inv['member']['id'] if 'member' in inv else inv['id']
        stages = c.get('/api/funnel/stages').json(); op = [s['id'] for s in stages if s['kind'] == 'open']
        def ct(**k):
            d = {'id': uid(), 'company_id': cid, 'name': 'X', 'wa_id': '55119' + uid()[:8], 'created_at': now(), 'channel': 'whatsapp', **k}
            c.portal.call(lambda: db.contacts.insert_one(d.copy())); return d['id']
        # janela fecha em 2 h (escreveu há 22 h) e outra ainda tem tempo
        ct(last_dir='in', last_in_at=now() - timedelta(hours=22), assigned_to=ana)
        ct(last_dir='in', last_in_at=now() - timedelta(hours=1))
        ct(source='anuncio', ad={'source_id': '1'})
        ct(stage=op[1], value=500, last_at=now() - timedelta(days=5), assigned_to=ana)
        ct(stage=op[1], value=300, last_at=now())
        c.portal.call(lambda: db.checkout_events.insert_one({'id': uid(), 'company_id': cid, 'key': 'kw:t1:pending', 'kind': 'pending', 'resolved': False, 'value': 120, 'at': now()}))
        k = c.post('/api/contacts', json={'name': 'Bia', 'phone': '11977775555'}).json()
        c.post('/api/sales', json={'contact_id': k['id'], 'items': [{'name': 'Corte', 'qty': 1, 'price': 90}], 'payment': 'pix'})
        p = c.get('/api/home/pulse').json()
        assert p['mine'] is False and p['closing'] == 1
        assert p['new'] >= 5 and p['new_ad'] == 1
        assert p['sales_today'] == 90 and p['sales_month'] == 90
        assert p['open_n'] == 2 and p['open_value'] == 800 and p['stale_n'] == 1 and p['stale_value'] == 500
        assert p['pay_n'] == 1 and p['pay_value'] == 120
        # números do mês no Início novo: contatos novos (com os de anúncio) e horários marcados (quantos pela Nanda)
        assert p['new_month'] >= 5 and p['new_month_ad'] == 1 and p['new_month_delta'] is None
        c.portal.call(lambda: db.appointments.insert_many([{'id': uid(), 'company_id': cid, 'start': now() + timedelta(days=1), 'status': 'scheduled', 'created_at': now(), 'by': 'Nanda (IA)'},
                                                           {'id': uid(), 'company_id': cid, 'start': now() + timedelta(days=2), 'status': 'scheduled', 'created_at': now(), 'by': 'Dona Rosa'},
                                                           {'id': uid(), 'company_id': cid, 'start': now() + timedelta(days=3), 'status': 'canceled', 'created_at': now(), 'by': 'Dona Rosa'}]))
        p = c.get('/api/home/pulse').json()
        assert p['appts_month'] == 2 and p['appts_month_nanda'] == 1
        c.post('/api/auth/logout'); c.cookies.clear()
        if True:
            a = c
            a.post('/api/auth/login', json={'email': 'ana@pu.com', 'password': inv['temp_password']})
            a.post('/api/auth/password', json={'current_password': inv['temp_password'], 'new_password': 'Senha-da-Ana-1'})
            q = a.get('/api/home/pulse').json()
            assert q['mine'] is True and q['closing'] == 1 and q['open_n'] == 1 and q['open_value'] == 500
            assert q['sales_month'] == 0 and 'new' not in q and 'pay_n' not in q and 'unassigned' not in q
