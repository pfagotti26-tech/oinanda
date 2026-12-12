"""Faturamento líquido: vendido menos taxas da maquininha (pela forma de pagamento) e comissões."""
import os
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from fastapi.testclient import TestClient
from core import db, now, uid
from main import app
import finance


def test_taxas():
    f = {**finance.DEF, 'debito_pct': 1.5, 'credito_pct': 3, 'parc_2_6_pct': 5, 'parc_7_12_pct': 8, 'boleto_fixed': 3}
    assert finance.fee_of({'total': 100, 'payment': 'cartao_debito'}, f) == 1.5
    assert finance.fee_of({'total': 100, 'payment': 'cartao_credito', 'installments': 1}, f) == 3
    assert finance.fee_of({'total': 100, 'payment': 'cartao_credito', 'installments': 5}, f) == 5
    assert finance.fee_of({'total': 100, 'payment': 'cartao_credito', 'installments': 10}, f) == 8
    assert finance.fee_of({'total': 100, 'payment': 'boleto'}, f) == 3
    assert finance.fee_of({'total': 100, 'payment': ''}, f) == 0
    f2 = {**f, 'parc': {**finance._parc(f), '3': 6.1}}
    assert finance.fee_of({'total': 100, 'payment': 'cartao_credito', 'installments': 3}, f2) == 6.1
    assert finance.fee_of({'total': 100, 'payment': 'cartao_credito', 'installments': 2}, f2) == 5


def test_liquido():
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dra Lia', 'email': 'lia@fat.com', 'password': 'senha-forte-1', 'company': 'Clínica Lumi', 'segment': 'clinica'})
        me = c.get('/api/auth/me').json(); cid = me['company']['id']; uidme = me['user']['id']
        assert c.put('/api/finance/fees', json={'debito_pct': 2, 'credito_pct': 3, 'parc_2_6_pct': 5, 'parc_7_12_pct': 8}).status_code == 200
        c.put('/api/commission/people', json={'pct': {uidme: 10}})
        p = c.post('/api/products', json={'name': 'Botox', 'kind': 'servico', 'price': 1000}).json()['id']
        ct = {'id': uid(), 'company_id': cid, 'name': 'Ana', 'wa_id': '5511999990009', 'created_at': now()}
        c.portal.call(lambda: db.contacts.insert_one(ct.copy()))
        for pay, inst in [('cartao_debito', 1), ('cartao_credito', 5), ('pix', 1)]:
            r = c.post('/api/sales', json={'contact_id': ct['id'], 'items': [{'product_id': p, 'name': 'Botox', 'qty': 1, 'price': 1000}], 'payment': pay, 'installments': inst,
                                           'sellers': [{'user_id': uidme, 'pct': 100}], 'promo_ids': []})
            assert r.status_code == 200, r.text
        g = c.get('/api/finance/fees').json(); assert g['parc']['5'] == 5 and g['parc']['10'] == 8
        r = c.put('/api/finance/fees', json={**{k: g[k] for k in finance.DEF}, 'parc': {**g['parc'], '5': 5}}); assert r.json()['parc']['5'] == 5
        d = c.get('/api/finance/net').json()
        assert d['sold'] == 3000 and d['fees'] == 70 and d['commissions'] == 300 and d['net'] == 2630
        assert {x['id']: x['fee'] for x in d['by_pay']} == {'debito': 20, 'parcelado': 50, 'pix': 0}
        assert d['products'][0]['name'] == 'Botox' and d['products'][0]['net'] == 2630
        assert d['fees_set'] and d['no_pay']['count'] == 0
