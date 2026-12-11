"""Planos: montar com opções, enviar, a cliente abre, escolhe, manda o comprovante; o time confirma e vira venda."""
import os, io
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
os.environ.setdefault('MEDIA_DIR', '/tmp/oinanda-test-media')
from unittest.mock import patch, AsyncMock
from fastapi.testclient import TestClient
from core import db, now, uid
from main import app
import plans


def test_pix_crc():
    # exemplo público do Banco Central (chave aleatória, sem valor): o CRC confere
    code = plans.pix_code('123e4567-e12b-12d1-a456-426655440000', 'Fulano de Tal', 'BRASILIA', 0)
    assert code.startswith('000201') and len(code.split('6304')[-1]) == 4
    assert plans.crc16('123456789') == '29B1'
    c = plans.pix_code('a@b.com', 'Clínica Lumi', 'São Paulo', 302.4, 'PLANOabc')
    assert '5406302.40' in c and 'CLINICA LUMI' in c and 'SAO PAULO' in c


def test_fluxo_plano():
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dra Lia', 'email': 'lia@plano.com', 'password': 'senha-forte-1', 'company': 'Clínica Lumi', 'segment': 'clinica'})
        me = c.get('/api/auth/me').json(); cid = me['company']['id']; uidme = me['user']['id']
        c.put('/api/agenda/settings', json={'services': [{'id': 'laser', 'name': 'Laser', 'duration': 60, 'capacity': 1}],
                                           'pros': [{'id': 'ma', 'name': 'Dra. Marina', 'user_id': uidme}]})
        ax = c.post('/api/products', json={'name': 'Laser axilas', 'kind': 'servico', 'price': 120}).json()['id']
        vi = c.post('/api/products', json={'name': 'Laser virilha', 'kind': 'servico', 'price': 160}).json()['id']
        r = c.put('/api/plans/settings', json={'discount_pct': 10, 'installments': 5, 'deposit_pct': 20, 'valid_days': 7, 'pix_key': 'pix@lumi.com',
                                               'pix_name': 'Clinica Lumi Ltda', 'pix_city': 'Sao Paulo', 'color': '#2F7D74', 'nudge': True})
        assert r.status_code == 200, r.text
        ct = {'id': uid(), 'company_id': cid, 'name': 'Juliana Costa', 'wa_id': '5511999990002', 'created_at': now(), 'last_in_at': now()}
        c.portal.call(lambda: db.contacts.insert_one(ct.copy()))
        st = c.get('/api/plans/start', params={'contact_id': ct['id']}).json()
        assert st['settings']['word'] == 'plano' and len(st['catalog']) == 2 and st['pros'][0]['name'] == 'Dra. Marina'
        body = {'contact_id': ct['id'], 'title': 'Laser axilas e virilha', 'rec': 1, 'discount_pct': 10, 'installments': 5, 'deposit_pct': 20, 'valid_days': 7, 'pro_id': 'ma',
                'options': [{'name': 'Só axilas', 'items': [{'product_id': ax, 'name': 'Laser axilas', 'price': 120, 'qty': 6, 'every_days': 30}]},
                            {'name': 'Axilas + virilha', 'items': [{'product_id': ax, 'name': 'Laser axilas', 'price': 120, 'qty': 6, 'every_days': 30},
                                                                   {'product_id': vi, 'name': 'Laser virilha', 'price': 160, 'qty': 6, 'every_days': 30}]}]}
        p = c.post('/api/plans', json=body).json()
        o2 = p['options'][1]['id']
        k = p['calc'][o2]
        assert k['subtotal'] == 1680 and k['total'] == 1512 and k['per_session'] == 126 and k['deposit'] == 302.4 and k['installment'] == 302.4
        assert p['value'] == 1512 and p['status'] == 'draft'
        # envio dentro das 24 h: mensagem com botão (Meta simulada)
        with patch('whatsapp.graph', new=AsyncMock(return_value={'messages': [{'id': 'wamid.x'}]})):
            c.portal.call(lambda: db.wa_numbers.insert_one({'company_id': cid, 'phone_number_id': '1', 'token_enc': __import__('whatsapp').encrypt('t'), 'waba_id': 'w'}))
            r = c.post(f'/api/plans/{p["id"]}/send')
        assert r.status_code == 200, r.text
        assert r.json()['status'] == 'sent'
        tok = c.portal.call(lambda: db.plans.find_one({'id': p['id']}))['token']
        # página da cliente
        pg = c.get(f'/api/pub/p/{tok}')
        assert pg.status_code == 200 and 'Juliana' in pg.text and '__DATA__' not in pg.text
        c.post(f'/api/pub/p/{tok}/view')
        d = c.get(f'/api/pub/p/{tok}/data').json()
        assert d['status'] == 'viewed' and d['rec'] == o2 and d['pix'] and 'pix_code' not in d
        d = c.post(f'/api/pub/p/{tok}/choose', json={'option_id': o2, 'pay': 'pix'}).json()
        assert d['status'] == 'accepted' and d['pix_value'] == 302.4 and d['pix_code'].startswith('000201') and '<svg' in d['pix_qr']
        lst = c.get('/api/plans').json()
        assert lst['need'][0]['why'] == 'accepted' and lst['funnel'] == {'sent': 1, 'viewed': 1, 'accepted': 1, 'paid': 0}
        d = c.post(f'/api/pub/p/{tok}/proof', files={'file': ('c.png', io.BytesIO(b'\x89PNG fake'), 'image/png')}).json()
        assert d['status'] == 'proof'
        assert c.get(f'/api/plans/{p["id"]}/proof').status_code == 200
        bell = c.get('/api/alerts').json()['items']
        assert any(x['to'] == 'vendas:planos' and 'comprovante' in x['title'] for x in bell)
        r = c.post(f'/api/plans/{p["id"]}/confirm', json={})
        assert r.status_code == 200, r.text
        pp = r.json(); assert pp['status'] == 'paid' and pp['sale_id']
        s = c.portal.call(lambda: db.sales.find_one({'id': pp['sale_id']}))
        assert abs(s['total'] - 1512) < 0.01 and s['payment'] == 'pix' and s['sellers'][0]['user_id'] == uidme
        assert c.get(f'/api/pub/p/{tok}/data').json()['status'] == 'paid'
        assert c.post(f'/api/pub/p/{tok}/choose', json={'option_id': o2}).status_code == 400
        # orçamento em loja: palavra muda
        assert plans.word({'segment': 'loja'}) == 'orçamento'
