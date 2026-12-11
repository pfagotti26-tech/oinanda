"""Kits de cuidados pós: montar o kit do serviço, enviar ao concluir, a paciente responde pelo botão e a recepção vende (baixa no estoque)."""
import os
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from datetime import timedelta
from fastapi.testclient import TestClient
from core import db, now, uid
from main import app
import wachoice, whatsapp


def test_kit_fluxo(monkeypatch):
    sent = []
    async def fake_choices(company_id, contact, body, by, buttons=None, rows=None, list_label=''):
        sent.append(('btn', body, buttons))
    async def fake_deliver(company_id, contact, text, by_id, by_name, assign_to=None):
        sent.append(('txt', text, None))
    monkeypatch.setattr(wachoice, 'send_choices', fake_choices)
    monkeypatch.setattr(whatsapp, 'deliver', fake_deliver)
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dra Lia', 'email': 'lia@kit.com', 'password': 'senha-forte-1', 'company': 'Clínica Lia', 'segment': 'clinica'})
        cid = c.get('/api/auth/me').json()['company']['id']
        c.put('/api/agenda/settings', json={'services': [{'id': 'laser', 'name': 'Laser fracionado', 'duration': 60, 'capacity': 1, 'price': 900}]})
        gel = c.post('/api/products', json={'name': 'Gel calmante', 'kind': 'produto', 'price': 89}).json()['id']
        fps = c.post('/api/products', json={'name': 'Protetor FPS 50', 'kind': 'produto', 'price': 119}).json()['id']
        agua = c.post('/api/products', json={'name': 'Água termal', 'kind': 'produto', 'price': 69}).json()['id']
        botox = c.post('/api/products', json={'name': 'Toxina', 'kind': 'servico', 'price': 1}).json()['id']
        c.post('/api/stock/count', json={'items': [{'product_id': gel, 'qty': 10}, {'product_id': fps, 'qty': 10}]})
        # serviço não entra no kit
        assert c.put('/api/kits/laser', json={'items': [{'product_id': botox}]}).status_code == 400
        r = c.put('/api/kits/laser', json={'items': [{'product_id': gel, 'how': '2x ao dia por 7 dias'}, {'product_id': fps, 'how': 'Reaplicar a cada 3 horas'},
                                                    {'product_id': agua, 'required': False}], 'discount_pct': 10})
        assert r.status_code == 200, r.text
        k = r.json(); assert k['full'] == 277 and k['full_price'] == 249.3 and k['required_price'] == 208
        d = c.get('/api/kits').json(); assert d['services'][0]['kit']['items'][0]['name'] == 'Gel calmante'
        ct = {'id': uid(), 'company_id': cid, 'name': 'Mariana Alves', 'wa_id': '5511988887777', 'created_at': now(), 'channel': 'whatsapp', 'last_in_at': now()}
        c.portal.call(lambda: db.contacts.insert_one(ct.copy()))
        ap = {'id': uid(), 'company_id': cid, 'contact_id': ct['id'], 'contact_name': 'Mariana Alves', 'service_id': 'laser', 'service_name': 'Laser fracionado',
              'pro_name': 'Dra. Marina', 'status': 'in_service', 'start': now() - timedelta(hours=1), 'end': now(), 'created_at': now()}
        c.portal.call(lambda: db.appointments.insert_one(ap.copy()))
        # concluir: sai sozinho com os obrigatórios
        r = c.patch(f'/api/appointments/{ap["id"]}', json={'status': 'done'}); assert r.status_code == 200, r.text
        assert r.json()['care']['status'] == 'sent'
        kind, body, btns = sent[-1]
        assert kind == 'btn' and 'Mariana, seus cuidados pós laser fracionado' in body and '2x ao dia por 7 dias' in body and 'Água termal' not in body and 'R$ 208' in body
        assert [t for _, t in btns] == ['Retiro na recepção', 'Entrega em casa', 'Agora não']
        o = c.get('/api/care/orders').json(); assert len(o) == 1 and o[0]['label'] == 'Ainda não respondeu'
        # paciente toca em Entrega, manda o endereço
        fresh = c.portal.call(lambda: db.contacts.find_one({'id': ct['id']}, {'_id': 0}))
        assert c.portal.call(wachoice.on_choice, cid, fresh, btns[1][0])
        assert 'endereço' in sent[-1][1]
        assert c.portal.call(wachoice.on_text, cid, fresh, 'Rua das Flores, 80, ap 12, Batel') == 'resched'
        o = c.get('/api/care/orders').json()[0]; assert o['status'] == 'delivery' and o['address'].startswith('Rua das Flores')
        # recepção registra a venda: baixa no estoque e o pedido sai da lista
        s = c.post('/api/sales', json={'contact_id': ct['id'], 'move_won': False, 'care_id': o['id'],
                                       'items': [{'product_id': i['product_id'], 'name': i['name'], 'qty': 1, 'price': i['price']} for i in o['items']]})
        assert s.status_code == 200, s.text
        assert c.get('/api/care/orders').json() == []
        st = {r['id']: r for r in c.get('/api/stock').json()['rows']}
        assert st[gel]['qty'] == 9 and st[fps]['qty'] == 9
        # com conferência: concluir não envia; a profissional escolhe o kit completo (com desconto)
        c.put('/api/kits/laser', json={'items': [{'product_id': gel}, {'product_id': fps}, {'product_id': agua, 'required': False}], 'discount_pct': 10, 'review': True})
        ap2 = {**ap, 'id': uid(), 'status': 'in_service'}
        c.portal.call(lambda: db.appointments.insert_one(ap2.copy()))
        n = len(sent)
        assert 'care' not in c.patch(f'/api/appointments/{ap2["id"]}', json={'status': 'done'}).json() and len(sent) == n
        assert c.get(f'/api/kits/appointment/{ap2["id"]}').json()['kit']['review'] is True
        r = c.post(f'/api/appointments/{ap2["id"]}/care', json={'product_ids': [gel, fps, agua], 'note': 'Nada de sol direto essa semana.'})
        assert r.status_code == 200 and r.json()['total'] == 249.3 and r.json()['full_kit']
        assert 'Recado dela: Nada de sol direto' in sent[-1][1]
        # botão do modelo chegando como texto: Agora não
        assert c.portal.call(wachoice.on_text, cid, fresh, 'Agora não') == 'resched'
        assert c.get('/api/care/orders').json() == []
