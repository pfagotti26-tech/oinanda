import os
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from datetime import timedelta
from fastapi.testclient import TestClient
from core import db, now, uid
import push
from main import app

def conversa(c, cid, dono, nome, aberta=True, team_id=None):
    ct = {'id': uid(), 'company_id': cid, 'name': nome, 'wa_id': '55119' + uid()[:8], 'assigned_to': dono, 'team_id': team_id, 'created_at': now(),
          'last_in_at': now() - timedelta(minutes=5), 'resolved_at': None if aberta else now()}
    c.portal.call(lambda: db.contacts.insert_one(ct.copy()))
    return ct['id']

def dono_de(c, i): return c.portal.call(lambda: db.contacts.find_one({'id': i}, {'_id': 0}))

def test_carteira_fica_com_a_empresa():
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dona Rosa', 'email': 'rosa@ct.com', 'password': 'senha-forte-1', 'company': 'Loja Rosa', 'segment': 'outro'})
        me = c.get('/api/auth/me').json(); cid = me['company']['id']
        c.portal.call(lambda: db.companies.update_one({'id': cid}, {'$set': {'plan': 'equipe', 'billing': {'status': 'active', 'plan': 'equipe', 'paid_until': now().replace(year=now().year + 1)}}}))
        ana = c.post('/api/team', json={'name': 'Ana Vendas', 'email': 'ana@ct.com', 'role': 'agent'}).json()['member']
        bruno = c.post('/api/team', json={'name': 'Bruno Vendas', 'email': 'bruno@ct.com', 'role': 'agent'}).json()['member']
        leo = c.post('/api/team', json={'name': 'Léo Vendas', 'email': 'leo@ct.com', 'role': 'agent'}).json()['member']
        c.post('/api/teams', json={'name': 'Vendas', 'member_ids': [ana['id'], bruno['id'], leo['id']]})
        do_leo = [conversa(c, cid, leo['id'], f'Cliente {i}') for i in range(5)]
        fechada = conversa(c, cid, leo['id'], 'Antiga', aberta=False)
        conversa(c, cid, ana['id'], 'Da Ana')

        eq = {m['id']: m for m in c.get('/api/team').json()}
        assert eq[leo['id']]['wallet']['open'] == 5 and eq[leo['id']]['wallet']['total'] == 6

        w = c.get(f'/api/team/{leo["id"]}/wallet').json()
        assert w['open'] == 5 and {p['name'] for p in w['pool']} == {'Ana Vendas', 'Bruno Vendas'}

        # Léo saiu: distribui as abertas e desativa no mesmo passo
        r = c.post(f'/api/team/{leo["id"]}/reassign', json={'mode': 'spread', 'deactivate': True}).json()
        assert r['moved'] == 5
        n = {g['name']: g['n'] for g in r['to']}
        assert n == {'Bruno Vendas': 3, 'Ana Vendas': 2}  # equilibra: Ana já tinha 1 aberta
        assert all(dono_de(c, i)['assigned_to'] in (ana['id'], bruno['id']) for i in do_leo)
        assert dono_de(c, fechada)['assigned_to'] == leo['id']  # só as abertas, por padrão
        assert c.portal.call(lambda: db.users.find_one({'id': leo['id']}, {'_id': 0}))['active'] is False
        notas = c.portal.call(lambda: db.messages.find({'contact_id': do_leo[0], 'type': 'note'}, {'_id': 0}).to_list(10))
        assert any('Léo saiu da equipe' in m['text'] for m in notas)

        # cliente antigo do Léo volta a escrever: não fica sem ninguém
        c.portal.call(lambda: push.on_inbound(cid, fechada, 'oi, voltei'))
        assert dono_de(c, fechada)['assigned_to'] is None
        assert any('não está mais no time' in m['text'] for m in c.portal.call(lambda: db.messages.find({'contact_id': fechada}, {'_id': 0}).to_list(10)))

def test_ferias_e_volta():
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dona Rosa', 'email': 'rosa@fv.com', 'password': 'senha-forte-1', 'company': 'Loja Rosa', 'segment': 'outro'})
        me = c.get('/api/auth/me').json(); cid = me['company']['id']
        c.portal.call(lambda: db.companies.update_one({'id': cid}, {'$set': {'plan': 'equipe', 'billing': {'status': 'active', 'plan': 'equipe', 'paid_until': now().replace(year=now().year + 1)}}}))
        ana = c.post('/api/team', json={'name': 'Ana Vendas', 'email': 'ana@fv.com', 'role': 'agent'}).json()['member']
        leo = c.post('/api/team', json={'name': 'Léo Vendas', 'email': 'leo@fv.com', 'role': 'agent'}).json()['member']
        ids = [conversa(c, cid, leo['id'], f'C{i}') for i in range(3)]
        r = c.post(f'/api/team/{leo["id"]}/reassign', json={'mode': 'user', 'to_user_id': ana['id'], 'temporary': True}).json()
        assert r['moved'] == 3 and all(dono_de(c, i)['assigned_to'] == ana['id'] for i in ids)
        assert c.get('/api/team').json()[-1]['wallet']['lent'] == 3
        # não pode passar para quem está saindo
        assert c.post(f'/api/team/{leo["id"]}/reassign', json={'mode': 'user', 'to_user_id': leo['id']}).status_code == 404
        # devolver
        assert c.post(f'/api/team/{leo["id"]}/giveback').json()['returned'] == 3
        assert all(dono_de(c, i)['assigned_to'] == leo['id'] and not dono_de(c, i).get('back_to') for i in ids)
        # desativar e reativar devolve o que estava emprestado
        c.post(f'/api/team/{leo["id"]}/reassign', json={'mode': 'queue', 'temporary': True, 'deactivate': True})
        assert all(dono_de(c, i)['assigned_to'] is None for i in ids)
        c.patch(f'/api/team/{leo["id"]}', json={'active': True})
        assert all(dono_de(c, i)['assigned_to'] == leo['id'] for i in ids)
        # dono não pode ser desativado por aqui
        assert c.post(f'/api/team/{me["user"]["id"]}/reassign', json={'deactivate': True}).status_code == 400
