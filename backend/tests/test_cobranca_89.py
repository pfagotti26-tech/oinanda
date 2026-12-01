"""Plano Oi Nanda montado (R$ 89 + adicionais), igual ao site."""
import os, asyncio
os.environ.update(MONGO_URL='mock', MP_ACCESS_TOKEN='TEST-x')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from fastapi.testclient import TestClient
import billing
from core import db
from main import app

def test_precos_iguais_ao_site():
    assert billing.cfg_price() == 89
    assert billing.cfg_price(3, 500) == 246            # exemplo do site: 89 + 78 + 79
    assert billing.cfg_price(5, 1500, True) == 89 + 39 * 2 + 29 * 2 + 179 + 79
    assert billing.price_of('oinanda', 'annual', 0, 1, 200, False) == 890

def test_assina_plano_montado(monkeypatch):
    calls = []
    async def fake_mp(method, path, body=None):
        calls.append((method, path, body))
        if method == 'POST': return {'id': 'SUB89', 'init_point': 'https://mp/x'}
        return {'id': 'SUB89', 'status': 'authorized', 'next_payment_date': '2030-01-10T00:00:00Z', 'external_reference': cid}
    monkeypatch.setattr(billing, 'mp', fake_mp)
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dona N', 'email': 'n89@x.com', 'password': 'senha-forte-1', 'company': 'Loja 89', 'segment': 'loja'})
        cid = c.get('/api/auth/me').json()['company']['id']
        b = c.get('/api/billing').json()
        assert b['model']['base'] == 89 and b['model']['nanda']['500'] == 79
        r = c.post('/api/billing/subscribe', json={'plan': 'oinanda', 'people': 3, 'nanda': 500, 'team': False, 'email': 'n89@x.com'}).json()
        assert r['amount'] == 246 and calls[-1][2]['auto_recurring']['transaction_amount'] == 246
        assert 'Nanda 500' in calls[-1][2]['reason']
        b = c.post('/api/billing/sync').json()
        assert b['state'] in ('active', 'trial') and b['plan'] == 'oinanda'
        assert b['limits']['users'] == 3 and b['limits']['atend'] == 500 and 'auto' in b['limits']['features'] and 'metas' not in b['limits']['features']
        co = asyncio.run(db.companies.find_one({'id': cid}, {'_id': 0}))
        assert co['billing']['people'] == 3 and co['billing']['nanda'] == 500
        # Pacote Time libera metas
        asyncio.run(db.companies.update_one({'id': cid}, {'$set': {'billing.team': True}}))
        assert 'metas' in c.get('/api/billing').json()['limits']['features']
