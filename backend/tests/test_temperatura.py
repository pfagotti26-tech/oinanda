"""Temperatura do cliente: regras dão a base, a Nanda ajusta, horário marcado é fato e quem some esfria."""
import os
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from datetime import timedelta
import temperature as T
from core import now

def test_regras():
    assert T.from_texts(['oi']) == (None, '')
    assert T.from_texts(['oi', 'quanto custa a limpeza de pele?']) == ('morno', 'perguntou o preço')
    assert T.from_texts(['oi', 'tem horário amanhã?'])[0] == 'quente' and 'tem pressa' in T.from_texts(['oi', 'tem horário amanhã?'])[1]
    assert T.from_texts(['quanto é?', 'aceita pix?']) == ('quente', 'perguntou como pagar')
    assert T.from_texts(['quanto é?', 'hmm tá caro']) == ('morno', 'achou caro')
    assert T.from_texts(['quanto é?', 'não tenho interesse, obrigado']) == ('frio', 'disse que não quer')
    assert T.from_texts(['oi'], booked=True) == ('quente', 'tem horário marcado')
    assert T.from_texts(['quanto custa?'], bought=True) == (None, '')  # cliente: só quente conta
    assert T.from_texts(['quero agendar de novo'], bought=True)[0] == 'quente'

def test_cliente_perde_a_etiqueta():
    assert T.effective({'temp': 'morno', 'temp_why': 'perguntou o preço', 'sales_count': 1}) == (None, '')
    assert T.effective({'temp': 'quente', 'temp_why': 'quer marcar ou fechar', 'sales_count': 2, 'last_dir': 'in'})[0] == 'quente'

def test_esfria_quem_sumiu():
    c = {'temp': 'quente', 'temp_why': 'pediu horário', 'last_dir': 'out', 'last_in_at': now() - timedelta(days=3)}
    assert T.effective(c) == ('morno', 'sem responder há 3 dias')
    c['last_in_at'] = now() - timedelta(hours=2); assert T.effective(c) == ('quente', 'pediu horário')
    assert T.effective({'temp': 'quente', 'temp_why': 'tem horário marcado', 'last_dir': 'out', 'last_in_at': now() - timedelta(days=5)})[0] == 'quente'

def test_nanda_le_a_conversa():
    import ai
    d = ai.parse('{"reply": "Oi!", "interesse": "quente", "interesse_motivo": "quer marcar sábado"}')
    assert d['interesse'] == 'quente' and d['interesse_motivo'] == 'quer marcar sábado'
    assert ai.parse('{"reply": "Oi!", "interesse": "fervendo"}')['interesse'] is None

def test_lista_e_filtro():
    from fastapi.testclient import TestClient
    from main import app
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Lívia', 'email': 'tp1@x.com', 'password': 'senha-forte-1', 'company': 'Bella', 'segment': 'clinica'})
        co = c.get('/api/auth/me').json()['company']
        from core import db
        c.portal.call(db.contacts.insert_one, {'id': 'k1', 'company_id': co['id'], 'name': 'Júlia', 'wa_id': '5511900000001', 'last_at': now(), 'last_dir': 'in', 'last_in_at': now(), 'temp': 'quente', 'temp_why': 'pediu horário'})
        c.portal.call(db.contacts.insert_one, {'id': 'k2', 'company_id': co['id'], 'name': 'Rui', 'wa_id': '5511900000002', 'last_at': now(), 'last_dir': 'in', 'last_in_at': now(), 'temp': 'morno', 'temp_why': 'perguntou o preço'})
        rows = c.get('/api/conversations').json()
        r = {x['id']: x for x in (rows if isinstance(rows, list) else rows.get('items', rows.get('rows', [])))}
        assert r['k1']['temp'] == 'quente' and r['k1']['temp_why'] == 'pediu horário'
        hot = c.get('/api/conversations?sit=hot').json(); hot = hot if isinstance(hot, list) else hot.get('items', hot.get('rows', []))
        assert [x['id'] for x in hot] == ['k1']
        assert 'hot_waiting' in c.get('/api/home/pulse').json()
