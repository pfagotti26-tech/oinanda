import os, time
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif', AI_DEBOUNCE='0.05', ANTHROPIC_API_KEY='teste')
from fastapi.testclient import TestClient
import whatsapp, ai
from main import app
from test_ai import signed, wait
from inbox import bot_msg

sent = []
async def fake_graph(method, path, token, payload=None, params=None):
    if path.endswith('/messages'):
        sent.append(payload['text']['body']); return {'messages': [{'id': f'wamid.RB{len(sent)}'}]}
    if 'subscribed_apps' in path: return {'success': True}
    return {'display_phone_number': '+55 11 95555-1111', 'verified_name': 'Loja Robô'}

async def fake_llm(system, messages, max_tokens=500):
    return '{"reply": "Oi! Posso ajudar sim.", "handoff": false, "reason": ""}', {'input_tokens': 10, 'output_tokens': 5}

def inbound(text, mid):
    return {'entry': [{'changes': [{'field': 'messages', 'value': {'metadata': {'phone_number_id': '8880001113'},
        'contacts': [{'wa_id': '5511966665555', 'profile': {'name': 'Perfil Automático'}}],
        'messages': [{'from': '5511966665555', 'id': mid, 'timestamp': str(int(time.time())), 'type': 'text', 'text': {'body': text}}]}}]}]}

def test_frases_de_robo():
    assert bot_msg({'text': 'Conversa finalizada. Obrigado pela conversa! Se precisar de algo, é só mandar uma mensagem.'})
    assert bot_msg({'text': '🔗 Olá, tudo bem? Vi que você pediu a receita nos comentários, posso te enviar? É só apertar no botão escrito "EU QUERO"'})
    assert bot_msg({'text': 'Digite 1 para falar com vendas'})
    assert not bot_msg({'text': 'Oi, quanto custa a limpeza de pele?'})
    assert not bot_msg({'text': 'vi esse post https://instagram.com/p/abc e queria saber o preço'})
    assert not bot_msg({'text': 'oi'}, [{'text': 'oi'}])  # repetir um "oi" é coisa de gente
    assert bot_msg({'text': 'Confira nossas ofertas imperdíveis desta semana!'}, [{'text': 'Confira nossas ofertas imperdíveis desta semana!'}])

def test_nanda_nao_responde_robo(monkeypatch):
    monkeypatch.setattr(whatsapp, 'graph', fake_graph); monkeypatch.setattr(ai, 'llm', fake_llm)
    monkeypatch.setenv('AI_DEBOUNCE', '0.05'); monkeypatch.setenv('ANTHROPIC_API_KEY', 'teste')
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Bia Dona', 'email': 'bia@lojarobo.com', 'password': 'senha-forte-1', 'company': 'Loja Robô'})
        assert c.post('/api/wa/connect', json={'phone_number_id': '8880001113', 'waba_id': '5556667779', 'token': 'EAA' + 'y' * 30}).status_code == 200
        assert c.put('/api/ai/settings', json={'knowledge': 'Vendemos camisetas.', 'default_mode': 'auto'}).status_code == 200
        # pessoa de verdade: responde
        signed(c, inbound('Oi, vocês têm camiseta preta?', 'wamid.R1'))
        assert wait(lambda: len(sent) == 1)
        # robô de outro perfil: fica quieta, avisa o time uma vez e marca a conversa
        signed(c, inbound('Conversa finalizada. Obrigado pela conversa! Se precisar de algo, é só mandar uma mensagem.', 'wamid.R2'))
        time.sleep(0.5); assert len(sent) == 1
        conv = c.get('/api/conversations').json()[0]
        assert conv['auto_hold'] and conv['maybe_auto']
        notes = [m for m in c.get(f"/api/conversations/{conv['id']}").json()['messages'] if m['dir'] == 'sys' and 'automática' in m['text']]
        assert len(notes) == 1
        signed(c, inbound('Atendimento encerrado. Agradecemos o contato.', 'wamid.R3'))
        time.sleep(0.5); assert len(sent) == 1
        assert len([m for m in c.get(f"/api/conversations/{conv['id']}").json()['messages'] if m['dir'] == 'sys' and 'automática' in m['text']]) == 1
        # gente de novo: ela volta a responder e o aviso some
        signed(c, inbound('Ainda tem no tamanho M?', 'wamid.R4'))
        assert wait(lambda: len(sent) == 2)
        assert not c.get('/api/conversations').json()[0]['auto_hold']
        # o time disse que é uma pessoa: a trava não vale mais para esse contato
        assert c.patch(f"/api/contacts/{conv['id']}", json={'bot_ok': True}).status_code == 200
        signed(c, inbound('Conversa finalizada, pode me responder amanhã', 'wamid.R5'))
        assert wait(lambda: len(sent) == 3)
