"""Tarefas: criar, concluir, contar o que vence hoje, sugestão de retorno e lembrete."""
import os
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from datetime import timedelta
from fastapi.testclient import TestClient
from main import app
from core import db, now, uid
import tasks as T


def test_tarefas_e_sugestoes():
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Rita Souza', 'email': 'tf1@x.com', 'password': 'senha-forte-1', 'company': 'Studio R', 'segment': 'clinica'})
        me = c.get('/api/auth/me').json(); cid = me['company']['id']
        ju = {'id': uid(), 'company_id': cid, 'name': 'Júlia Ramos', 'phone': '5511900001234'}
        bo = {'id': uid(), 'company_id': cid, 'name': 'Bruno Teixeira', 'phone': '5511900005678'}
        c.portal.call(db.contacts.insert_many, [ju.copy(), bo.copy()])
        t0 = now()
        c.portal.call(db.messages.insert_many, [
            {'id': uid(), 'company_id': cid, 'contact_id': ju['id'], 'dir': 'out', 'text': 'Fica R$ 1.200 o pacote.', 'at': t0 - timedelta(hours=3)},
            {'id': uid(), 'company_id': cid, 'contact_id': ju['id'], 'dir': 'in', 'text': 'Hmm, vou pensar e te falo', 'at': t0 - timedelta(hours=2)},
            {'id': uid(), 'company_id': cid, 'contact_id': bo['id'], 'dir': 'in', 'text': 'Quanto custa?', 'at': t0 - timedelta(days=2)},
            {'id': uid(), 'company_id': cid, 'contact_id': bo['id'], 'dir': 'out', 'text': 'Sai por R$ 180.', 'at': t0 - timedelta(days=1, hours=2)}])
        sg = {s['contact_id']: s for s in c.get('/api/tasks/suggestions').json()}
        assert sg[ju['id']]['reason'] == 'pediu para pensar' and sg[bo['id']]['reason'] == 'não respondeu depois do preço'
        # pular some a sugestão
        c.post('/api/tasks/suggestions/skip', json={'contact_id': bo['id']})
        assert bo['id'] not in {s['contact_id'] for s in c.get('/api/tasks/suggestions').json()}
        # criar a partir da sugestão: some das sugestões e conta para hoje se vencer hoje
        r = c.post('/api/tasks', json={'title': 'Retornar Júlia', 'kind': 'retornar', 'contact_id': ju['id'], 'due_at': (t0 - timedelta(minutes=5)).isoformat(), 'source': 'nanda', 'reason': 'pediu para pensar'})
        assert r.status_code == 200, r.text; t = r.json()
        assert t['contact_name'] == 'Júlia Ramos' and t['owner_name'] == 'Rita Souza'
        assert c.get('/api/tasks/suggestions').json() == []
        assert c.get('/api/tasks/count').json()['due'] == 1
        assert [x['id'] for x in c.get('/api/tasks').json()] == [t['id']]
        assert c.get('/api/tasks/contacts', params={'q': 'brun'}).json()[0]['name'] == 'Bruno Teixeira'
        # lembrete: marca como avisada uma vez só
        c.portal.call(T.tick); c.portal.call(T.tick)
        x = c.portal.call(db.tasks.find_one, {'id': t['id']})
        assert x['reminded_at'] is not None
        # concluir
        assert c.put('/api/tasks/' + t['id'], json={'done': True}).json()['done_at']
        assert c.get('/api/tasks/count').json()['due'] == 0
        assert c.delete('/api/tasks/' + t['id']).json()['ok']
