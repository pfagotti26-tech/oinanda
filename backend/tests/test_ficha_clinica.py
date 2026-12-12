"""Ficha clínica: só clínica; termos revisados antes do envio; paciente assina; fotos só com autorização; galeria e revogação."""
import os, io, base64
os.environ.update(MONGO_URL='mock', ADMIN_EMAIL='admin@oinanda.com.br', META_APP_SECRET='segredo', WA_VERIFY_TOKEN='verif')
from cryptography.fernet import Fernet
os.environ.setdefault('SECRET_KEY', Fernet.generate_key().decode())
os.environ.setdefault('MEDIA_DIR', '/tmp/oinanda-test-media')
from fastapi.testclient import TestClient
from PIL import Image
from core import db, now, uid
from main import app
import clinical


def png(w=300, h=120, color=(30, 30, 30)):
    im = Image.new('RGB', (w, h), (255, 255, 255))
    for x in range(20, 280): im.putpixel((x, 60), color)
    b = io.BytesIO(); im.save(b, 'PNG'); return b.getvalue()


def jpg():
    im = Image.new('RGB', (2400, 3000), (200, 150, 140)); b = io.BytesIO(); im.save(b, 'JPEG'); return b.getvalue()


def test_placeholders():
    assert clinical.placeholders(clinical.TERM_FICHA)
    assert clinical.placeholders('sem nada') == []


def test_fluxo_ficha():
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Dra Lia', 'email': 'lia@ficha.com', 'password': 'senha-forte-1', 'company': 'Clínica Lumi', 'segment': 'clinica'})
        me = c.get('/api/auth/me').json(); cid = me['company']['id']
        ct = uid()
        c.portal.call(lambda: db.contacts.insert_one({'id': ct, 'company_id': cid, 'name': 'Camila Rocha', 'wa_id': '5511999990000', 'created_at': now()}))

        s = c.get('/api/clinical/settings').json()
        assert not s['reviewed'] and s['pending']
        # não envia antes da revisão
        r = c.post(f'/api/clinical/c/{ct}/send', json={'how': 'link'}); assert r.status_code == 400 and 'jurídico' in r.json()['detail']
        # revisar com colchetes pendentes não vale
        body = {'questions': s['questions'], 'term_ficha': s['term_ficha'], 'term_img': s['term_img'], 'reviewed': True, 'contact': ''}
        assert c.put('/api/clinical/settings', json=body).json()['reviewed'] is False
        body.update(term_ficha=s['term_ficha'].replace('[PRAZO DE GUARDA, definido com o seu jurídico conforme a profissão de quem atende]', '20 anos'),
                    term_img=s['term_img'].replace('[COMO: por exemplo, sem mostrar o meu rosto e sem o meu nome]', 'sem mostrar o meu rosto').replace('[PRAZO PARA RETIRAR]', '15 dias'))
        s2 = c.put('/api/clinical/settings', json=body).json(); assert s2['reviewed'] and not s2['pending']

        # fotos sem ficha: bloqueado
        r = c.post(f'/api/clinical/c/{ct}/photos', data={'procedure': 'Botox'}, files=[('files', ('a.jpg', jpg(), 'image/jpeg'))]); assert r.status_code == 400

        f = c.post(f'/api/clinical/c/{ct}/send', json={'how': 'link'}).json()
        tok = f['link'].rsplit('/', 1)[1]
        assert c.get(f'/api/pub/f/{tok}').status_code == 200
        d = c.get(f'/api/pub/f/{tok}/data').json()
        assert 'Camila Rocha' in d['term_ficha'] and 'Clínica Lumi' in d['term_ficha'] and '20 anos' in d['term_ficha']
        ans = [{'id': q['id'], 'value': 'nao'} for q in d['questions'] if q['kind'] == 'yn']
        ans[0] = {'id': 'alergia', 'value': 'sim', 'detail': 'Lidocaína'}
        sig = 'data:image/png;base64,' + base64.b64encode(png()).decode()
        bad = c.post(f'/api/pub/f/{tok}/sign', json={'answers': ans[1:], 'img': {}, 'full_name': 'Camila Rocha', 'agree': True, 'signature': sig}); assert bad.status_code == 400
        ok = c.post(f'/api/pub/f/{tok}/sign', json={'answers': ans, 'img': {'prontuario': True, 'paciente': True, 'divulgacao': False}, 'full_name': 'Camila Souza Rocha', 'agree': True, 'signature': sig})
        assert ok.status_code == 200, ok.text
        assert c.post(f'/api/pub/f/{tok}/sign', json={'answers': ans, 'img': {}, 'full_name': 'Camila Souza Rocha', 'agree': True, 'signature': sig}).status_code == 400

        g = c.get(f'/api/clinical/c/{ct}').json()
        a = g['active']; assert a['alerts'] == [{'label': 'Alergia', 'detail': 'Lidocaína'}]
        assert a['img'] == {'prontuario': True, 'paciente': True, 'divulgacao': False} and a['hash'] and a['full_name'] == 'Camila Souza Rocha'
        assert 'Camila Souza Rocha' in a['term_img'] and g['access']

        # fotos: limpa e reduz
        r = c.post(f'/api/clinical/c/{ct}/photos', data={'procedure': 'Botox', 'region': 'Testa', 'day': '2026-11-10'}, files=[('files', ('a.jpg', jpg(), 'image/jpeg'))]).json()
        p1 = r['photos'][0]; assert max(p1['w'], p1['h']) == 2000 and p1['day'] == '2026-11-10'
        p2 = c.post(f'/api/clinical/c/{ct}/photos', data={'procedure': 'Botox', 'region': 'Testa'}, files=[('files', ('b.jpg', jpg(), 'image/jpeg'))]).json()['photos'][0]
        img = c.get(f'/api/clinical/photo/{p1["id"]}'); assert img.status_code == 200 and img.headers['content-type'] == 'image/jpeg'
        g = c.get(f'/api/clinical/c/{ct}').json(); assert g['procedures'][0]['name'] == 'Botox' and len(g['procedures'][0]['photos']) == 2

        # galeria
        gl = c.post(f'/api/clinical/c/{ct}/gallery', json={'procedure': 'Botox', 'photo_ids': [p1['id'], p2['id']], 'how': 'link'}).json()
        gt = gl['link'].rsplit('/', 1)[1]
        gd = c.get(f'/api/pub/g/{gt}/data').json(); assert len(gd['photos']) == 2 and gd['first'] == 'Camila'
        assert c.get(f'/api/pub/g/{gt}/photo/{p1["id"]}').status_code == 200
        assert c.get(f'/api/pub/g/{gt}').status_code == 200
        # paciente cancela receber fotos: link morre e não dá para mandar de novo
        assert c.post(f'/api/pub/g/{gt}/revoke', json={'what': 'paciente'}).status_code == 200
        assert c.get(f'/api/pub/g/{gt}/data').status_code == 404
        assert c.post(f'/api/clinical/c/{ct}/gallery', json={'procedure': 'Botox', 'photo_ids': [p1['id']], 'how': 'link'}).status_code == 400
        # time registra que cancelou o prontuário: novas fotos bloqueadas
        assert c.post(f'/api/clinical/c/{ct}/revoke', json={'what': 'prontuario'}).status_code == 200
        r = c.post(f'/api/clinical/c/{ct}/photos', data={'procedure': 'Botox'}, files=[('files', ('a.jpg', jpg(), 'image/jpeg'))]); assert r.status_code == 400


def test_so_clinica():
    with TestClient(app, base_url='https://testserver') as c:
        c.post('/api/auth/signup', json={'name': 'Ana', 'email': 'ana@loja-ficha.com', 'password': 'senha-forte-1', 'company': 'Loja X', 'segment': 'loja'})
        assert c.get('/api/clinical/settings').status_code == 404
