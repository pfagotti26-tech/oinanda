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
        import wachoice
        btns = []
        async def fake_choices(company_id, contact, body, by, buttons=None, rows=None, list_label=''):
            sent.append((contact['name'], body)); btns.append(buttons)
        monkeypatch.setattr(wachoice, 'send_choices', fake_choices)
        c.portal.call(lambda: db.wa_numbers.insert_one({'company_id': cid, 'phone_number_id': 'pn', 'connected_at': now()}))
        monkeypatch.setattr(automations, 'in_quiet', lambda co: False)
        c.portal.call(automations.run_once)
        assert [x[0] for x in sent] == ['Ana'] and 'Botox' in sent[0][1]
        assert [t for _, t in btns[0]] == ['Ver horários', 'Agora não'] and btns[0][0][0].startswith('rt_see:botox:')
        c.portal.call(automations.run_once)  # não repete
        assert len(sent) == 1
        rs = {x['name']: x for x in c.get('/api/returns').json()['items']}
        assert rs['Ana']['reminder']['status'] == 'sent' and rs['Bia']['reminder'] is None


def test_retorno_botoes_lista_e_aviso(monkeypatch):
    """Ver horários manda a lista; Agora não agradece; sem resposta em 2 dias vira tarefa; sem atendimento conta da venda."""
    import wachoice, returns
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dra Mel', 'email': 'mel@ret.com', 'password': 'senha-forte-1', 'company': 'Clínica Mel', 'segment': 'clinica'})
        co = c.get('/api/auth/me').json()['company']; cid = co['id']
        c.put('/api/agenda/settings', json={'services': [{'id': 'botox', 'name': 'Botox', 'duration': 30, 'capacity': 1, 'price': 1200, 'return_days': 15}],
                                            'hours': {str(i): [['09:00', '18:00']] for i in range(7)}})
        def ct(name, li=None):
            d = {'id': uid(), 'company_id': cid, 'name': name, 'wa_id': '55119' + uid()[:8], 'created_at': now(), 'channel': 'whatsapp', 'last_in_at': li}
            c.portal.call(lambda: db.contacts.insert_one(d.copy())); return d
        ana, bia, eva = ct('Ana Souza', now() - timedelta(days=20)), ct('Bia Lima', now() - timedelta(days=20)), ct('Eva Reis')
        for x in (ana, bia):
            d = {'id': uid(), 'company_id': cid, 'contact_id': x['id'], 'service_id': 'botox', 'service_name': 'Botox', 'status': 'done',
                 'start': now() - timedelta(days=17), 'end': now() - timedelta(days=17), 'created_at': now() - timedelta(days=20)}
            c.portal.call(lambda: db.appointments.insert_one(d.copy())); x['ap'] = d['id']
        # Eva comprou o serviço sem passar pela agenda: o retorno conta da venda
        p = c.portal.call(lambda: db.products.find_one({'company_id': cid, 'service_id': 'botox'}, {'_id': 0}))
        if not p:
            p = {'id': uid(), 'company_id': cid, 'service_id': 'botox', 'name': 'Botox', 'price': 1200}
            c.portal.call(lambda: db.products.insert_one(p.copy()))
        sale = {'id': uid(), 'company_id': cid, 'contact_id': eva['id'], 'status': 'ok', 'date': now() - timedelta(days=16), 'total': 1200,
                'items': [{'product_id': p['id'], 'name': 'Botox', 'qty': 1, 'price': 1200, 'total': 1200}]}
        c.portal.call(lambda: db.sales.insert_one(sale.copy()))
        a = c.post('/api/automations', json={'recipe': 'retorno_proc'}).json()
        c.portal.call(lambda: db.automations.update_one({'id': a['id']}, {'$set': {'active': True}}))
        by = {x['name']: x for x in c.get('/api/returns').json()['items']}
        assert by['Eva Reis']['from_sale'] and by['Eva Reis']['group'] == 'need' and by['Ana Souza']['group'] == 'need'
        # disparos de 3 dias atrás (fora da janela: foram por modelo)
        for x in (ana, bia):
            c.portal.call(lambda: db.automation_runs.insert_one({'key': f"{a['id']}:{x['ap']}", 'company_id': cid, 'automation_id': a['id'], 'contact_id': x['id'],
                                                                 'status': 'sent', 'at': now() - timedelta(days=3), 'service_id': 'botox', 'service': 'Botox', 'price': 1200}))
        sent = []
        async def fake_deliver(company_id, contact, text, media, by): sent.append(('txt', contact['name'], text))
        async def fake_choices(company_id, contact, body, by, buttons=None, rows=None, list_label=''): sent.append(('list', contact['name'], rows))
        import whatsapp
        monkeypatch.setattr(whatsapp, 'deliver', fake_deliver); monkeypatch.setattr(wachoice, 'send_choices', fake_choices)
        ana_c = c.portal.call(lambda: db.contacts.find_one({'id': ana['id']}, {'_id': 0}))
        # Ana toca em "Ver horários" no modelo (chega como texto): recebe a lista
        assert c.portal.call(lambda: wachoice.on_text(cid, ana_c, 'Ver horários')) == 'resched'
        assert sent[-1][0] == 'list' and sent[-1][2] and sent[-1][2][0][0].startswith('slot:botox:')
        # Bia toca em "Agora não" (botão interativo)
        bia_c = c.portal.call(lambda: db.contacts.find_one({'id': bia['id']}, {'_id': 0}))
        assert c.portal.call(lambda: wachoice.on_choice(cid, bia_c, 'rt_no:' + bia['ap']))
        assert sent[-1][0] == 'txt' and 'Tudo bem' in sent[-1][2]
        by = {x['name']: x for x in c.get('/api/returns').json()['items']}
        assert by['Bia Lima']['group'] == 'need' and 'agora não' in by['Bia Lima']['why']
        # quem não respondeu em 2 dias vira tarefa; quem respondeu (botão) não
        c.portal.call(lambda: db.automation_runs.update_one({'key': f"{a['id']}:{ana['ap']}"}, {'$unset': {'reply': 1}}))
        c.portal.call(returns.notify_silent)
        ts = c.get('/api/tasks').json()
        assert [t['title'] for t in ts] == ['Ana não respondeu o retorno do Botox']
        c.portal.call(returns.notify_silent)  # não repete
        assert len(c.get('/api/tasks').json()) == 1
        assert c.get('/api/home/pulse').json()['returns_week'] >= 2
