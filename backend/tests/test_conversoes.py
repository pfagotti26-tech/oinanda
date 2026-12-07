import os, asyncio
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from fastapi.testclient import TestClient
from main import app, db
import conversions


def test_payload_sem_dado_pessoal():
    co = {'segment': 'clinica', 'team_size': '2-4', 'name': 'Clínica X', 'phone': '11999990000'}
    p = conversions.payload(co, {'ga': '1234567890.1765000000', 'lp': 'clinicas', 'source': 'google', 'campaign': 'teste'}, 'email')
    assert p['client_id'] == '1234567890.1765000000'
    ev = p['events'][0]
    assert ev['name'] == 'sign_up' and ev['params']['segmento'] == 'clinica' and ev['params']['utm_source'] == 'google'
    texto = str(p)
    assert 'Clínica X' not in texto and '11999990000' not in texto


def test_client_id_invalido_vira_aleatorio():
    assert conversions.client_id({'ga': 'xpto'}) != 'xpto'
    assert conversions.CID.match(conversions.client_id(None))


def test_sem_chave_nao_envia(monkeypatch):
    monkeypatch.delenv('GA_MP_SECRET', raising=False)
    assert asyncio.run(conversions.signup({'segment': 'outro'}, None)) is False


def test_cadastro_dispara_e_nao_guarda_ga(monkeypatch):
    chamadas = []
    async def fake(co, acq, method='email'): chamadas.append((co['id'], acq, method)); return True
    monkeypatch.setattr(conversions, 'signup', fake)
    with TestClient(app, base_url='https://testserver') as client:
      r = client.post('/api/auth/signup', json={'name': 'Ana Teste', 'email': 'ana-conv@exemplo.com', 'password': 'Senha-forte-123',
                                               'company': 'Loja Teste', 'segment': 'loja', 'acq': {'lp': 'lojas', 'ga': '1234567890.1765000000'}})
      assert r.status_code == 200, r.text
      import time; time.sleep(0.2)
      co = client.portal.call(db.companies.find_one, {'name': 'Loja Teste'})
    assert co['acq'] == {'lp': 'lojas'}  # o identificador do Analytics não é guardado
    assert chamadas and chamadas[0][1]['ga'] == '1234567890.1765000000' and chamadas[0][2] == 'email'
