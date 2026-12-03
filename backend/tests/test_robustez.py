import os
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from fastapi.testclient import TestClient
from core import db, uid
from main import app

def test_conexao_pela_metade_e_agenda_incompleta_nao_quebram():
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dona Teste', 'email': 'rob@x.com', 'password': 'senha-forte-1', 'company': 'Robusta', 'segment': 'clinica'})
        cid = c.get('/api/auth/me').json()['company']['id']
        # número gravado sem a conta da Meta: criar modelo avisa, não dá erro 500
        c.portal.call(lambda: db.wa_numbers.insert_one({'company_id': cid, 'phone_number_id': 'PN' + uid()[:6], 'status': 'connected'}))
        a = c.get('/api/automations').json()
        it = (a.get('items') or [{}])[0] if isinstance(a, dict) else {}
        if it.get('id'):
            r = c.post(f'/api/automations/{it["id"]}/template', json={})
            assert r.status_code in (400, 422)
        # agenda gravada pela metade: a tela completa com o padrão
        c.portal.call(lambda: db.agenda_settings.insert_one({'company_id': cid, 'pros': [{'id': 'p1', 'name': 'Fê'}]}))
        s = c.get('/api/agenda/settings').json()
        assert s['services'] and s['hours'] and s['pros'][0]['name'] == 'Fê'

def test_cadastro_guarda_de_onde_veio():
    with TestClient(app, base_url='https://testserver') as c:
        r = c.post('/api/auth/signup', json={'name': 'Dona Utm', 'email': 'utm@x.com', 'password': 'senha-forte-1', 'company': 'Veio do Anúncio', 'segment': 'clinica',
                                              'acq': {'source': 'facebook', 'medium': 'cpc', 'campaign': 'lp-clinicas-dez', 'lp': 'clinicas'}})
        assert r.status_code == 200
        co = c.portal.call(lambda: db.companies.find_one({'name': 'Veio do Anúncio'}, {'_id': 0}))
        assert co['acq'] == {'source': 'facebook', 'medium': 'cpc', 'campaign': 'lp-clinicas-dez', 'lp': 'clinicas'}
        c.cookies.clear()
        r = c.post('/api/auth/signup', json={'name': 'Sem Utm', 'email': 'sutm@x.com', 'password': 'senha-forte-1', 'company': 'Direto', 'segment': 'loja'})
        assert r.status_code == 200
        assert 'acq' not in c.portal.call(lambda: db.companies.find_one({'name': 'Direto'}, {'_id': 0}))

def test_resposta_da_nanda_nao_vaza_marcacao_interna():
    import ai
    assert ai.clean_reply('Qual horário fica melhor? <reasoning_effort>1</reasoning_effort> Perfeito! Segue a lista') == 'Qual horário fica melhor?'
    assert ai.clean_reply('Custa R$ 5 e o prazo é < 10 dias') == 'Custa R$ 5 e o prazo é < 10 dias'
