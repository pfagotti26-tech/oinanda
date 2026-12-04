"""Configurar a conta: um guia só, em etapas, que confere sozinho nos dados o que já foi feito."""
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from datetime import timedelta
from core import db, current_user, now
from whatsapp import aware

router = APIRouter()

STAGES = [
    (1, 'Deixar a conta pronta', 'O essencial para a Nanda atender os seus clientes.'),
    (2, 'Deixar ainda melhor', 'Quando quiser, com a Nanda já atendendo.'),
]
AGENDA_SEGS = {'clinica', 'salao', 'studio', 'escola', 'servicos'}
PAY_SEGS = {'loja', 'lancamento'}

# chave, etapa, título, por que importa, minutos, texto do "pular", rota, ação, botão
STEPS = [
    ('contar', 1, 'Contar sobre o seu negócio', 'O que você faz, preços, horário e onde fica. É a base de tudo que a Nanda fala.', 3, 'Pular por agora', '', 'ensinar', 'Contar agora'),
    ('testar', 1, 'Testar a Nanda', 'Pergunte como se fosse um cliente e corrija o que não ficar bom.', 1, 'Pular teste', '', 'testar', 'Testar agora'),
    ('regras', 2, 'Quando a Nanda chama você', 'As situações em que ela passa a conversa para você, e o que ela nunca faz.', 2, 'Pular por agora', 'nanda', 'regras', 'Definir'),
    ('whatsapp', 1, 'Ligar a Nanda no WhatsApp', 'Seu número continua o mesmo. Os 7 dias grátis começam aqui, sem cartão.', 10, 'Fazer depois', '', 'conectar', 'Ligar agora'),
    ('teste', 1, 'Primeiro teste de verdade', 'Mande um "oi" do seu celular pessoal e veja a Nanda responder.', 1, 'Pular teste', '', 'teste', 'Fazer o teste'),
    ('time', 2, 'Chamar o seu time', 'Cada pessoa com o próprio acesso, e quem atende na agenda.', 2, 'Trabalho sozinho', 'equipe', '', 'Adicionar pessoa'),
    ('plataformas', 2, 'Conectar sua plataforma de pagamento', 'Venda aprovada entra sozinha, e quem parou no pagamento é chamado de volta.', 5, 'Não uso', 'empresa', '', 'Conectar'),
    ('lembretes', 2, 'Ligar os lembretes prontos', 'Confirmação, retomada e fora do horário, já escritos para o seu ramo.', 1, 'Agora não', 'automacoes', '', 'Ver lembretes'),
    ('instagram', 2, 'Conectar o Instagram', 'As mensagens do Direct chegam junto com as do WhatsApp.', 3, 'Não uso Instagram', 'empresa', '', 'Conectar'),
    ('gagenda', 2, 'Ligar a sua agenda', 'Google, Outlook ou iPhone: seus compromissos bloqueiam horários e você vê tudo num lugar só.', 2, 'Não uso', 'agenda', 'gagenda', 'Conectar'),
    ('push', 2, 'Receber os avisos no celular', 'Cliente esperando e conversa passada para você, mesmo com o Oi Nanda fechado.', 1, 'Agora não', '', 'push', 'Ligar avisos'),
    ('aviso_wa', 2, 'Aviso do time no WhatsApp', 'Quando a Nanda passar um cliente, quem vai atender fica sabendo na hora.', 2, 'Não preciso', 'equipe', 'aviso', 'Ativar o aviso'),
    ('produtos', 2, 'Revisar produtos e serviços', 'Preço certo na venda, no comprovante e nos relatórios.', 3, 'Agora não', 'vendas', 'catalogo', 'Abrir'),
    ('meta', 2, 'Criar a primeira meta', 'O time vê quanto falta e quanto precisa vender por dia.', 2, 'Agora não', 'metas', 'meta', 'Criar meta'),
    ('voz', 2, 'Ligar a voz da Nanda', 'Quando o cliente manda áudio, ela responde em áudio.', 1, 'Agora não', 'nanda', '', 'Ouvir e ligar'),
]
KEYS = {s[0] for s in STEPS}

# as 10 perguntas que mais chegam em cada ramo, e como saber se a Nanda já tem a resposta (no que o dono ensinou)
Q_BASE = [('Quanto custa?', 'preco'), ('Qual o horário de vocês?', 'horario'), ('Onde fica?', 'endereco'), ('Quais as formas de pagamento?', 'pagamento'), ('Parcela?', 'parcela')]
COVER = {
    'clinica': [('Tem horário essa semana?', 'agendar'), ('Aceita convênio?', 'convenio'), ('A avaliação é paga?', 'avaliacao'), ('Quanto tempo demora?', 'duracao'), ('Tem estacionamento?', 'estacionamento')],
    'salao': [('Tem horário hoje?', 'agendar'), ('Quanto tempo demora?', 'duracao'), ('Tem combo ou pacote?', 'pacote'), ('Atende homem?', 'publico'), ('Tem estacionamento?', 'estacionamento')],
    'studio': [('Tem aula experimental?', 'experimental'), ('Quais os planos?', 'planos'), ('Que horas tem aula?', 'agendar'), ('Precisa de avaliação?', 'avaliacao'), ('Tem estacionamento?', 'estacionamento')],
    'imobiliaria': [('Ainda está disponível?', 'imoveis'), ('Dá para visitar?', 'visita'), ('Quais documentos precisa?', 'documentos'), ('Aceita pet?', 'pet'), ('Tem vaga de garagem?', 'garagem')],
    'loja': [('Tem no meu tamanho?', 'tamanho'), ('Quanto é o frete?', 'frete'), ('Em quanto tempo chega?', 'entrega'), ('Posso trocar?', 'troca'), ('Tem desconto?', 'pacote')],
    'lancamento': [('Para quem é o curso?', 'publico'), ('Tem garantia?', 'garantia'), ('Por quanto tempo tenho acesso?', 'acesso'), ('Tem certificado?', 'certificado'), ('Tem suporte?', 'suporte')],
    'restaurante': [('Faz entrega?', 'entrega'), ('Qual a taxa de entrega?', 'frete'), ('Tem cardápio?', 'cardapio'), ('Quanto tempo demora?', 'duracao'), ('Aceita reserva?', 'agendar')],
}
KW = {
    'preco': r'r\$\s?\d', 'horario': r'hor[aá]rio|abr(e|imos)|segunda|seg\.? a|das \d', 'endereco': r'\brua\b|\bav\.|avenida|alameda|travessa|endere[çc]o|fica (na|no|em)|bairro',
    'pagamento': r'\bpix\b|cart[aã]o|boleto|dinheiro|d[eé]bito', 'parcela': r'parcel|\d+\s?x\b|sem juros', 'agendar': r'agend|marcar|hor[aá]rio livre|encaixe',
    'convenio': r'conv[eê]nio|plano de sa[uú]de|particular', 'avaliacao': r'avalia[çc][aã]o', 'duracao': r'\d+\s?(min|minutos|h\b|hora)', 'estacionamento': r'estaciona|manobrista|\bvaga',
    'pacote': r'pacote|combo|desconto|promo', 'publico': r'masculin|feminin|homem|homens|para quem|iniciante|come[çc]ando', 'experimental': r'experimental|aula gr[aá]tis|primeira aula',
    'planos': r'plano|mensal|trimestral|semestral|anual', 'imoveis': r'apartamento|casa|im[oó]vel|dormit|quarto|m²|m2', 'visita': r'visita', 'documentos': r'document|fiador|cau[çc][aã]o|seguro.fian|holerite',
    'pet': r'\bpet\b|animal|cachorro|gato', 'garagem': r'\bvaga|garagem', 'tamanho': r'tamanho|\bpp\b|\bgg\b|numera[çc]|\b(p|m|g)\b,', 'frete': r'frete|taxa de entrega',
    'entrega': r'entrega|envio|prazo|dias [uú]teis|chega', 'troca': r'troca|devolu', 'garantia': r'garantia|reembolso', 'acesso': r'acesso|vital[ií]cio|\d+ (meses|ano)',
    'certificado': r'certificado', 'suporte': r'suporte|tirar d[uú]vida|comunidade|grupo', 'cardapio': r'card[aá]pio|menu|sabores|pizza|prato',
}

async def coverage(company):
    import re
    cid = company['id']; seg = company.get('segment') or 'outro'
    ai = await db.ai_settings.find_one({'company_id': cid}, {'_id': 0}) or {}
    prods = await db.products.find({'company_id': cid, 'active': {'$ne': False}}, {'_id': 0, 'name': 1, 'price': 1}).to_list(500)
    ag = await db.agenda_settings.find_one({'company_id': cid}, {'_id': 0, 'hours_set': 1, 'services': 1, 'nanda_books': 1}) or {}
    text = '\n'.join(str(ai.get(k) or '') for k in ('about', 'offer', 'knowledge', 'faq', 'rules', 'goal', 'qualify')).lower()
    text += '\n' + '\n'.join(p.get('name') or '' for p in prods).lower()
    have = lambda k: bool(re.search(KW[k], text))
    extra = {'preco': any((p.get('price') or 0) > 0 for p in prods), 'horario': bool(ag.get('hours_set') or ai.get('hours_grid')),
             'agendar': bool(ag.get('nanda_books') and ag.get('services'))}
    qs = Q_BASE + COVER.get(seg, [('Faz orçamento?', 'pacote'), ('Atende no fim de semana?', 'horario'), ('Quanto tempo leva?', 'duracao'), ('Tem garantia?', 'garantia'), ('Faz entrega?', 'entrega')])
    items = [{'q': q, 'k': k, 'ok': bool(extra.get(k)) or have(k)} for q, k in qs]
    known = sum(i['ok'] for i in items)
    return {'known': known, 'total': len(items), 'missing': [i['q'] for i in items if not i['ok']], 'items': items}

async def status(user):
    cid = user['company_id']; c = user['company']; seg = c.get('segment') or 'outro'
    from billing import limits
    lim = limits(c); feats = set(lim.get('features') or [])
    ai = await db.ai_settings.find_one({'company_id': cid}, {'_id': 0}) or {}
    filled = lambda *k: any(str(ai.get(x) or '').strip() for x in k)
    ag = await db.agenda_settings.find_one({'company_id': cid}, {'_id': 0, 'hours_set': 1, 'pros': 1}) or {}
    wa = await db.wa_numbers.find_one({'company_id': cid}, {'_id': 0, 'connected_at': 1, 'last_in_at': 1})
    team = await db.users.find({'company_id': cid, 'active': True}, {'_id': 0, 'wa_notify': 1, 'wa_phone': 1}).to_list(500)
    precos = filled('offer', 'knowledge') or bool(await db.products.find_one({'company_id': cid, 'price': {'$gt': 0}}, {'_id': 1}))
    am = c.get('automsg') or {}
    cov = await coverage(c); ck = {i['k'] for i in cov['items'] if i['ok']}
    done = {
        'contar': filled('about') and 'preco' in ck and 'horario' in ck,
        'testar': bool(c.get('setup_tested') or wa),
        'regras': filled('handoff', 'rules'),
        'whatsapp': bool(wa),
        'teste': bool(wa and wa.get('last_in_at')),
        'time': len(team) > 1,
        'plataformas': bool(await db.checkout_hooks.find_one({'company_id': cid}, {'_id': 1})),
        'lembretes': bool(await db.automations.find_one({'company_id': cid, 'active': True}, {'_id': 1})) or any((am.get(k) or {}).get('on') for k in ('welcome', 'away')),
        'instagram': bool(await db.ig_accounts.find_one({'company_id': cid}, {'_id': 1})),
        'gagenda': bool(await db.google_accounts.find_one({'company_id': cid}, {'_id': 1}) or await db.ical_links.find_one({'company_id': cid, '$or': [{'ics_in': {'$exists': True}}, {'ics_out': {'$exists': True}}]}, {'_id': 1})),
        'push': bool(await db.push_subs.find_one({'user_id': user['id']}, {'_id': 1})),
        'aviso_wa': (c.get('alert_tpl') or {}).get('status') == 'APPROVED' and any(u.get('wa_notify') and u.get('wa_phone') for u in team),
        'produtos': bool(await db.products.find_one({'company_id': cid, 'created_by': {'$exists': True}}, {'_id': 1})) or precos,
        'meta': bool(await db.goals.find_one({'company_id': cid}, {'_id': 1})),
        'voz': bool(ai.get('voice_reply')),
    }
    has_team = str(c.get('team_size') or '') not in ('', '1') or len(team) > 1
    show = {'time': has_team, 'plataformas': seg in PAY_SEGS, 'gagenda': seg in AGENDA_SEGS, 'aviso_wa': has_team, 'meta': 'metas' in feats,
            'teste': True, 'produtos': True}
    skip = set(c.get('setup_skip') or [])
    # medir onde as pessoas param: grava a primeira vez que cada passo fica pronto
    seen = set(c.get('setup_done_seen') or [])
    new = [k for k, v in done.items() if v and k not in seen]
    if new:
        await db.companies.update_one({'id': cid}, {'$addToSet': {'setup_done_seen': {'$each': new}}})
        await db.setup_events.insert_many([{'company_id': cid, 'key': k, 'ev': 'done', 'at': now()} for k in new])
    steps = [{'key': k, 'stage': st, 'title': t, 'why': w, 'mins': m, 'can_skip': True, 'skip_label': sl, 'to': to, 'act': act, 'cta': cta,
              'done': done[k], 'skipped': k in skip and not done[k]} for (k, st, t, w, m, sl, to, act, cta) in STEPS if show.get(k, True)]
    core = [s for s in steps if s['stage'] == 1]
    live = [s for s in core if not s['skipped']]
    cd = sum(s['done'] for s in live); ct = len(live)
    more = [s for s in steps if s['stage'] == 2 and not s['skipped']]
    stages = [{'n': 1, 'name': STAGES[0][1], 'sub': STAGES[0][2], 'done': cd, 'total': ct},
              {'n': 2, 'name': STAGES[1][1], 'sub': STAGES[1][2], 'done': sum(s['done'] for s in more), 'total': len(more)}]
    pct = round(100 * cd / ct) if ct else 100
    return {'core': core, 'core_done': cd, 'core_total': ct, 'core_pct': pct, 'core_ready': all(s['done'] or s['skipped'] for s in core),
            'steps': steps, 'stages': stages, 'done': cd, 'total': ct, 'pct': pct,
            'ready': all(s['done'] or s['skipped'] for s in core), 'hidden': bool(c.get('setup_hidden')),
            'cover': cov, 'ready_seen': bool(c.get('setup_ready_seen')), 'nudge': nudge(c, core),
            'home_seen': home_seen(c), 'draft': {k: v.get('data') for k, v in (c.get('setup_draft') or {}).items() if isinstance(v, dict)}}

def home_seen(c):
    """Já passou pelo Início antes? Vale para a conta, em qualquer aparelho. Contas criadas há mais de 1 hora já viram o Início no cadastro."""
    if c.get('setup_home_seen'): return True
    ca = aware(c.get('created_at'))
    return bool(ca and now() - ca > timedelta(hours=1))

NUDGE_DAYS, NUDGE_AGAIN = 3, 7

def nudge(c, core):
    """Passo do essencial pulado há uns dias e ainda não feito: um lembrete discreto no Início (some por 7 dias ao dispensar)."""
    last = aware(c.get('setup_nudge_at'))
    if last and now() - last < timedelta(days=NUDGE_AGAIN): return None
    at = c.get('setup_skip_at') or {}
    for s in core:
        t = aware(at.get(s['key']))
        if s['skipped'] and t and now() - t >= timedelta(days=NUDGE_DAYS): return {'key': s['key'], 'title': s['title'], 'mins': s['mins'], 'cta': s['cta']}
    return None

def managers_only(user):
    if user['role'] not in ('owner', 'manager'): raise HTTPException(403, 'Só o dono ou um gestor configura a conta.')

async def agent_status(user):
    """Quem foi convidado para atender: só os passos dela, sem nada da configuração da empresa."""
    cid, uid_ = user['company_id'], user['id']; c = user['company']
    me = await db.users.find_one({'id': uid_}, {'_id': 0, 'wa_notify': 1, 'wa_phone': 1, 'setup_hidden': 1}) or {}
    defs = [('push', 'Ligar os avisos no celular', 'Mensagem nova e cliente transferido para você, mesmo com o Oi Nanda fechado.', 1, '', 'push', 'Ligar avisos',
             bool(await db.push_subs.find_one({'user_id': uid_}, {'_id': 1})))]
    if (c.get('alert_tpl') or {}).get('status') == 'APPROVED':
        defs.append(('aviso_wa', 'Receber aviso no seu WhatsApp', 'Quando a Nanda ou alguém do time passar um cliente para você.', 1, '', 'me', 'Cadastrar meu WhatsApp', bool(me.get('wa_notify') and me.get('wa_phone'))))
    defs += [('responder', 'Responder o primeiro cliente', 'Abra Conversas, escolha quem espera há mais tempo e responda.', 2, 'conversas', '', 'Abrir conversas',
              bool(await db.messages.find_one({'company_id': cid, 'dir': 'out', 'by_id': uid_}, {'_id': 1}))),
             ('rapida', 'Usar uma resposta rápida', 'Na conversa, digite / e escolha. O texto entra pronto, com o nome do cliente.', 1, 'conversas', 'rapida', 'Experimentar',
              bool(await db.quick_used.find_one({'company_id': cid, 'user_id': uid_}, {'_id': 1}))),
             ('venda', 'Registrar uma venda', 'Fechou? Registre para contar na sua comissão e nas suas metas.', 1, '', 'venda', 'Registrar venda',
              bool(await db.sales.find_one({'company_id': cid, 'created_by': uid_}, {'_id': 1})))]
    steps = [{'key': k, 'stage': 1, 'title': t, 'why': w, 'mins': m, 'can_skip': False, 'skip_label': '', 'to': to, 'act': act, 'cta': cta, 'done': d, 'skipped': False}
             for (k, t, w, m, to, act, cta, d) in defs]
    nd = sum(s['done'] for s in steps)
    return {'steps': steps, 'stages': [{'n': 1, 'name': 'Seus primeiros passos', 'sub': 'Para atender bem desde o primeiro dia.', 'done': nd, 'total': len(steps)}],
            'done': nd, 'total': len(steps), 'pct': round(100 * nd / len(steps)), 'ready': False, 'hidden': bool(me.get('setup_hidden')), 'agent': True}

@router.get('/setup')
async def get_setup(user=Depends(current_user)):
    if user['role'] not in ('owner', 'manager'): return await agent_status(user)
    return await status(user)

class SkipIn(BaseModel):
    key: str
    skip: bool = True

@router.post('/setup/skip')
async def skip_step(body: SkipIn, user=Depends(current_user)):
    managers_only(user)
    if body.key not in KEYS: raise HTTPException(400, 'Passo desconhecido.')
    op = '$addToSet' if body.skip else '$pull'
    await db.companies.update_one({'id': user['company_id']}, {op: {'setup_skip': body.key}, **({'$set': {f'setup_skip_at.{body.key}': now()}} if body.skip else {'$unset': {f'setup_skip_at.{body.key}': 1}})})
    if body.skip: await db.setup_events.insert_one({'company_id': user['company_id'], 'key': body.key, 'ev': 'skip', 'at': now()})
    user['company'] = await db.companies.find_one({'id': user['company_id']}, {'_id': 0})
    return await status(user)

class HideIn(BaseModel):
    hidden: bool = True

@router.post('/setup/hide')
async def hide(body: HideIn, user=Depends(current_user)):
    if user['role'] not in ('owner', 'manager'):
        await db.users.update_one({'id': user['id']}, {'$set': {'setup_hidden': body.hidden}})
        return await agent_status(user)
    await db.companies.update_one({'id': user['company_id']}, {'$set': {'setup_hidden': body.hidden}})
    user['company'] = await db.companies.find_one({'id': user['company_id']}, {'_id': 0})
    return await status(user)


@router.post('/setup/ready_seen')
async def ready_seen(user=Depends(current_user)):
    managers_only(user)
    await db.companies.update_one({'id': user['company_id']}, {'$set': {'setup_ready_seen': now()}})
    return {'ok': True}

@router.post('/setup/tested')
async def mark_tested(user=Depends(current_user)):
    """Passo 2 da configuração: a pessoa testou a Nanda e seguiu."""
    managers_only(user)
    await db.companies.update_one({'id': user['company_id']}, {'$set': {'setup_tested': now()}})
    return {'ok': True}


@router.post('/setup/home_seen')
async def mark_home_seen(user=Depends(current_user)):
    await db.companies.update_one({'id': user['company_id'], 'setup_home_seen': {'$exists': False}}, {'$set': {'setup_home_seen': now()}})
    return {'ok': True}


DRAFT_KEYS = {'contar'}

class DraftIn(BaseModel):
    key: str
    data: dict

@router.put('/setup/draft')
async def put_draft(body: DraftIn, user=Depends(current_user)):
    """Guarda o que a pessoa já preencheu num passo, para continuar de onde parou em qualquer aparelho."""
    managers_only(user)
    if body.key not in DRAFT_KEYS: raise HTTPException(400, 'Passo inválido.')
    import json
    if len(json.dumps(body.data, default=str)) > 60000: raise HTTPException(413, 'Rascunho grande demais.')
    await db.companies.update_one({'id': user['company_id']}, {'$set': {f'setup_draft.{body.key}': {'data': body.data, 'at': now()}}})
    return {'ok': True}

@router.delete('/setup/draft/{key}')
async def del_draft(key: str, user=Depends(current_user)):
    managers_only(user)
    await db.companies.update_one({'id': user['company_id']}, {'$unset': {f'setup_draft.{key}': ''}})
    return {'ok': True}


@router.post('/setup/nudge_off')
async def nudge_off(user=Depends(current_user)):
    managers_only(user)
    await db.companies.update_one({'id': user['company_id']}, {'$set': {'setup_nudge_at': now()}})
    return {'ok': True}

async def funnel(days=90):
    """Para o admin: de quem criou conta nos últimos dias, quantos fizeram e quantos pularam cada passo."""
    since = now() - timedelta(days=days)
    cos = await db.companies.find({'created_at': {'$gte': since}}, {'_id': 0, 'id': 1, 'setup_done_seen': 1, 'setup_skip': 1}).to_list(20000)
    n = len(cos); out = []
    for (k, st, t, *_r) in STEPS:
        d = sum(1 for c in cos if k in (c.get('setup_done_seen') or []))
        sk = sum(1 for c in cos if k in (c.get('setup_skip') or []) and k not in (c.get('setup_done_seen') or []))
        out.append({'key': k, 'stage': st, 'title': t, 'done': d, 'skipped': sk, 'pending': n - d - sk})
    return {'accounts': n, 'days': days, 'steps': out}
