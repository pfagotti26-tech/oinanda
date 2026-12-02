"""Empresa sem verificação na Meta: aviso calmo (não é bloqueio), ficha pelo CNPJ e acompanhamento."""
import os
os.environ.update(MONGO_URL='mock')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from fastapi.testclient import TestClient
import wahealth, metacost
from main import app


def test_problema_de_verificacao_e_calmo():
    k, title, detail = wahealth.problem_of('CONNECTED', 'GREEN', 'LIMITED', ['Business is not verified'])
    assert k == 'unverified' and '250' in detail and 'normalmente' in detail
    assert wahealth.problem_of('CONNECTED', 'GREEN', 'LIMITED', ['Something else'])[0] == 'limited'


def test_cnpj_valido():
    assert metacost.cnpj_ok('40864395000195') and not metacost.cnpj_ok('40864395000194') and not metacost.cnpj_ok('11111111111111')


def test_ficha_pelo_cnpj(monkeypatch):
    import httpx
    class R:
        status_code = 200
        def json(self): return {'razao_social': 'FAGOTTI MARKETING DIRETO LTDA', 'nome_fantasia': '', 'descricao_situacao_cadastral': 'ATIVA',
                                'descricao_tipo_de_logradouro': 'AVENIDA', 'logradouro': 'BEM-TE-VI', 'numero': '333', 'complemento': 'SALA 91',
                                'bairro': 'INDIANOPOLIS', 'municipio': 'SAO PAULO', 'uf': 'SP', 'cep': '04524030', 'ddd_telefone_1': '1199999999'}
    calls = []
    class C:
        def __init__(self, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def get(self, url): calls.append(url); return R()
    monkeypatch.setattr(httpx, 'AsyncClient', C)
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dona V', 'email': 'dv@x.com', 'password': 'senha-forte-1', 'company': 'Loja V', 'segment': 'loja'})
        assert c.get('/api/meta/verificacao').json()['status'] == 'todo'
        assert c.get('/api/meta/cnpj/40864395000194').status_code == 400
        d = c.get('/api/meta/cnpj/40864395000195').json()
        assert d['razao'] == 'FAGOTTI MARKETING DIRETO LTDA' and d['endereco'] == 'AVENIDA BEM-TE-VI, 333, SALA 91, INDIANOPOLIS' and d['uf'] == 'SP'
        c.get('/api/meta/cnpj/40864395000195'); assert len(calls) == 1  # segunda vez vem do cache
        v = c.post('/api/meta/verificacao', json={'status': 'sent'}).json()
        assert v['status'] == 'sent' and v['cnpj'] == '40864395000195' and v['sent_at']
