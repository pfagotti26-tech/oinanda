"""Assinatura com o cartão dentro do app (card_token do Mercado Pago) e mensalidade reembolsada."""
import os
from datetime import timedelta
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from fastapi.testclient import TestClient
from fastapi import HTTPException
import billing
from core import db, now
from main import app

def test_cartao_no_app_e_reembolso(monkeypatch):
    calls, subs = [], {}
    async def fake_mp(method, path, body=None):
        calls.append((method, path, body))
        if method == 'POST' and path == '/preapproval':
            if body.get('card_token_id') == 'tok-recusado': raise HTTPException(400, 'O Mercado Pago recusou: cc_rejected_insufficient_amount')
            sid = 'sub%d' % (len(subs) + 1)
            nxt = (now() + timedelta(days=7)).isoformat()
            subs[sid] = {'id': sid, 'status': body['status'], 'external_reference': body['external_reference'], 'next_payment_date': nxt}
            return dict(subs[sid])
        if method == 'GET' and path.startswith('/preapproval/'): return subs[path.split('/')[-1]]
        if method == 'PUT': subs[path.split('/')[-1]]['status'] = body['status']; return subs[path.split('/')[-1]]
        if path.startswith('/authorized_payments/'):
            return {'id': 'pay1', 'preapproval_id': 'sub1', 'transaction_amount': 89, 'debit_date': now().isoformat(), 'status': 'processed',
                    'payment': {'status': 'refunded', 'status_detail': 'refunded'}}
        return {}
    monkeypatch.setattr(billing, 'mp', fake_mp); monkeypatch.setenv('MP_ACCESS_TOKEN', 'APP_USR-x'); monkeypatch.setenv('MP_PUBLIC_KEY', 'APP_USR-pk'); monkeypatch.setenv('MP_INAPP', '1')
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dona C', 'email': 'dc@x.com', 'password': 'senha-forte-1', 'company': 'Loja C', 'segment': 'loja'})
        cid = c.get('/api/auth/me').json()['company']['id']
        c.portal.call(lambda: db.companies.update_one({'id': cid}, {'$set': {'plan': 'demo'}, '$unset': {'trial_ends_at': ''}}))
        b = c.get('/api/billing').json()
        assert b['pk'] == 'APP_USR-pk'
        monkeypatch.setenv('MP_INAPP', '0'); assert c.get('/api/billing').json()['pk'] is None  # antes de ligar: só o admin vê
        monkeypatch.setenv('MP_INAPP', '1')
        body = {'plan': 'oinanda', 'cycle': 'monthly', 'people': 1, 'nanda': 200, 'team': False, 'email': 'dc@x.com'}
        # cartão recusado: mensagem clara, nada muda
        r = c.post('/api/billing/card', json={**body, 'card_token_id': 'tok-recusado'})
        assert r.status_code == 400 and 'limite' in r.json()['detail']
        # cartão aceito: assinatura já autorizada, com os 7 dias grátis, sem sair do app
        r = c.post('/api/billing/card', json={**body, 'card_token_id': 'tok-ok-123456'}).json()
        post = [x for x in calls if x[0] == 'POST' and x[2].get('card_token_id') == 'tok-ok-123456'][0][2]
        assert post['status'] == 'authorized' and post['auto_recurring']['free_trial']['frequency'] == 7 and post['auto_recurring']['transaction_amount'] == 89
        assert r['confirmed'] and r['trial'] and r['billing']['status'] == 'active'
        co = c.portal.call(lambda: db.companies.find_one({'id': cid}, {'_id': 0}))
        assert co['billing']['sub_id'] == 'sub1' and co['trial_used'] and not co['billing'].get('pending_url')
        # mensalidade reembolsada no Mercado Pago: assinatura encerrada e acesso pago acaba
        c.post('/api/billing/webhook', json={'type': 'subscription_authorized_payment', 'data': {'id': 'pay1'}})
        co = c.portal.call(lambda: db.companies.find_one({'id': cid}, {'_id': 0}))
        assert subs['sub1']['status'] == 'cancelled' and co['billing']['status'] == 'cancelled' and co['billing'].get('refunded_at')
        pay = c.portal.call(lambda: db.payments.find_one({'id': 'pay1'}, {'_id': 0}))
        assert pay['status'] == 'refunded'
