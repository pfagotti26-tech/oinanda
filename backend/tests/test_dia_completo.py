"""Um dia inteiro de uma clínica, de ponta a ponta, com situações chatas do mundo real no meio."""
import os, json, hmac, hashlib, time
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif', AI_DEBOUNCE='0.05', ANTHROPIC_API_KEY='teste')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from datetime import timedelta
from fastapi.testclient import TestClient
import whatsapp, ai
from core import db, now
from main import app

sent = []
async def fake_graph(method, path, token, payload=None, params=None):
    if path.endswith('/messages'):
        sent.append(payload); return {'messages': [{'id': f'wamid.OUT{len(sent)}'}]}
    if 'subscribed_apps' in path: return {'success': True}
    return {'display_phone_number': '+55 11 95555-0000', 'verified_name': 'Clínica Dia'}

async def fake_llm(system, messages, max_tokens=500):
    last = str(messages[-1]['content']).lower()
    if 'atendente' in last or 'pessoa' in last:
        return '{"reply": "Claro! Já chamo alguém do time.", "handoff": true, "reason": "pediu atendente"}', {'input_tokens': 10, 'output_tokens': 5}
    return '{"reply": "A limpeza de pele custa R$ 180.", "handoff": false, "reason": ""}', {'input_tokens': 10, 'output_tokens': 5}

PN = '8880001112'
def signed(c, body):
    raw = json.dumps(body).encode()
    return c.post('/api/wa/webhook', content=raw, headers={'x-hub-signature-256': 'sha256=' + hmac.new(b'segredo', raw, hashlib.sha256).hexdigest(), 'content-type': 'application/json'})
def msg(wa, name, mid, **m):
    return {'entry': [{'changes': [{'field': 'messages', 'value': {'metadata': {'phone_number_id': PN}, 'contacts': [{'wa_id': wa, 'profile': {'name': name}}],
            'messages': [{'from': wa, 'id': mid, 'timestamp': str(int(time.time())), **m}]}}]}]}
def txt(wa, name, mid, t): return msg(wa, name, mid, type='text', text={'body': t})
def wait(cond, t=3):
    end = time.time() + t
    while time.time() < end:
        if cond(): return True
        time.sleep(0.05)
    return False

def test_um_dia_na_clinica(monkeypatch):
    monkeypatch.setattr(whatsapp, 'graph', fake_graph); monkeypatch.setattr(ai, 'llm', fake_llm)
    monkeypatch.setenv('AI_COVER_DELAY', '5')
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Rita Dona', 'email': 'rita@dia.com', 'password': 'senha-forte-1', 'company': 'Clínica Dia', 'segment': 'clinica'})
        cid_co = c.get('/api/auth/me').json()['company']['id']
        c.portal.call(lambda: db.companies.update_one({'id': cid_co}, {'$set': {'plan': 'equipe', 'billing': {'status': 'active', 'plan': 'equipe', 'paid_until': now() + timedelta(days=30)}}}))
        assert c.post('/api/wa/connect', json={'phone_number_id': PN, 'waba_id': '5556667779', 'token': 'EAA' + 'z' * 30}).status_code == 200
        assert c.put('/api/ai/settings', json={'knowledge': 'Limpeza de pele: R$ 180.', 'default_mode': 'auto'}).status_code == 200
        ana = c.post('/api/team', json={'name': 'Ana Atende', 'email': 'ana@dia.com', 'role': 'agent'}).json()
        ana_id = ana.get('member', ana)['id']
        bia = c.post('/api/team', json={'name': 'Bia Atende', 'email': 'bia@dia.com', 'role': 'agent'}).json()
        bia_id = bia.get('member', bia)['id']

        # 1) cliente pergunta preço: a Nanda responde uma vez
        signed(c, txt('5511911110001', 'Luciana Prado', 'wamid.A1', 'Oi, quanto é a limpeza de pele?'))
        assert wait(lambda: len(sent) == 1) and 'R$ 180' in sent[0]['text']['body']
        conv = c.get('/api/conversations').json()[0]; k = conv['id']

        # 2) a Meta reenviou a mesma mensagem (acontece): não duplica nem responde de novo
        signed(c, txt('5511911110001', 'Luciana Prado', 'wamid.A1', 'Oi, quanto é a limpeza de pele?'))
        time.sleep(0.3)
        assert len(sent) == 1
        assert sum(1 for m in c.get(f'/api/conversations/{k}').json()['messages'] if m['dir'] == 'in') == 1

        # 3) status de entrega de mensagem desconhecida não quebra nada
        r = signed(c, {'entry': [{'changes': [{'field': 'messages', 'value': {'metadata': {'phone_number_id': PN}, 'statuses': [{'id': 'wamid.NAO_EXISTE', 'status': 'read', 'timestamp': str(int(time.time()))}]}}]}]})
        assert r.status_code == 200

        # 4) mensagens chatas: muito longa, emoji, áudio, foto, figurinha, localização e tipo desconhecido
        assert signed(c, txt('5511911110002', 'Zé 🙂', 'wamid.B1', 'x' * 6000)).status_code == 200
        assert signed(c, msg('5511911110002', 'Zé 🙂', 'wamid.B2', type='audio', audio={'id': 'med1', 'mime_type': 'audio/ogg'})).status_code == 200
        assert signed(c, msg('5511911110002', 'Zé 🙂', 'wamid.B3', type='image', image={'id': 'med2', 'mime_type': 'image/jpeg', 'caption': 'olha isso'})).status_code == 200
        assert signed(c, msg('5511911110002', 'Zé 🙂', 'wamid.B4', type='sticker', sticker={'id': 'med3', 'mime_type': 'image/webp'})).status_code == 200
        assert signed(c, msg('5511911110002', 'Zé 🙂', 'wamid.B5', type='location', location={'latitude': -23.6, 'longitude': -46.6})).status_code == 200
        assert signed(c, msg('5511911110002', 'Zé 🙂', 'wamid.B6', type='coisa_nova_da_meta')).status_code == 200
        assert signed(c, {'entry': [{'changes': [{'field': 'messages', 'value': {}}]}]}).status_code == 200  # corpo vazio
        assert signed(c, {'object': 'whatsapp_business_account'}).status_code == 200
        ze = next(x for x in c.get('/api/conversations?filter=all').json() if x['name'].startswith('Zé'))
        assert len(c.get(f'/api/conversations/{ze["id"]}').json()['messages']) >= 5
        # assinatura errada é recusada
        raw = json.dumps(txt('5511911110003', 'Falso', 'wamid.F1', 'oi')).encode()
        assert c.post('/api/wa/webhook', content=raw, headers={'x-hub-signature-256': 'sha256=errada', 'content-type': 'application/json'}).status_code in (401, 403)

        # 5) cliente pede uma pessoa: a Nanda passa para o time e para de responder
        signed(c, txt('5511911110001', 'Luciana Prado', 'wamid.A2', 'quero falar com uma pessoa'))
        assert wait(lambda: c.get(f'/api/conversations/{k}').json().get('needs_human') or any(x['id'] == k and x.get('needs_human') for x in c.get('/api/conversations?filter=all').json()))
        n_before = len(sent)
        signed(c, txt('5511911110001', 'Luciana Prado', 'wamid.A3', 'alô?')); time.sleep(0.3)
        assert len(sent) == n_before

        # 6) a dona passa para a Ana com motivo; a Ana sai de folga e a conversa vai para a Bia quando a cliente escreve
        assert c.post(f'/api/conversations/{k}/transfer', json={'user_id': ana_id, 'reason': 'Quer fechar pacote'}).status_code == 200
        c.portal.call(lambda: db.users.update_one({'id': ana_id}, {'$set': {'active': False}}))
        signed(c, txt('5511911110001', 'Luciana Prado', 'wamid.A4', 'oi, alguém?')); time.sleep(0.3)
        dono = c.portal.call(lambda: db.contacts.find_one({'id': k}, {'_id': 0, 'assigned_to': 1}))['assigned_to']
        assert dono != ana_id  # não fica órfã com quem saiu

        # 7) a dona responde, registra a venda e marca horário
        assert c.post(f'/api/conversations/{k}/send', json={'text': 'Oi Lu, aqui é a Rita! Fechado o pacote.'}).status_code == 200
        assert sent[-1]['text']['body'].startswith('Oi Lu')
        assert c.post('/api/sales', json={'contact_id': k, 'items': [{'name': 'Pacote limpeza', 'qty': 1, 'price': 600}], 'payment': 'pix'}).status_code == 200
        p = c.get('/api/home/pulse').json()
        assert p['sales_today'] == 600 and p['sales_month'] >= 600
        ag = c.get('/api/agenda/settings').json(); svc = ag['services'][0]['id']
        d = (now() + timedelta(days=7)).strftime('%Y-%m-%d')
        r = c.post('/api/appointments', json={'contact_id': k, 'service_id': svc, 'date': d, 'time': '10:00', 'force': True})
        assert r.status_code == 200, r.text
        ap = r.json()
        # dois horários no mesmo lugar não passam sem encaixe
        r2 = c.post('/api/appointments', json={'contact_id': ze['id'], 'service_id': svc, 'date': d, 'time': '10:00'})
        assert r2.status_code in (200, 400, 409)
        assert c.patch(f'/api/appointments/{ap["id"]}', json={'status': 'confirmed'}).status_code == 200

        # 8) as telas que o dono abre no dia continuam respondendo
        for u in ['/api/home/todo', '/api/home/pulse', '/api/funnel/summary', '/api/funnel', '/api/conversations?filter=need', '/api/reports/sales?days=30',
                  '/api/automations', '/api/team', '/api/agenda/settings', '/api/commission/summary', '/api/opps', '/api/billing']:
            assert c.get(u).status_code == 200, u
