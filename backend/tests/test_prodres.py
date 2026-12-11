"""Resultados dos produtos: total, lucro pelo custo dos lotes, origem (indicação, reposição, balcão), profissionais e ranking."""
import os
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from datetime import timedelta
from fastapi.testclient import TestClient
from core import db, now, uid
from main import app


def test_resultados():
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dra Lia', 'email': 'lia@res.com', 'password': 'senha-forte-1', 'company': 'Clínica Lia', 'segment': 'clinica'})
        me = c.get('/api/auth/me').json(); cid = me['company']['id']; uidme = me['user']['id']
        assert c.get('/api/products/results').json()['empty']
        c.put('/api/agenda/settings', json={'services': [{'id': 'laser', 'name': 'Laser', 'duration': 60, 'capacity': 1}],
                                           'pros': [{'id': 'ma', 'name': 'Dra. Marina', 'user_id': uidme}]})
        c.put('/api/commission/people', json={'pct': {uidme: 10}})
        fps = c.post('/api/products', json={'name': 'Protetor FPS 50', 'kind': 'produto', 'price': 100}).json()['id']
        gel = c.post('/api/products', json={'name': 'Gel', 'kind': 'produto', 'price': 50}).json()['id']
        c.post('/api/stock/count', json={'items': [{'product_id': fps, 'qty': 0}, {'product_id': gel, 'qty': 0}]})
        c.post(f'/api/stock/{fps}/in', json={'qty': 10, 'cost': 60}); c.post(f'/api/stock/{gel}/in', json={'qty': 10})
        ct = {'id': uid(), 'company_id': cid, 'name': 'Ana', 'wa_id': '5511999990001', 'created_at': now()}
        c.portal.call(lambda: db.contacts.insert_one(ct.copy()))
        # pedido de cuidados pós da Dra. Marina, vendido pela recepção: conta para ela
        o = {'id': uid(), 'company_id': cid, 'contact_id': ct['id'], 'contact_name': 'Ana', 'pro_id': 'ma', 'pro_name': 'Dra. Marina', 'service_name': 'Laser',
             'items': [{'product_id': fps, 'name': 'Protetor FPS 50', 'price': 100}], 'total': 100, 'status': 'pickup', 'created_at': now(), 'sent_at': now()}
        c.portal.call(lambda: db.care_orders.insert_one(o.copy()))
        r = c.post('/api/sales', json={'contact_id': ct['id'], 'move_won': False, 'care_id': o['id'], 'items': [{'product_id': fps, 'name': 'Protetor FPS 50', 'qty': 1, 'price': 100}]})
        assert r.status_code == 200, r.text
        c.post('/api/sales', json={'contact_id': ct['id'], 'move_won': False, 'items': [{'product_id': gel, 'name': 'Gel', 'qty': 2, 'price': 50}]})
        d = c.get('/api/products/results').json()
        assert d['total'] == 200 and d['sales'] == 2
        assert d['origin']['kit']['value'] == 100 and d['origin']['desk']['value'] == 100
        assert d['profit'] == 40 and d['margin'] == 40 and d['missing_cost']   # gel sem custo fica fora da margem
        assert d['funnel']['kit'] == {'sent': 1, 'answered': 1, 'bought': 1} and d['kit_conv'] == 100
        p = d['pros'][0]; assert p['name'] == 'Dra. Marina' and p['sold'] == 1 and p['value'] == 100 and p['commission'] == 10
        rk = {x['name']: x for x in d['products']}
        assert rk['Protetor FPS 50']['margin'] == 40 and rk['Gel']['margin'] is None and rk['Protetor FPS 50']['seal'] == 'profit'
        assert len(d['series']) >= 1 and abs(sum(d['series']) - 200) < 0.01
