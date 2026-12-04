import os
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from fastapi.testclient import TestClient
from main import app

def _client(): return TestClient(app, base_url='https://testserver')

def test_setup_status_skip_hide():
    import uuid
    c = _client()
    r = c.post('/api/auth/signup', json={'name': 'Ana Dona', 'email': f'a{uuid.uuid4().hex[:8]}@x.com', 'password': 'Senha-forte-123',
                                         'company': 'Studio X', 'segment': 'salao', 'phone': '11987654321'})
    assert r.status_code == 200, r.text
    s = c.get('/api/setup').json()
    # um trilho só: 4 passos (contar, testar, WhatsApp, oi de teste); o resto em "Deixar ainda melhor"
    assert [x['key'] for x in s['core']] == ['contar', 'testar', 'whatsapp', 'teste']
    assert s['total'] == 4 and s['done'] == 0 and not s['ready'] and all(x['can_skip'] for x in s['steps'])
    assert [x['n'] for x in s['stages']] == [1, 2] and s['cover']['total'] == 10 and s['cover']['known'] == 0
    s = c.post('/api/setup/skip', json={'key': 'teste'}).json()
    assert s['total'] == 3 and next(x for x in s['steps'] if x['key'] == 'teste')['skipped']
    s = c.post('/api/setup/skip', json={'key': 'teste', 'skip': False}).json()
    assert s['total'] == 4
    assert c.post('/api/setup/tested').status_code == 200 and {x['key']: x['done'] for x in c.get('/api/setup').json()['steps']}['testar']
    assert c.post('/api/setup/skip', json={'key': 'xx'}).status_code == 400
    c.put('/api/ai/settings', json={'about': 'Salão na Rua Augusta, 900. Corte R$ 90, pagamento no Pix ou cartão.', 'handoff': 'Reclamação', 'default_mode': 'auto'})
    s = c.get('/api/setup').json()
    d = {x['key']: x['done'] for x in s['steps']}
    assert not d['contar'] and d['regras'] and not d['whatsapp']  # contar só fica pronto com o horário
    assert s['cover']['known'] == 4 and 'Qual o horário de vocês?' in s['cover']['missing']  # preço, onde fica, pagamento e parcela (cartão não é parcela)
    c.post('/api/ai/quick', json={'items': [], 'hours_grid': [{'days': [1, 2, 3, 4, 5], 'from': '09:00', 'to': '20:00'}]})
    s = c.get('/api/setup').json()
    assert {x['key']: x['done'] for x in s['steps']}['contar']
    assert c.get('/api/agenda/settings').json()['hours']['5'] == [['09:00', '20:00']]  # o horário da Nanda vale para a agenda
    assert c.post('/api/setup/hide', json={'hidden': True}).json()['hidden']

def test_pronta_lembrete_e_funil():
    from datetime import timedelta
    from fastapi.testclient import TestClient
    from main import app
    import setup as S
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Lívia', 'email': 'pr1@x.com', 'password': 'senha-forte-1', 'company': 'Bella', 'segment': 'clinica'})
        d = c.get('/api/setup').json(); assert d['ready_seen'] is False and d['nudge'] is None
        c.post('/api/setup/skip', json={'key': 'testar'})
        assert c.get('/api/setup').json()['nudge'] is None  # acabou de pular: nada de lembrete
        co = c.get('/api/auth/me').json()['company']
        c.portal.call(S.db.companies.update_one, {'id': co['id']}, {'$set': {'setup_skip_at.testar': S.now() - timedelta(days=4)}})
        n = c.get('/api/setup').json()['nudge']; assert n['key'] == 'testar'
        c.post('/api/setup/nudge_off'); assert c.get('/api/setup').json()['nudge'] is None
        c.post('/api/setup/ready_seen'); assert c.get('/api/setup').json()['ready_seen'] is True
        f = c.portal.call(S.funnel, 30)
        r = {x['key']: x for x in f['steps']}; assert f['accounts'] >= 1 and r['testar']['skipped'] >= 1


def test_inicio_visto_e_rascunho_do_passo():
    from datetime import timedelta
    import setup as S
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Rita', 'email': 'rs1@x.com', 'password': 'senha-forte-1', 'company': 'Studio R', 'segment': 'clinica'})
        d = c.get('/api/setup').json(); assert d['home_seen'] is False and d['draft'] == {}
        c.post('/api/setup/home_seen'); assert c.get('/api/setup').json()['home_seen'] is True
        # conta antiga, de antes da marca existir, conta como já vista
        co = c.get('/api/auth/me').json()['company']
        c.portal.call(S.db.companies.update_one, {'id': co['id']}, {'$unset': {'setup_home_seen': ''}, '$set': {'created_at': S.now() - timedelta(hours=3)}})
        assert c.get('/api/setup').json()['home_seen'] is True
        # rascunho: guarda, volta no status, recusa passo desconhecido, some ao salvar
        tq = {'seg': 'clinica', 'step': 3, 'sel': ['Limpeza de pele'], 'items': {'Limpeza de pele': {'price': 180}}}
        assert c.put('/api/setup/draft', json={'key': 'contar', 'data': {'tq': tq, 'ds': ''}}).status_code == 200
        assert c.get('/api/setup').json()['draft']['contar']['tq']['step'] == 3
        assert c.put('/api/setup/draft', json={'key': 'xyz', 'data': {}}).status_code == 400
        r = c.post('/api/ai/describe/save', json={'about': 'Studio R', 'where': '', 'payment': 'Pix', 'hours_grid': [], 'items': [{'name': 'Limpeza de pele', 'price': 180}], 'rules': [], 'notes': []})
        assert r.status_code == 200, r.text
        assert c.get('/api/setup').json()['draft'] == {}
