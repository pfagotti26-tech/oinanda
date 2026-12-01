"""Extrato do custo da Meta: valor real da Meta, dividido pela origem (lembretes, campanhas, time); respostas grátis."""
import os, asyncio
os.environ.update(MONGO_URL='mock')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from fastapi.testclient import TestClient
import whatsapp
from core import db, now, uid
from main import app


def test_extrato(monkeypatch):
    async def fake_graph(method, path, token, payload=None, params=None):
        assert 'pricing_analytics' in params['fields']
        return {'currency': 'BRL', 'pricing_analytics': {'data': [{'data_points': [
            {'pricing_category': 'MARKETING', 'volume': 3, 'cost': 1.05}, {'pricing_category': 'UTILITY', 'volume': 2, 'cost': 0.08},
            {'pricing_category': 'SERVICE', 'volume': 40, 'cost': 0}]}]}}
    monkeypatch.setattr(whatsapp, 'graph', fake_graph)
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dona E', 'email': 'de@x.com', 'password': 'senha-forte-1', 'company': 'Loja E', 'segment': 'loja'})
        cid = c.get('/api/auth/me').json()['company']['id']
        sem = c.get('/api/meta/statement').json()
        assert sem['total'] == 0 and not sem['real']  # sem WhatsApp: nada cobrado, nada lido da Meta
        async def prep():
            await db.wa_numbers.insert_one({'company_id': cid, 'waba_id': 'W1', 'phone_number_id': 'P1', 'token_enc': whatsapp.encrypt('t')})
            await db.templates.insert_many([{'company_id': cid, 'name': 'promo', 'category': 'MARKETING'}, {'company_id': cid, 'name': 'lembrete', 'category': 'UTILITY'}])
            msgs = [('promo', 'Campanha · Natal', None)] * 2 + [('promo', 'Paulo', 'u1'), ('lembrete', 'Lembrete de horário', None), ('lembrete', 'Lembrete de horário', None)]
            for t, by, bid in msgs:
                await db.messages.insert_one({'id': uid(), 'company_id': cid, 'contact_id': 'x', 'dir': 'out', 'type': 'template', 'template': t, 'by': by, 'by_id': bid, 'at': now()})
            for _ in range(4): await db.messages.insert_one({'id': uid(), 'company_id': cid, 'contact_id': 'x', 'dir': 'out', 'type': 'text', 'at': now()})
        asyncio.run(prep())
        asyncio.run(db.meta_statements.delete_many({}))
        r = c.get('/api/meta/statement').json()
        assert r['real'] and r['total'] == 1.13 and r['free_replies'] == 4
        o = {x['id']: x for x in r['origins']}
        assert o['camp'] == {'id': 'camp', 'label': 'Campanhas', 'messages': 2, 'cost': 0.7}
        assert o['team']['cost'] == 0.35 and o['auto']['cost'] == 0.08 and o['auto']['messages'] == 2
        assert {x['id'] for x in r['categories']} == {'MARKETING', 'UTILITY'}
        assert c.get('/api/meta/statement?month=2026-13').status_code == 400
