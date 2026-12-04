import os
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from fastapi.testclient import TestClient
import whatsapp, ai
from main import app
from tests.test_origins import inbound

def test_dono_exclui_venda_de_vez(monkeypatch):
    async def fake_graph(method, path, token, payload=None, params=None):
        if path.endswith('/messages'): return {'messages': [{'id': 'o1'}]}
        return {'success': True, 'display_phone_number': '+55 11 97575-4765'}
    monkeypatch.setattr(whatsapp, 'graph', fake_graph)
    async def no_ai(*a, **k): return None
    monkeypatch.setattr(ai, 'maybe_reply', no_ai, raising=False)
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dona X', 'email': 'dx@x.com', 'password': 'senha-forte-1', 'company': 'Loja X', 'segment': 'outro'})
        c.post('/api/wa/connect', json={'phone_number_id': '6660011', 'waba_id': '6660012', 'token': 'EAA' + 'q' * 30})
        inbound(c, '5511900004001', 'Cliente Um', 'Oi!')
        from core import db
        me = c.get('/api/auth/me').json()
        cid = next(x['id'] for x in c.get('/api/conversations').json() if x['name'] == 'Cliente Um')
        a = c.post('/api/sales', json={'contact_id': cid, 'items': [{'name': 'Plano', 'price': 300}]}).json()
        b = c.post('/api/sales', json={'contact_id': cid, 'items': [{'name': 'Extra', 'price': 50}]}).json()
        assert c.get('/api/funnel/summary').json()['won_value'] == 350
        # gestor não exclui
        async def papel(r): await db.users.update_one({'id': me['user']['id']}, {'$set': {'role': r}})
        c.portal.call(papel, 'manager')
        assert c.delete(f'/api/sales/{a["id"]}').status_code == 403
        c.portal.call(papel, 'owner')
        # dono exclui: some da lista e dos números, e a outra venda continua
        assert c.delete(f'/api/sales/{a["id"]}').json() == {'ok': True}
        assert [x['id'] for x in c.get(f'/api/contacts/{cid}/sales').json()] == [b['id']]
        assert c.get('/api/funnel/summary').json()['won_value'] == 50
        assert c.delete(f'/api/sales/{a["id"]}').status_code == 404
        # venda cancelada também pode ser excluída
        c.post(f'/api/sales/{b["id"]}/cancel', json={'reason': 'teste'})
        assert c.delete(f'/api/sales/{b["id"]}').json() == {'ok': True}
        assert c.get(f'/api/contacts/{cid}/sales').json() == []

def test_cliente_de_balcao_sem_whatsapp(monkeypatch):
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dona Y', 'email': 'dy@x.com', 'password': 'senha-forte-1', 'company': 'Loja Y', 'segment': 'outro'})
        a = c.post('/api/contacts', json={'name': 'Balcão Um', 'phone': ''})
        assert a.status_code == 200 and 'wa_id' not in a.json()
        b = c.post('/api/contacts', json={'name': 'Balcão Dois'})  # dois sem número não brigam entre si
        assert b.status_code == 200
        assert c.post('/api/contacts', json={'name': 'Curto', 'phone': '123'}).status_code == 400
        assert c.post('/api/contacts', json={'name': 'Com Zap', 'phone': '11 90000-5001'}).status_code == 200
        assert c.post('/api/contacts', json={'name': 'Repetido', 'phone': '11 90000-5001'}).status_code == 409
        s = c.post('/api/sales', json={'contact_id': a.json()['id'], 'items': [{'name': 'Avulso', 'price': 80}]})
        assert s.status_code == 200 and s.json()['total'] == 80
        assert [x['id'] for x in c.get(f"/api/contacts/{a.json()['id']}/sales").json()] == [s.json()['id']]
        assert any(x['name'] == 'Balcão Um' for x in c.get('/api/conversations?filter=all').json())  # a ficha abre sem quebrar
