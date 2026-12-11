"""Reposição: quando acaba (ritmo ou padrão), aviso para aprovar, envio com botões, resposta vira pedido ou adia, e o modelo da Meta fora das 24 h."""
import os
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from datetime import timedelta
from fastapi.testclient import TestClient
from core import db, now, uid
from main import app
import wachoice, whatsapp, automations, restock


def test_reposicao(monkeypatch):
    sent = []
    async def fake_choices(company_id, contact, body, by, buttons=None, rows=None, list_label=''): sent.append(('btn', contact['name'], body, buttons))
    async def fake_deliver(company_id, contact, text, by_id, by_name, assign_to=None): sent.append(('txt', contact['name'], text, None))
    async def fake_tpl(company_id, contact, t, ctx, by_name, by_id=None, values=None, header_media=None): sent.append(('tpl', contact['name'], automations.render(t['body'], ctx), t['buttons']))
    async def fake_create(company_id, label, body, category, quick=None, image=None):
        t = {'id': uid(), 'company_id': company_id, 'name': label, 'label': label, 'body': body, 'params': [], 'buttons': quick, 'status': 'APPROVED'}
        await db.templates.insert_one(t.copy()); return t
    monkeypatch.setattr(wachoice, 'send_choices', fake_choices)
    monkeypatch.setattr(whatsapp, 'deliver', fake_deliver)
    monkeypatch.setattr(automations, 'send_template', fake_tpl)
    monkeypatch.setattr(automations, 'create_template', fake_create)
    monkeypatch.setattr(automations, 'in_quiet', lambda co: False)
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dra Lia', 'email': 'lia@rep.com', 'password': 'senha-forte-1', 'company': 'Clínica Lia', 'segment': 'clinica'})
        cid = c.get('/api/auth/me').json()['company']['id']
        c.portal.call(lambda: db.wa_numbers.insert_one({'company_id': cid, 'phone_number_id': 'pn', 'connected_at': now()}))
        fps = c.post('/api/products', json={'name': 'Protetor FPS 50', 'kind': 'produto', 'price': 119}).json()['id']
        ser = c.post('/api/products', json={'name': 'Sérum vitamina C', 'kind': 'produto', 'price': 189}).json()['id']
        c.patch(f'/api/stock/{fps}', json={'last_days': 40}); c.patch(f'/api/stock/{ser}', json={'last_days': 60})
        def ct(name, window=True):
            d = {'id': uid(), 'company_id': cid, 'name': name, 'wa_id': '55119' + uid()[:8], 'created_at': now(), 'channel': 'whatsapp',
                 'last_in_at': now() - (timedelta(hours=1) if window else timedelta(days=5))}
            c.portal.call(lambda: db.contacts.insert_one(d.copy())); return d
        bia, lari, mari = ct('Beatriz Souza'), ct('Larissa Prado', window=False), ct('Mariana Alves')
        def sale(contact, pid, name, price, days_ago):
            d = {'id': uid(), 'company_id': cid, 'contact_id': contact['id'], 'contact_name': contact['name'], 'status': 'ok', 'date': now() - timedelta(days=days_ago),
                 'items': [{'product_id': pid, 'name': name, 'qty': 1, 'price': price, 'total': price}], 'total': price, 'created_at': now()}
            c.portal.call(lambda: db.sales.insert_one(d.copy()))
        sale(bia, fps, 'Protetor FPS 50', 119, 38)                 # 1ª compra: padrão 40 dias → acaba em 2 dias
        sale(lari, ser, 'Sérum vitamina C', 189, 120); sale(lari, ser, 'Sérum vitamina C', 189, 59)  # ritmo 61 dias → acaba em ~4 dias
        sale(mari, fps, 'Protetor FPS 50', 119, 37)                # tem sessão antes de acabar: não recebe
        c.portal.call(lambda: db.appointments.insert_one({'id': uid(), 'company_id': cid, 'contact_id': mari['id'], 'status': 'confirmed', 'service_name': 'Laser',
                                                          'start': now() + timedelta(days=1), 'end': now() + timedelta(days=1, hours=1)}))
        d = c.get('/api/restock').json()
        by = {r['contact_name']: r for r in d['rows']}
        assert by['Beatriz Souza']['rhythm_src'] == 'padrao' and by['Larissa Prado']['rhythm'] == 61 and by['Larissa Prado']['rhythm_src'] == 'ritmo'
        assert 'Tem horário' in by['Mariana Alves']['say']
        assert d['queue'] == 2   # Beatriz e Larissa; Mariana não
        q = c.get('/api/restock/queue').json()
        b = next(x for x in q if x['contact_name'] == 'Beatriz Souza')
        assert 'Beatriz' in b['text'] and 'protetor FPS 50' in b['text'] and 'R$ 119' in b['text']
        # editar só esta mensagem: como chamar
        c.patch(f'/api/restock/msgs/{b["id"]}', json={'name': 'Bia'})
        assert sent == []  # nada sai sem aprovar
        r = c.post(f'/api/restock/msgs/{b["id"]}/approve').json()
        assert r['status'] == 'sent' and sent[-1][0] == 'btn' and sent[-1][2].startswith('Oi, Bia!') and [t for _, t in sent[-1][3]] == ['Quero, entrega em casa', 'Retiro na clínica', 'Ainda tenho']
        # Larissa está fora das 24 h e não há modelo aprovado: não sai e explica
        l = next(x for x in q if x['contact_name'] == 'Larissa Prado')
        r = c.post(f'/api/restock/msgs/{l["id"]}/approve').json()
        assert r['status'] == 'failed' and 'modelo' in r['why']
        # salvar as mensagens cria os modelos; com o modelo aprovado, sai pelo modelo
        s = c.get('/api/restock/settings').json()
        r = c.put('/api/restock/settings', json={k: s[k] for k in ('active', 'text1', 'text2', 'care_text', 'days_before', 'second_after', 'hour', 'approve', 'skip_with_session')})
        assert r.status_code == 200, r.text
        assert r.json()['tpl']['tpl1']['label'] == 'aprovado'
        c.portal.call(lambda: db.restock_msgs.update_one({'id': l['id']}, {'$set': {'status': 'approved'}}))
        c.portal.call(restock.deliver_due, c.portal.call(lambda: db.companies.find_one({'id': cid}, {'_id': 0})))
        assert sent[-1][0] == 'tpl' and sent[-1][1] == 'Larissa Prado' and 'sérum vitamina C' in sent[-1][2]
        # respostas: Beatriz toca em "Retiro na clínica" → pedido na recepção; Larissa responde o modelo com "Ainda tenho" → adia
        fb = c.portal.call(lambda: db.contacts.find_one({'id': bia['id']}, {'_id': 0}))
        assert c.portal.call(wachoice.on_choice, cid, fb, f'rs_pick:{b["id"]}')
        o = c.get('/api/care/orders').json(); assert len(o) == 1 and o[0]['status'] == 'pickup' and o[0]['items'][0]['name'] == 'Protetor FPS 50'
        fl = c.portal.call(lambda: db.contacts.find_one({'id': lari['id']}, {'_id': 0}))
        assert c.portal.call(wachoice.on_text, cid, fl, 'Ainda tenho') == 'resched'
        nxt = c.portal.call(lambda: db.restock_msgs.find_one({'contact_id': lari['id'], 'n': 2}, {'_id': 0}))
        assert nxt and nxt['status'] == 'pending' and (nxt['send_at'] - now()).days >= 9
        # não enviar para ela
        c.post(f'/api/restock/msgs/{nxt["id"]}/skip')
        assert 'Larissa Prado' not in {r['contact_name'] for r in c.get('/api/restock').json()['rows']}
