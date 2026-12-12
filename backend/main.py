"""API do Oi Nanda — etapa 1: contas, empresas, equipe, admin, auditoria e saúde do sistema."""
import os, secrets, logging
from contextlib import asynccontextmanager
from datetime import timedelta, timezone
from typing import Optional
from pydantic import BaseModel, Field, EmailStr
from fastapi import FastAPI, Request, Response, Depends, HTTPException
from fastapi.responses import JSONResponse
from core import (db, client, now, iso, uid, digest, client_ip, hash_password, verify_password, public_user, audit,
                  log_error, current_user, managers, owners, admin, ADMIN_EMAIL, ORIGINS, TRIAL_DAYS, COOKIE, ROLES)
from whatsapp import router as wa_router, aware
from ai import router as ai_router
from funnel import router as funnel_router
from agenda import router as agenda_router
from gcal import router as gcal_router
from icsfeed import router as ics_router
from niches import router as niches_router
from automations import router as auto_router
from reports import router as reports_router
from inbox import router as inbox_router
from teams import router as teams_router
from notify import router as notify_router
from sales import router as sales_router
from catalog_import import router as catalog_import_router
from commissions import router as commissions_router
from origins import router as origins_router
from home import router as home_router
from promos import router as promos_router
from wallet import router as wallet_router
from campaigns import router as campaigns_router
from opps import router as opps_router
from tasks import router as tasks_router
from goals import router as goals_router
from journey import router as journey_router
from media import router as media_router
from push import router as push_router
from billing import router as billing_router
from roi import router as roi_router
from instagram import router as ig_router
from igrules import router as igrules_router
from capi import router as capi_router
import automations, asyncio, os
from schemas import Signup, Login, PasswordChange, Invite, MemberUpdate, CompanyUpdate, AdminCompanyUpdate

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger('oinanda')
TERMS_VERSION = os.environ.get('TERMS_VERSION', '1')  # versão dos Termos de Uso aceita no cadastro (troque no .env quando os termos mudarem)
# o httpx registra a URL inteira de cada chamada (com tokens e chaves na query): nunca no log
for _n in ('httpx', 'httpcore'): logging.getLogger(_n).setLevel(logging.WARNING)

@asynccontextmanager
async def lifespan(app):
    await db.users.create_index('email', unique=True)
    await db.users.create_index('company_id')
    await db.tasks.create_index([('company_id', 1), ('owner_id', 1), ('done_at', 1), ('due_at', 1)])
    await db.tasks.create_index('id', unique=True)
    await db.import_rows.create_index([('job_id', 1), ('n', 1)])
    from instagram import PLATFORM  # contas oficiais da plataforma nunca são clientes (vale também para as que já chegaram)
    await db.contacts.update_many({'ig_username': {'$in': sorted(PLATFORM)}, 'internal': {'$exists': False}}, {'$set': {'internal': True}})
    await db.import_jobs.create_index([('company_id', 1), ('created_at', -1)])
    await db.companies.create_index('id', unique=True)
    await db.sessions.create_index('token_hash', unique=True)
    await db.sessions.create_index('expires_at', expireAfterSeconds=0)
    await db.password_resets.create_index('token_hash', unique=True)
    await db.agenda_settings.update_many({'hours_set': {'$exists': False}}, {'$set': {'hours_set': True}})
    await db.settings.update_one({'id': 'platform', 'email': {'$regex': 'altaagencydigital'}}, {'$set': {'email': 'atendimento@oinanda.com'}})  # contato do suporte: o e-mail do Oi Nanda  # empresas que já existiam mantêm o aviso
    await db.password_resets.create_index('expires_at', expireAfterSeconds=86400)
    await db.audit.create_index([('company_id', 1), ('at', -1)])
    await db.audit.create_index('expires_at', expireAfterSeconds=0)
    await db.errors.create_index('expires_at', expireAfterSeconds=0)
    await db.login_limits.create_index('expires_at', expireAfterSeconds=0)
    await db.wa_numbers.create_index('company_id', unique=True)
    await db.wa_numbers.create_index('phone_number_id', unique=True)
    async for co in db.companies.find({'stages': {'$elemMatch': {'name': 'Fechou', 'kind': 'won'}}}, {'_id': 0, 'id': 1, 'stages': 1}):  # nome do mercado: "Vendido"
        st = [{**x, 'name': 'Vendido'} if x.get('name') == 'Fechou' and x.get('kind') == 'won' else x for x in co['stages']]
        await db.companies.update_one({'id': co['id']}, {'$set': {'stages': st}})
    try:
        from whatsapp import backfill_lines
        await backfill_lines()  # troca de número: marca quem já falou com o número atual
    except Exception: logging.getLogger('oinanda').exception('falha ao marcar o número das conversas')
    info = await db.contacts.index_information()  # contato do Instagram não tem WhatsApp: o índice único vale só para quem tem
    if 'company_id_1_wa_id_1' in info and not info['company_id_1_wa_id_1'].get('partialFilterExpression'):
        await db.contacts.drop_index('company_id_1_wa_id_1')
    await db.contacts.create_index([('company_id', 1), ('wa_id', 1)], unique=True, partialFilterExpression={'wa_id': {'$type': 'string'}})
    await db.contacts.create_index([('company_id', 1), ('ig_id', 1)], unique=True, partialFilterExpression={'ig_id': {'$type': 'string'}})
    await db.contacts.create_index([('company_id', 1), ('wa_uid', 1)], unique=True, partialFilterExpression={'wa_uid': {'$type': 'string'}})
    await db.ig_accounts.create_index('company_id', unique=True)
    await db.ig_accounts.create_index('ig_id')
    await db.ig_comments.create_index('comment_id', unique=True)
    await db.ig_links.create_index('token', unique=True)
    await db.contacts.create_index([('company_id', 1), ('last_at', -1)])
    await db.messages.create_index([('contact_id', 1), ('at', -1)])
    await db.messages.create_index('wa_msg_id', sparse=True)
    await db.contacts.create_index([('company_id', 1), ('stage', 1)])
    await db.appointments.create_index([('company_id', 1), ('start', 1)])
    await db.appointments.create_index([('contact_id', 1), ('start', -1)])
    await db.agenda_settings.create_index('company_id', unique=True)
    await db.google_accounts.create_index('company_id', unique=True)
    await db.ical_links.create_index('company_id', unique=True)
    await db.ical_links.create_index('ics_out', sparse=True)
    await db.oauth_states.create_index('state', unique=True)
    await db.oauth_states.create_index('expires_at', expireAfterSeconds=0)
    await db.ai_settings.create_index('company_id', unique=True)
    await db.ai_usage.create_index([('company_id', 1), ('month', 1)], unique=True)
    await db.stage_events.create_index([('company_id', 1), ('at', -1)])
    await db.templates.create_index([('company_id', 1), ('name', 1)])
    await db.automations.create_index('company_id')
    await db.automation_runs.create_index('key', unique=True)
    await db.automation_runs.create_index([('company_id', 1), ('at', -1)])
    await db.automation_runs.create_index('expires_at', expireAfterSeconds=0)
    await db.ai_tests.create_index('company_id')
    await db.quick_replies.create_index([('company_id', 1), ('shortcut', 1)])
    await db.teams.create_index('company_id')
    await db.contacts.create_index([('company_id', 1), ('team_id', 1)])
    await db.quality.create_index([('company_id', 1), ('at', -1)])
    await db.quality.create_index('contact_id')
    await db.sales.create_index([('company_id', 1), ('date', -1)])
    await db.sales.create_index([('company_id', 1), ('contact_id', 1)])
    await db.products.create_index([('company_id', 1), ('name', 1)])
    await db.transfers.create_index([('company_id', 1), ('at', -1)])
    await db.track_links.create_index('code', unique=True)
    await db.coupons.create_index([('company_id', 1), ('code', 1)], unique=True)
    await db.promos.create_index('company_id')
    await db.segments.create_index('company_id')
    await db.campaign_sends.create_index([('campaign_id', 1), ('status', 1)])
    await db.opps.create_index([('company_id', 1), ('contact_id', 1)])
    await db.goal_hits.create_index('key', unique=True)
    await db.goals.create_index('company_id')
    await db.journey.create_index([('company_id', 1), ('contact_id', 1)])
    await db.push_subs.create_index('endpoint', unique=True)
    await db.push_subs.create_index('user_id')
    await db.payments.create_index('id', unique=True)
    await db.payments.create_index([('company_id', 1), ('due', -1)])
    await db.admin_notes.create_index([('company_id', 1), ('at', -1)])
    await db.notice_log.create_index([('company_id', 1), ('at', -1)])
    await db.notice_templates.create_index([('key', 1), ('version', -1)])
    # contas em teste quando os planos chegaram: ganham 7 dias a partir de hoje, para ninguém cair em "só leitura" de surpresa
    for c in await db.companies.find({'plan': 'trial', 'trial_v2': {'$ne': True}}, {'_id': 0, 'id': 1, 'trial_ends_at': 1}).to_list(10000):
        end = max(c.get('trial_ends_at') or now(), now() + timedelta(days=TRIAL_DAYS)) if c.get('trial_ends_at') and c['trial_ends_at'].tzinfo else now() + timedelta(days=TRIAL_DAYS)
        await db.companies.update_one({'id': c['id']}, {'$set': {'trial_ends_at': end, 'trial_v2': True}})
    await db.companies.update_many({'trial_v2': {'$ne': True}}, {'$set': {'trial_v2': True}})
    await db.contacts.create_index([('company_id', 1), ('next_expiry', 1)])
    await db.checkout_events.create_index([('company_id', 1), ('key', 1)], unique=True)
    await db.checkout_events.create_index([('company_id', 1), ('kind', 1), ('at', -1)])
    await db.checkout_hooks.create_index('id', unique=True)
    await db.sales.create_index([('company_id', 1), ('provider', 1), ('external_ref', 1)])
    worker = None
    if os.environ.get('MONGO_URL') != 'mock' and os.environ.get('AUTOMATIONS_OFF') != '1':
        worker = asyncio.create_task(automations.loop())
    log.info('Oi Nanda API pronta. Admin: %s', ADMIN_EMAIL or '(ADMIN_EMAIL não definido)')
    yield
    if worker: worker.cancel()
    client.close()

app = FastAPI(title='Oi Nanda', lifespan=lifespan, docs_url=None, redoc_url=None)
app.include_router(wa_router, prefix='/api')
import notices as _notices
app.include_router(_notices.router, prefix='/api')
app.include_router(ai_router, prefix='/api')
app.include_router(funnel_router, prefix='/api')
app.include_router(agenda_router, prefix='/api')
app.include_router(gcal_router, prefix='/api')
app.include_router(ics_router, prefix='/api')
app.include_router(niches_router, prefix='/api')
app.include_router(auto_router, prefix='/api')
app.include_router(reports_router, prefix='/api')
app.include_router(inbox_router, prefix='/api')
app.include_router(teams_router, prefix='/api')
app.include_router(notify_router, prefix="/api")
app.include_router(sales_router, prefix="/api")
app.include_router(catalog_import_router, prefix="/api")
app.include_router(commissions_router, prefix="/api")
app.include_router(origins_router, prefix="/api")
from voice import router as voice_router
app.include_router(voice_router, prefix="/api")
from returns import router as returns_router
from stock import router as stock_router
from kits import router as kits_router
from restock import router as restock_router
from prodres import router as prodres_router
app.include_router(prodres_router, prefix="/api")
from plans import router as plans_router
app.include_router(plans_router, prefix="/api")
from finance import router as finance_router
app.include_router(finance_router, prefix="/api")
from clinical import router as clinical_router
app.include_router(clinical_router, prefix="/api")
app.include_router(restock_router, prefix="/api")
app.include_router(kits_router, prefix="/api")
app.include_router(stock_router, prefix="/api")
app.include_router(returns_router, prefix="/api")
app.include_router(home_router, prefix="/api")
from setup import router as setup_router
app.include_router(setup_router, prefix="/api")
from mfa import router as mfa_router
app.include_router(mfa_router, prefix="/api")
from sitelead import router as sitelead_router
app.include_router(sitelead_router, prefix="/api")
from owneralerts import router as owneralerts_router
app.include_router(owneralerts_router, prefix="/api")
from describe import router as describe_router
from googleauth import router as googleauth_router
app.include_router(googleauth_router, prefix="/api")
app.include_router(describe_router, prefix="/api")
from closing import router as closing_router
app.include_router(closing_router, prefix="/api")
app.include_router(promos_router, prefix="/api")
app.include_router(wallet_router, prefix="/api")
app.include_router(campaigns_router, prefix="/api")
import checkout as _checkout
app.include_router(_checkout.router, prefix="/api")
app.include_router(opps_router, prefix="/api")
app.include_router(tasks_router, prefix="/api")
app.include_router(goals_router, prefix="/api")
app.include_router(journey_router, prefix="/api")
app.include_router(media_router, prefix="/api")
app.include_router(push_router, prefix="/api")
app.include_router(billing_router, prefix="/api")
app.include_router(roi_router, prefix="/api")
app.include_router(ig_router, prefix="/api")
app.include_router(igrules_router, prefix="/api")
app.include_router(capi_router, prefix="/api")
from channels import router as channels_router
app.include_router(channels_router, prefix="/api")
from telegram import router as telegram_router
app.include_router(telegram_router, prefix="/api")
from later import router as later_router
app.include_router(later_router, prefix="/api")
from metacost import router as metacost_router
app.include_router(metacost_router, prefix="/api")
from adminapi import router as admin_router
from profile import router as profile_router
app.include_router(admin_router, prefix="/api")
app.include_router(profile_router, prefix="/api")
from importer import router as import_router
app.include_router(import_router, prefix="/api")
from automsg import router as automsg_router
app.include_router(automsg_router, prefix="/api")
from onboard import router as onboard_router
app.include_router(onboard_router, prefix="/api")
from alerts import router as alerts_router
app.include_router(alerts_router, prefix="/api")

SITE_ORIGINS = [o.strip() for o in os.environ.get('SITE_ORIGINS', 'https://oinanda.com.br,https://www.oinanda.com.br').split(',') if o.strip()]

@app.middleware('http')
async def guard(request: Request, call_next):
    origin = request.headers.get('origin')
    hook = request.url.path.startswith(('/api/checkout/hotmart/', '/api/checkout/kiwify/', '/api/checkout/eduzz/', '/api/checkout/iugu/', '/api/checkout/cakto/', '/api/checkout/asaas/', '/api/checkout/mercadopago/', '/api/checkout/vindi/', '/api/checkout/pagarme/', '/api/checkout/stripe/', '/api/checkout/pagbank/'))  # webhooks das plataformas: a assinatura é que valida
    # formulário do guia grátis no site (oinanda.com.br): não usa sessão, então pode vir do endereço do site
    if request.url.path == '/api/site/lead' and origin in SITE_ORIGINS: hook = True
    if request.method in ('POST', 'PATCH', 'PUT', 'DELETE') and origin and origin not in ORIGINS and not hook:
        return JSONResponse({'detail': 'Origem não autorizada.'}, status_code=403)
    try:
        response = await call_next(request)
    except Exception as exc:  # erro inesperado: registra e responde sem expor detalhes
        log.exception('erro em %s %s', request.method, request.url.path)
        try: await log_error(request, exc)
        except Exception: pass
        return JSONResponse({'detail': 'Algo deu errado do nosso lado. Já fomos avisados.'}, status_code=500)
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response

def out(user):
    u = public_user(user)
    u.pop('session_hash', None)
    return u

async def open_session(user, response, acting_company_id=None, mfa=False):
    token = secrets.token_urlsafe(40)
    await db.sessions.insert_one({'token_hash': digest(token), 'user_id': user['id'], 'auth_version': user.get('auth_version', 0),
        'acting_company_id': acting_company_id, 'mfa': bool(mfa), 'created_at': now(), 'expires_at': now() + timedelta(days=7)})
    response.set_cookie(COOKIE, token, httponly=True, secure=True, samesite='lax', max_age=7 * 86400, path='/api')

async def throttle(key, limit=10, minutes=15):
    doc = await db.login_limits.find_one({'id': key})
    if doc and doc['count'] >= limit and doc['expires_at'] > now():
        raise HTTPException(429, f'Muitas tentativas. Aguarde {minutes} minutos.')
    return doc
async def strike(key, doc, minutes=15):
    count = (doc['count'] if doc and doc['expires_at'] > now() else 0) + 1
    await db.login_limits.update_one({'id': key}, {'$set': {'count': count, 'expires_at': now() + timedelta(minutes=minutes)}}, upsert=True)

# ---------- saúde ----------
@app.get('/api/health')
async def health():
    await db.command('ping')
    return {'ok': True, 'at': iso()}

# ---------- conta ----------
async def create_account(request, response, *, name, email, company, segment, phone, wa_optin, team='', password=None, google_sub=None, acq=None):
    """Cria a empresa e o dono, já nos 7 dias grátis, e abre a sessão. Usado pelo cadastro com e-mail e com Google."""
    # conta nova já começa nos 7 dias grátis, sem cartão (o cartão só entra ao assinar). SIGNUP_MODE=demo volta ao modo com cartão no começo.
    # conta nova nasce em teste livre (modo demonstração): os 7 dias grátis começam quando o WhatsApp conecta (billing.start_trial)
    start = {'plan': 'demo'} if os.environ.get('SIGNUP_MODE', 'demo') == 'demo' else {'plan': 'trial', 'trial_ends_at': now() + timedelta(days=TRIAL_DAYS), 'trial_v2': True}
    co = {'id': uid(), 'name': company.strip(), 'segment': segment, 'phone': phone.strip(), 'timezone': 'America/Sao_Paulo',
          **start, 'status': 'active', 'created_at': now(), 'notice_wa': wa_optin, 'team_size': team,
          'wa_optin': {'on': wa_optin, 'at': now(), 'ip': client_ip(request), 'text': 'Quero receber pelo WhatsApp os avisos da minha conta e dicas para vender mais.'},
          'modules': {'metas': False, 'jornada': False}, 'channels': {},
          'terms': {'at': now(), 'ip': client_ip(request), 'version': TERMS_VERSION},
          **({'acq': {k: v for k, v in acq.items() if v and k != 'ga'}} if acq and any(v for k, v in acq.items() if k != 'ga') else {})}  # de onde veio (UTM e página do site); conta nova começa enxuta; liga em Empresa › Recursos extras e Mais canais
    user = {'id': uid(), 'company_id': co['id'], 'name': name.strip(), 'email': email, 'role': 'owner', 'active': True,
            'password_hash': hash_password(password or secrets.token_urlsafe(32)), 'auth_version': 0, 'created_at': now(), 'last_login_at': now()}
    if google_sub: user.update(google_sub=google_sub, no_password=not password)
    await db.companies.insert_one(co.copy())
    await db.users.insert_one(user.copy())
    await audit(request, user, 'Criou a conta da empresa' + (' (com Google)' if google_sub else ''), co['name'], co['id'])
    log.info('nova empresa: %s (%s)', co['name'], email)
    await open_session(user, response)
    import mailer
    from push import later
    later(mailer.send_welcome(user, co))
    import conversions
    later(conversions.signup(co, acq, 'google' if google_sub else 'email'))  # cadastro como conversão no Google Analytics (servidor, sem cookie no sistema)
    return user, co

@app.post('/api/auth/signup')
async def signup(body: Signup, request: Request, response: Response):
    key = digest('signup:' + client_ip(request))
    doc = await throttle(key, limit=5, minutes=60)
    email = str(body.email).lower()
    if await db.users.find_one({'email': email}): raise HTTPException(409, 'Já existe uma conta com este e-mail. Entre com ele.')
    await create_account(request, response, name=body.name, email=email, company=body.company, segment=body.segment, phone=body.phone,
                         wa_optin=body.wa_optin, team=body.team, password=body.password, acq=body.acq.model_dump() if body.acq else None)
    await strike(key, doc, minutes=60)
    return {'ok': True}

@app.get('/api/auth/email-check')
async def email_check(email: str, request: Request):
    """No cadastro: avisa na hora que o e-mail já tem conta (o cadastro já revelaria isso; aqui só chega antes)."""
    key = digest('emailcheck:' + client_ip(request))
    doc = await throttle(key, limit=30, minutes=60)
    await strike(key, doc, minutes=60)
    e = email.strip().lower()[:200]
    return {'exists': bool(e and await db.users.find_one({'email': e}, {'_id': 1}))}

@app.post('/api/auth/login')
async def login(body: Login, request: Request, response: Response):
    email = str(body.email).lower()
    key = digest('login:' + email + ':' + client_ip(request))
    doc = await throttle(key)
    user = await db.users.find_one({'email': email, 'active': True}, {'_id': 0})
    if not user or not verify_password(body.password, user['password_hash']):
        await strike(key, doc)
        raise HTTPException(401, 'E-mail ou senha incorretos.')
    mfa = False
    import core as _core
    if user.get('mfa_on') and _core.ADMIN_MFA:  # admin com verificação em duas etapas: a senha certa ainda não basta
        if not body.code: raise HTTPException(428, 'Digite o código de 6 números do aplicativo autenticador.')
        from mfa import verify_login
        if not await verify_login(user, body.code):
            await strike(key, doc)
            raise HTTPException(401, 'Código incorreto ou já usado. Digite o código que está aparecendo agora no aplicativo.')
        mfa = True
    await db.login_limits.delete_one({'id': key})
    await db.users.update_one({'id': user['id']}, {'$set': {'last_login_at': now()}})
    await audit(request, user, 'Entrou no sistema' + (' (com código do autenticador)' if mfa else ''))
    await open_session(user, response, mfa=mfa)
    return {'ok': True}

# ---------- esqueci a senha ----------
class ForgotIn(BaseModel):
    email: EmailStr
class ResetIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    password: str = Field(min_length=8, max_length=200)

@app.post('/api/auth/forgot')
async def forgot(body: ForgotIn, request: Request):
    """Manda o link de nova senha. A resposta é sempre a mesma, para não revelar quem tem conta."""
    email = str(body.email).lower()
    for key, lim in ((digest('forgot-ip:' + client_ip(request)), 10), (digest('forgot:' + email), 3)):
        doc = await throttle(key, limit=lim, minutes=60)
        await strike(key, doc, minutes=60)
    user = await db.users.find_one({'email': email, 'active': True}, {'_id': 0})
    if user:
        import mailer
        await mailer.send_reset(user)
        await audit(request, user, 'Pediu link de nova senha')
    return {'ok': True}

async def reset_doc(token):
    r = await db.password_resets.find_one({'token_hash': digest(token or ''), 'used': False}, {'_id': 0})
    exp = r and r.get('expires_at')
    if exp and exp.tzinfo is None: exp = exp.replace(tzinfo=timezone.utc)
    if not r or exp <= now(): return None, None
    user = await db.users.find_one({'id': r['user_id'], 'active': True}, {'_id': 0})
    return (r, user) if user else (None, None)

@app.get('/api/auth/reset')
async def reset_check(token: str, request: Request):
    key = digest('resetchk:' + client_ip(request))
    doc = await throttle(key, limit=30, minutes=60)
    r, user = await reset_doc(token)
    if not r:
        await strike(key, doc, minutes=60)
        return {'valid': False}
    return {'valid': True, 'name': (user.get('name') or '').split(' ')[0], 'invite': r.get('kind') == 'invite'}

@app.post('/api/auth/reset')
async def reset_password(body: ResetIn, request: Request, response: Response):
    key = digest('reset:' + client_ip(request))
    doc = await throttle(key, limit=10, minutes=60)
    r, user = await reset_doc(body.token)
    if not r:
        await strike(key, doc, minutes=60)
        raise HTTPException(400, 'Este link expirou ou já foi usado. Peça um novo em "Esqueci minha senha".')
    claimed = await db.password_resets.update_one({'token_hash': r['token_hash'], 'used': False}, {'$set': {'used': True, 'used_at': now()}})
    if not claimed.modified_count: raise HTTPException(400, 'Este link já foi usado.')
    version = user.get('auth_version', 0) + 1
    await db.users.update_one({'id': user['id']}, {'$set': {'password_hash': hash_password(body.password), 'must_change_password': False,
                                                            'auth_version': version, 'last_login_at': now()}})
    await db.password_resets.update_many({'user_id': user['id'], 'used': False}, {'$set': {'used': True}})
    await db.sessions.delete_many({'user_id': user['id']})
    await audit(request, user, 'Criou senha nova pelo link do e-mail')
    await open_session({**user, 'auth_version': version}, response)
    return {'ok': True}

@app.post('/api/auth/logout')
async def logout(request: Request, response: Response):
    await db.sessions.delete_many({'token_hash': digest(request.cookies.get(COOKIE, ''))})
    response.delete_cookie(COOKIE, path='/api')
    return {'ok': True}

@app.get('/api/auth/me')
async def me(user=Depends(current_user)):
    c = user['company']
    from billing import limits, card_trial
    end = card_trial(c) or (aware(c.get('trial_ends_at')) if c.get('plan') == 'trial' and c.get('trial_ends_at') else None)
    trial_left = max(0, (end - now()).days + 1) if end else None
    lim = limits(c)
    if lim['state'] != 'trial': trial_left = None
    import core as _core
    mf = {'on': bool(user.get('mfa_on')), 'ok': bool(user.get('mfa')), 'need': _core.ADMIN_MFA} if user['is_admin'] else None
    import ai as _ai
    s = await _ai.settings_for(c['id'])
    nz = {'name': s['name'], 'mode': s['default_mode'], 'paused': s['paused'], 'pause_until': s['pause_until'], 'pause_by': s.get('pause_by') or '', 'taught': s['taught']}
    return {'nanda': nz, 'mfa': mf, 'user': out({k: v for k, v in user.items() if k not in ('company', 'mfa_on', 'mfa', 'mfa_at')}), 'company': c, 'trial_days_left': trial_left, 'card_trial': card_trial(c), 'sub_cancelled': (c.get('billing') or {}).get('status') == 'cancelled', 'roles': ROLES, 'access': lim}

@app.post('/api/auth/password')
async def change_password(body: PasswordChange, request: Request, response: Response, user=Depends(current_user)):
    key = digest('pw:' + user['id'])
    doc = await throttle(key, limit=5)
    stored = await db.users.find_one({'id': user['id']}, {'_id': 0})
    if not verify_password(body.current_password, stored['password_hash']):
        await strike(key, doc)
        raise HTTPException(400, 'A senha atual não está correta.')
    if body.current_password == body.new_password: raise HTTPException(400, 'Escolha uma senha diferente da atual.')
    version = stored.get('auth_version', 0) + 1
    await db.users.update_one({'id': user['id']}, {'$set': {'password_hash': hash_password(body.new_password), 'must_change_password': False, 'auth_version': version}})
    await db.sessions.delete_many({'user_id': user['id']})
    await audit(request, user, 'Trocou a própria senha')
    await open_session({**stored, 'auth_version': version}, response, mfa=user.get('mfa'))
    return {'ok': True}

# ---------- empresa ----------
@app.patch('/api/company')
async def update_company(body: CompanyUpdate, request: Request, user=Depends(owners)):
    changes = {k: v.strip() if isinstance(v, str) else v for k, v in body.model_dump(exclude_none=True).items()}
    if changes:
        await db.companies.update_one({'id': user['company_id']}, {'$set': changes})
        await audit(request, user, 'Alterou os dados da empresa', ', '.join(changes))
    return await db.companies.find_one({'id': user['company_id']}, {'_id': 0})

class ModulesIn(BaseModel):
    metas: Optional[bool] = None
    jornada: Optional[bool] = None

@app.put('/api/company/modules')
async def set_modules(body: ModulesIn, request: Request, user=Depends(managers)):
    """Liga ou desliga os recursos extras (Metas, Jornada) no menu e na Nanda."""
    ch = {f'modules.{k}': v for k, v in body.model_dump(exclude_none=True).items()}
    if ch:
        await db.companies.update_one({'id': user['company_id']}, {'$set': ch})
        await audit(request, user, 'Ajustou os recursos extras', ', '.join(f"{k.split('.')[1]} {'ligado' if v else 'desligado'}" for k, v in ch.items()))
    c = await db.companies.find_one({'id': user['company_id']}, {'_id': 0, 'modules': 1})
    return {'modules': (c or {}).get('modules') or {}}

class ChannelsIn(BaseModel):
    messenger: Optional[bool] = None
    telegram: Optional[bool] = None
    email: Optional[bool] = None

@app.put('/api/company/channels')
async def set_channels(body: ChannelsIn, request: Request, user=Depends(managers)):
    """Liga ou desliga os canais extras. Desligar só esconde: nada é apagado e a conversa antiga continua lá."""
    from channels import label
    ch = {f'channels.{k}': v for k, v in body.model_dump(exclude_none=True).items()}
    if ch:
        await db.companies.update_one({'id': user['company_id']}, {'$set': ch})
        await audit(request, user, 'Ajustou os canais', ', '.join(f"{label(k.split('.')[1])} {'ligado' if v else 'desligado'}" for k, v in ch.items()))
    c = await db.companies.find_one({'id': user['company_id']}, {'_id': 0, 'channels': 1})
    return {'channels': (c or {}).get('channels') or {}}

# ---------- equipe ----------
@app.get('/api/team')
async def team(user=Depends(current_user)):
    rows = await db.users.find({'company_id': user['company_id']}, {'_id': 0, 'password_hash': 0, 'mfa_secret': 0, 'mfa_pending': 0, 'mfa_recovery': 0, 'mfa_last_step': 0}).sort('created_at', 1).to_list(500)
    if user['role'] in ('owner', 'manager'):  # quantas conversas cada um carrega (para reatribuir quando alguém sai)
        from teams import wallet_counts
        w = await wallet_counts(user['company_id'])
        for r in rows: r['wallet'] = w.get(r['id'], {'open': 0, 'total': 0, 'lent': 0})
    return rows

@app.post('/api/team')
async def invite(body: Invite, request: Request, user=Depends(managers)):
    from billing import check_seat; await check_seat(user)
    email = str(body.email).lower()
    if await db.users.find_one({'email': email}): raise HTTPException(409, 'Este e-mail já tem acesso ao Oi Nanda.')
    temp = secrets.token_urlsafe(9)
    member = {'id': uid(), 'company_id': user['company_id'], 'name': body.name.strip(), 'email': email, 'role': body.role, 'active': True,
              'password_hash': hash_password(temp), 'must_change_password': True, 'auth_version': 0, 'created_at': now(), 'invited_by': user['id']}
    await db.users.insert_one(member.copy())
    await audit(request, user, f'Convidou {member["name"]} como {ROLES[body.role]}', email)
    import mailer
    emailed = await mailer.send_invite(member, user.get('impersonated_by') or user['name'], user['company']['name'])
    return {'member': out(member), 'temp_password': temp, 'emailed': emailed}

@app.patch('/api/team/{member_id}')
async def update_member(member_id: str, body: MemberUpdate, request: Request, user=Depends(managers)):
    member = await db.users.find_one({'id': member_id, 'company_id': user['company_id']}, {'_id': 0})
    if not member: raise HTTPException(404, 'Pessoa não encontrada.')
    if member['role'] == 'owner': raise HTTPException(400, 'O dono da conta não pode ser alterado aqui.')
    if member['id'] == user['id']: raise HTTPException(400, 'Você não pode alterar o próprio acesso.')
    changes = body.model_dump(exclude_none=True)
    if 'role' in changes and user['role'] != 'owner': raise HTTPException(403, 'Só o dono muda papéis.')
    if changes:
        await db.users.update_one({'id': member_id}, {'$set': changes})
        if changes.get('active') is False: await db.sessions.delete_many({'user_id': member_id})
        if changes.get('active') is True and not member.get('active', True):
            from teams import give_back
            await give_back(user['company_id'], {**member, 'active': True}, user['name'])
        await audit(request, user, 'Alterou o acesso de ' + member['name'], ', '.join(f'{k}={v}' for k, v in changes.items()))
    return out({**member, **changes})

@app.post('/api/team/{member_id}/reset')
async def reset_member(member_id: str, request: Request, user=Depends(managers)):
    member = await db.users.find_one({'id': member_id, 'company_id': user['company_id']}, {'_id': 0})
    if not member or member['role'] == 'owner': raise HTTPException(404, 'Pessoa não encontrada.')
    temp = secrets.token_urlsafe(9)
    await db.users.update_one({'id': member_id}, {'$set': {'password_hash': hash_password(temp), 'must_change_password': True},
                                                  '$inc': {'auth_version': 1}})
    await db.sessions.delete_many({'user_id': member_id})
    await audit(request, user, 'Gerou senha provisória para ' + member['name'])
    import mailer
    emailed = await mailer.send_reset({**member, 'auth_version': member.get('auth_version', 0) + 1})
    return {'temp_password': temp, 'emailed': emailed}

# ---------- atividade da empresa ----------
@app.get('/api/audit')
async def company_audit(user=Depends(managers)):
    return await db.audit.find({'company_id': user['company_id']}, {'_id': 0, 'expires_at': 0}).sort('at', -1).to_list(200)

# ---------- admin da plataforma ----------
@app.post('/api/admin/companies/{company_id}/enter')
async def admin_enter(company_id: str, request: Request, response: Response, user=Depends(admin)):
    company = await db.companies.find_one({'id': company_id}, {'_id': 0})
    if not company: raise HTTPException(404, 'Empresa não encontrada.')
    await db.sessions.delete_many({'token_hash': user['session_hash']})
    await audit(request, {**user, 'company_id': company_id}, 'Admin entrou na conta para suporte', company['name'], company_id)
    await open_session(user, response, acting_company_id=company_id, mfa=user.get('mfa'))
    return {'ok': True}

@app.post('/api/admin/exit')
async def admin_exit(request: Request, response: Response, user=Depends(admin)):
    await db.sessions.delete_many({'token_hash': user['session_hash']})
    await open_session(user, response, mfa=user.get('mfa'))
    return {'ok': True}

@app.get('/api/admin/audit')
async def admin_audit(user=Depends(admin)):
    rows = await db.audit.find({}, {'_id': 0, 'expires_at': 0}).sort('at', -1).to_list(300)
    names = {c['id']: c['name'] for c in await db.companies.find({}, {'_id': 0, 'id': 1, 'name': 1}).to_list(5000)}
    for r in rows: r['company'] = names.get(r.get('company_id'), '—')
    return rows

@app.get('/api/admin/errors')
async def admin_errors(user=Depends(admin)):
    return await db.errors.find({}, {'_id': 0, 'expires_at': 0}).sort('at', -1).to_list(100)
