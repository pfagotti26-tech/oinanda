"""Estoque: contagem, entrada por lote, baixa sozinha na venda (do lote que vence primeiro), devolução ao editar/cancelar e aviso no sino."""
import os
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from datetime import timedelta
from fastapi.testclient import TestClient
from core import db, now, uid
from main import app


def test_estoque_completo():
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dra Lia', 'email': 'lia@stk.com', 'password': 'senha-forte-1', 'company': 'Clínica Lia', 'segment': 'clinica'})
        cid = c.get('/api/auth/me').json()['company']['id']
        prot = c.post('/api/products', json={'name': 'Protetor FPS 50', 'kind': 'produto', 'price': 119}).json()['id']
        gel = c.post('/api/products', json={'name': 'Gel calmante', 'kind': 'produto', 'price': 89}).json()['id']
        svc = c.post('/api/products', json={'name': 'Peeling', 'kind': 'servico', 'price': 350}).json()['id']
        d = c.get('/api/stock').json()
        assert {r['name'] for r in d['rows']} == {'Protetor FPS 50', 'Gel calmante'} and not d['started']   # serviço fora
        assert all(r['group'] == 'new' for r in d['rows'])
        # serviço não tem estoque
        assert c.post(f'/api/stock/{svc}/in', json={'qty': 3}).status_code == 400
        # contagem inicial
        r = c.post('/api/stock/count', json={'items': [{'product_id': prot, 'qty': 4}, {'product_id': gel, 'qty': 0}]}); assert r.status_code == 200, r.text
        assert r.json()['changed'] == 2
        # entradas com validade: o lote que vence primeiro sai primeiro
        today = now()
        soon = f'{today.year:04d}-{today.month:02d}'
        assert c.post(f'/api/stock/{gel}/in', json={'qty': 8, 'exp': '2030-09', 'cost': 40}).status_code == 200
        assert c.post(f'/api/stock/{gel}/in', json={'qty': 3, 'exp': soon, 'cost': 42}).json()['qty'] == 11
        c.patch(f'/api/stock/{prot}', json={'min': 8, 'last_days': 45, 'size': '50 g'})
        d = {r['id']: r for r in c.get('/api/stock').json()['rows']}
        assert d[prot]['group'] == 'repor' and d[prot]['min'] == 8 and d[prot]['size'] == '50 g'
        assert d[gel]['group'] == 'vencendo' and d[gel]['soon'][0]['qty'] == 3
        # venda baixa sozinha, tirando do lote que vence primeiro
        ct = {'id': uid(), 'company_id': cid, 'name': 'Ana', 'wa_id': '5511999990000', 'created_at': now()}
        c.portal.call(lambda: db.contacts.insert_one(ct.copy()))
        s = c.post('/api/sales', json={'contact_id': ct['id'], 'move_won': False, 'items': [
            {'product_id': gel, 'name': 'Gel calmante', 'qty': 4, 'price': 89}, {'product_id': svc, 'name': 'Peeling', 'qty': 1, 'price': 350}]}).json()
        d = {r['id']: r for r in c.get('/api/stock').json()['rows']}
        assert d[gel]['qty'] == 7 and [x['exp'] for x in d[gel]['lots']] == ['2030-09'] and d[gel]['lots'][0]['qty'] == 7
        assert d[gel]['sold30'] == 4
        # editar a venda para 2: devolve 2
        c.put(f'/api/sales/{s["id"]}', json={'contact_id': ct['id'], 'items': [{'product_id': gel, 'name': 'Gel calmante', 'qty': 2, 'price': 89}]})
        assert {r['id']: r for r in c.get('/api/stock').json()['rows']}[gel]['qty'] == 9
        # vender mais do que tem: fica negativo e a próxima entrada paga primeiro
        s2 = c.post('/api/sales', json={'contact_id': ct['id'], 'move_won': False, 'items': [{'product_id': prot, 'name': 'Protetor FPS 50', 'qty': 6, 'price': 119}]}).json()
        assert {r['id']: r for r in c.get('/api/stock').json()['rows']}[prot]['qty'] == -2
        al = c.get('/api/alerts').json()['items']
        assert any(a['key'].startswith('stk:') and 'Protetor FPS 50 acabou' in a['title'] for a in al)
        assert c.post(f'/api/stock/{prot}/in', json={'qty': 12, 'exp': '2031-01', 'cost': 62}).json()['qty'] == 10
        # cancelar a venda devolve as 6
        c.post(f'/api/sales/{s2["id"]}/cancel', json={'reason': 'teste'})
        assert {r['id']: r for r in c.get('/api/stock').json()['rows']}[prot]['qty'] == 16
        assert not any(a['key'].startswith('stk:') for a in c.get('/api/alerts').json()['items'])
        # ajuste por perda
        assert c.post(f'/api/stock/{prot}/adjust', json={'qty': 15, 'reason': 'quebrou'}).json()['qty'] == 15
        moves = c.get(f'/api/stock/{prot}/moves').json()
        assert moves[0]['kind'] == 'adjust' and moves[0]['reason'] == 'quebrou'
        # apagar a venda (dono) devolve o que saiu
        c.delete(f'/api/sales/{s["id"]}')
        assert {r['id']: r for r in c.get('/api/stock').json()['rows']}[gel]['qty'] == 11
