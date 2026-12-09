"""Cancelou no teste com cartão e assinou de novo: a nova assinatura cobra na hora e o teste antigo deixa de valer."""
import os
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from datetime import timedelta
from types import SimpleNamespace
from core import now


def test_reassinar_depois_de_cancelar_no_teste():
    from fastapi.testclient import TestClient
    from main import app, db
    import billing
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dona R', 'email': 'dr@x.com', 'password': 'senha-forte-1', 'company': 'Clínica R', 'segment': 'clinica'})
        co = c.portal.call(db.companies.find_one, {'name': 'Clínica R'}, {'_id': 0})
        tu = now() + timedelta(days=5)
        b = {'sub_id': 'S1', 'status': 'cancelled', 'since': now() - timedelta(days=2), 'trial_until': tu, 'paid_until': tu, 'plan': 'oinanda', 'cycle': 'monthly', 'amount': 89,
             'pending': {'sub_id': 'S2', 'plan': 'oinanda', 'cycle': 'monthly', 'amount': 89, 'trial': False, 'people': 1, 'nanda': 200, 'team': False}}
        c.portal.call(db.companies.update_one, {'id': co['id']}, {'$set': {'billing': b, 'plan': 'oinanda', 'trial_used': True, 'trial_ends_at': tu}})
        co = c.portal.call(db.companies.find_one, {'id': co['id']}, {'_id': 0})
        # a nova assinatura não ganha dias grátis de novo: o Mercado Pago cobra na hora
        body = SimpleNamespace(plan='oinanda', cycle='monthly', extra_users=0, people=1, nanda=200, team=False)
        amount, trial, rec, _ = billing.sub_plan(co, body)
        assert not trial and 'free_trial' not in rec and amount == 89
        nxt = (now() + timedelta(days=30)).isoformat().replace('+00:00', 'Z')
        assert c.portal.call(billing.apply, co, {'id': 'S2', 'status': 'authorized', 'next_payment_date': nxt, 'external_reference': co['id']})
        co = c.portal.call(db.companies.find_one, {'id': co['id']}, {'_id': 0})
        assert 'trial_until' not in co['billing'] and co['billing']['sub_id'] == 'S2'
        assert billing.plan_of(co)[0] == 'active' and billing.card_trial(co) is None
