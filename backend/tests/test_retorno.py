"""Retorno do procedimento: o serviço diz em quantos dias o cliente volta; a lista, o Início e a automação usam a mesma conta."""
import os
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
from datetime import timedelta
from fastapi.testclient import TestClient
from core import db, now, uid
from main import app
import automations

def test_retorno_lista_inicio_e_automacao(monkeypatch):
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dra Lia', 'email': 'lia@ret.com', 'password': 'senha-forte-1', 'company': 'Clínica Lia', 'segment': 'clinica'})
        co = c.get('/api/auth/me').json()['company']; cid = co['id']
        s = c.get('/api/agenda/settings').json()
        svs = [{'id': 'botox', 'name': 'Botox', 'duration': 30, 'capacity': 1, 'price': 1200, 'return_days': 15},
               {'id': 'limp', 'name': 'Limpeza de pele', 'duration': 60, 'capacity': 1, 'price': 180, 'return_days': 30},
               {'id': 'aval', 'name': 'Avaliação', 'duration': 30, 'capacity': 1}]
        r = c.put('/api/agenda/settings', json={'services': svs}); assert r.status_code == 200, r.text
        assert [x.get('return_days') for x in c.get('/api/agenda/settings').json()['services']] == [15, 30, None]
        def ct(name):
            d = {'id': uid(), 'company_id': cid, 'name': name, 'wa_id': '55119' + uid()[:8], 'created_at': now(), 'channel': 'whatsapp',
                 'last_in_at': now() - timedelta(hours=2), 'last_dir': 'in'}
            c.portal.call(lambda: db.contacts.insert_one(d.copy())); return d['id']
        def ap(contact, sid, end, status='done'):
            d = {'id': uid(), 'company_id': cid, 'contact_id': contact, 'service_id': sid, 'service_name': {'botox': 'Botox', 'limp': 'Limpeza de pele', 'aval': 'Avaliação'}[sid], 'status': status,
                 'start': end - timedelta(minutes=30), 'end': end, 'created_at': end - timedelta(days=3)}
            c.portal.call(lambda: db.appointments.insert_one(d.copy())); return d['id']
        ana, bia, cris, duda = ct('Ana'), ct('Bia'), ct('Cris'), ct('Duda')
        ap(ana, 'botox', now() - timedelta(days=15, hours=1))      # revisão vence hoje
        ap(bia, 'botox', now() - timedelta(days=20))               # vencida há 5 dias...
        ap(bia, 'aval', now() + timedelta(days=2), 'scheduled')    # ...mas já marcou horário
        ap(cris, 'limp', now() - timedelta(days=10))               # vence em 20 dias: fora da lista geral
        ap(duda, 'aval', now() - timedelta(days=40))               # serviço sem retorno: nunca entra
        d = c.get('/api/returns').json()
        by = {x['name']: x for x in d['items']}
        assert set(by) == {'Ana', 'Bia'} and d['configured'] is True
        assert by['Ana']['status'] in ('hoje', 'vencido') and by['Ana']['service'] == 'Botox'
        assert by['Bia']['status'] == 'marcou' and by['Bia']['next']
        assert d['week'] == 1 and d['week_value'] == 1200
        # ficha do cliente mostra também o que vence mais para frente
        assert [x['service'] for x in c.get(f'/api/returns?contact_id={cris}').json()['items']] == ['Limpeza de pele']
        # Início
        p = c.get('/api/home/pulse').json()
        assert p['returns_week'] == 1 and p['returns_value'] == 1200
        # automação pela sugestão: só a Ana recebe (a Bia já marcou)
        a = c.post('/api/automations', json={'recipe': 'retorno_proc'}).json()
        assert a['trigger'] == 'return_due' and a['trigger_label'] == 'Retorno do procedimento'
        sent = []
        async def fake_deliver(company_id, contact, text, media, by): sent.append((contact['name'], text))
        monkeypatch.setattr(automations, 'deliver', fake_deliver)
        c.portal.call(lambda: db.wa_numbers.insert_one({'company_id': cid, 'phone_number_id': 'pn', 'connected_at': now()}))
        monkeypatch.setattr(automations, 'in_quiet', lambda co: False)
        c.portal.call(automations.run_once)
        assert [x[0] for x in sent] == ['Ana'] and 'Botox' in sent[0][1]
        c.portal.call(automations.run_once)  # não repete
        assert len(sent) == 1
        rs = {x['name']: x for x in c.get('/api/returns').json()['items']}
        assert rs['Ana']['reminder']['status'] == 'sent' and rs['Bia']['reminder'] is None
