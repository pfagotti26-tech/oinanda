"""O que precisa do dono ou do gestor agora: junta no Início as pendências que ficavam espalhadas em cada página."""
from datetime import timedelta
from fastapi import APIRouter, Depends
from core import db, now, managers, current_user
from whatsapp import aware

router = APIRouter()

def plural(n, um, varios): return um if n == 1 else varios

@router.get('/home/todo')
async def todo(user=Depends(managers)):
    cid = user['company_id']; out = []
    n = await db.wa_numbers.find_one({'company_id': cid}, {'_id': 0, 'alert': 1})
    if n and n.get('alert'):
        a = n['alert']
        soft = a.get('kind') == 'unverified'
        sent = soft and ((await db.companies.find_one({'id': cid}, {'_id': 0, 'biz_verif': 1}) or {}).get('biz_verif') or {}).get('status') == 'sent'
        if not sent: out.append({'k': 'wa_alert', 'kind': a.get('kind'), 'tone': 'warn' if soft else 'bad', 'n': 1, 'to': 'empresa', 'cta': 'Verificar empresa' if soft else 'Ver o que fazer', 'title': a['title'], 'sub': a['detail']})
    # perguntas que a Nanda não soube responder
    gaps = await db.ai_gaps.count_documents({'company_id': cid, 'status': 'open'})
    if gaps:
        top = await db.ai_gaps.find_one({'company_id': cid, 'status': 'open'}, {'_id': 0, 'q': 1}, sort=[('count', -1), ('last_at', -1)])
        out.append({'k': 'gaps', 'tone': 'warn', 'n': gaps, 'to': 'nanda', 'cta': 'Ensinar',
                    'title': f'{gaps} {plural(gaps, "pergunta que a Nanda não soube responder", "perguntas que a Nanda não soube responder")}',
                    'sub': f'Ex.: "{top["q"]}". Responda uma vez e ela passa a saber.' if top else 'Responda uma vez e ela passa a saber.'})
    # automações esperando modelo da Meta
    autos = await db.automations.find({'company_id': cid, 'active': True, 'template_id': {'$ne': None}}, {'_id': 0, 'name': 1, 'template_id': 1}).to_list(200)
    tpls = {t['id']: t for t in await db.templates.find({'company_id': cid, 'id': {'$in': [a['template_id'] for a in autos]}}, {'_id': 0}).to_list(200)}
    bad = [a for a in autos if (tpls.get(a['template_id']) or {}).get('status') == 'REJECTED']
    late = [a for a in autos if (tpls.get(a['template_id']) or {}).get('status') == 'PENDING' and aware(tpls[a['template_id']].get('created_at')) and now() - aware(tpls[a['template_id']]['created_at']) > timedelta(hours=24)]
    if bad:
        out.append({'k': 'tpl_bad', 'tone': 'bad', 'n': len(bad), 'to': 'automacoes', 'cta': 'Ajustar',
                    'title': f'A Meta recusou a mensagem de "{bad[0]["name"]}"' + (f' e de mais {len(bad) - 1}' if len(bad) > 1 else ''),
                    'sub': 'Enquanto isso ela só sai para quem falou com você nas últimas 24 h. Ajuste o texto e peça de novo.'})
    if late:
        out.append({'k': 'tpl_late', 'tone': 'warn', 'n': len(late), 'to': 'automacoes', 'cta': 'Ver',
                    'title': f'"{late[0]["name"]}" espera a Meta há mais de um dia' + (f' (e mais {len(late) - 1})' if len(late) > 1 else ''),
                    'sub': 'Costuma sair em horas. Enquanto isso ela só sai para quem falou com você nas últimas 24 h.'})
    # aviso do time no WhatsApp agora fica no guia Configurar a conta (setup.py): aqui só o que é problema
    # conversas que parecem robô de outro perfil
    from inbox import looks_auto
    since = now() - timedelta(days=30)
    cand = [c['id'] for c in await db.contacts.find({'company_id': cid, 'last_at': {'$gte': since}, 'internal': {'$ne': True}, 'bot_ok': {'$ne': True},
                                                      'sales_count': {'$not': {'$gt': 0}}}, {'_id': 0, 'id': 1}).to_list(2000)]
    by = {}
    for m in await db.messages.find({'company_id': cid, 'contact_id': {'$in': cand}, 'dir': {'$in': ['in', 'out']}}, {'_id': 0, 'contact_id': 1, 'dir': 1, 'text': 1, 'type': 1, 'by_id': 1}).to_list(20000):
        by.setdefault(m['contact_id'], []).append(m)
    from inbox import auto_held
    held = {c['id'] for c in await db.contacts.find({'company_id': cid, 'id': {'$in': cand}, 'auto_hold_at': {'$exists': True}}, {'_id': 0, 'id': 1, 'auto_hold_at': 1, 'last_in_at': 1, 'bot_ok': 1}).to_list(2000) if auto_held(c)}
    auto = len(held | {k for k, v in by.items() if looks_auto(v)})
    if auto:
        out.append({'k': 'auto', 'tone': 'info', 'n': auto, 'to': 'conversas', 'cta': 'Revisar',
                    'title': f'{auto} {plural(auto, "conversa parece", "conversas parecem")} mensagem automática de outro perfil',
                    'sub': 'Tire da base para não contar como cliente esperando nem atrapalhar os relatórios.'})
    # cliente sem resposta com a janela de 24 h fechada, e negociação parada (antes ficavam em Relatórios)
    from inbox import waiting as _is_waiting
    from channels import view, window_of
    closed = 0
    for c in await db.contacts.find({'company_id': cid, 'last_dir': 'in', 'last_in_at': {'$lte': now() - timedelta(hours=1)}, 'needs_human': {'$ne': True}}, {'_id': 0}).to_list(5000):
        if not _is_waiting(c): continue
        v = view(c); w = window_of(v.get('channel') or 'whatsapp'); li = aware(v.get('last_in_at'))
        if w and li and now() - li >= w: closed += 1
    if closed:
        out.append({'k': 'closed', 'tone': 'bad', 'n': closed, 'to': 'conversas', 'filter': 'waiting', 'cta': 'Ver',
                    'title': f'{closed} {plural(closed, "cliente ficou", "clientes ficaram")} sem resposta e a janela de 24 h fechou',
                    'sub': 'No WhatsApp, só com modelo aprovado pela Meta. No Instagram, só se a pessoa escrever de novo.'})
    from funnel import stages_for
    open_ids = [x['id'] for x in await stages_for(user['company']) if x['kind'] == 'open']
    stale = await db.contacts.count_documents({'company_id': cid, 'stage': {'$in': open_ids[1:]}, 'last_at': {'$lte': now() - timedelta(days=3)}}) if len(open_ids) > 1 else 0
    if stale:
        out.append({'k': 'stale', 'tone': 'warn', 'n': stale, 'to': 'funil', 'filter': 'stale', 'cta': 'Ver',
                    'title': f'{stale} {plural(stale, "negociação parada", "negociações paradas")} há 3 dias ou mais',
                    'sub': 'Já passaram da primeira etapa do funil e ninguém falou com elas.'})
    order = {'bad': 0, 'warn': 1, 'info': 2}
    return sorted(out, key=lambda x: order[x['tone']])


@router.get('/home/pulse')
async def pulse(user=Depends(current_user)):
    """Números do Início no celular. Dono e gestor veem a empresa; atendente vê só o que é dele."""
    from datetime import datetime
    from agenda import tz_of
    from inbox import waiting as is_waiting
    from channels import view, window_of
    from funnel import stages_for
    cid, co = user['company_id'], user['company']
    mine = user['role'] not in ('owner', 'manager')
    tz = tz_of(co); t = now(); lt = t.astimezone(tz)
    day0 = lt.replace(hour=0, minute=0, second=0, microsecond=0); day1 = day0 + timedelta(days=1)
    m0 = day0.replace(day=1)
    pm0 = (m0 - timedelta(days=1)).replace(day=1)
    pm_same = min(pm0 + (lt - m0), m0)  # mesmo ponto do mês passado
    me_q = {'assigned_to': user['id']} if mine else {}
    out = {'mine': mine}
    # conversas com a janela de 24 h fechando nas próximas 3 h
    closing = 0
    for c in await db.contacts.find({'company_id': cid, 'last_dir': 'in', **me_q, 'last_in_at': {'$gte': t - timedelta(hours=24)}}, {'_id': 0}).to_list(5000):
        if not is_waiting(c): continue
        v = view(c); w = window_of(v.get('channel') or 'whatsapp'); li = aware(v.get('last_in_at'))
        if w and li and timedelta(0) < (li + w) - t <= timedelta(hours=3): closing += 1
    out['closing'] = closing
    # novos contatos hoje e quantos vieram de anúncio
    if not mine:
        nq = {'company_id': cid, 'created_at': {'$gte': day0}, 'source': {'$ne': 'importado'}, 'internal': {'$ne': True}}
        out['new'] = await db.contacts.count_documents(nq)
        out['new_ad'] = await db.contacts.count_documents({**nq, '$or': [{'source': 'anuncio'}, {'ad': {'$exists': True}}]})
        # no mês: contatos novos (e o mesmo ponto do mês passado) e horários marcados
        mq = {**nq, 'created_at': {'$gte': m0, '$lt': day1}}
        out['new_month'] = await db.contacts.count_documents(mq)
        out['new_month_ad'] = await db.contacts.count_documents({**mq, '$or': [{'source': 'anuncio'}, {'ad': {'$exists': True}}]})
        pnm = await db.contacts.count_documents({**nq, 'created_at': {'$gte': pm0, '$lt': pm_same}})
        out['new_month_delta'] = round(100 * (out['new_month'] - pnm) / pnm) if pnm else None
        aq_m = {'company_id': cid, 'created_at': {'$gte': m0, '$lt': day1}, 'status': {'$ne': 'canceled'}}
        out['appts_month'] = await db.appointments.count_documents(aq_m)
        out['appts_month_nanda'] = await db.appointments.count_documents({**aq_m, 'by': {'$regex': r'\(IA\)$'}})
        # retornos do procedimento vencendo (sem horário marcado)
        try:
            import returns
            out['returns_week'], out['returns_value'] = returns.week_summary(await returns.compute(co))
        except Exception:
            out['returns_week'], out['returns_value'] = 0, 0
    # vendas: hoje, mês e o mesmo ponto do mês passado
    sq = {'company_id': cid, 'status': 'ok', 'imported': {'$ne': True}, **({'sellers.user_id': user['id']} if mine else {})}
    async def tot(a, b):
        rs = await db.sales.find({**sq, 'date': {'$gte': a, '$lt': b}}, {'_id': 0, 'total': 1}).to_list(50000)
        return round(sum(r.get('total') or 0 for r in rs), 2), len(rs)
    out['sales_today'], out['sales_today_n'] = await tot(day0, day1)
    out['sales_month'], out['sales_month_n'] = await tot(m0, day1)
    prev, _ = await tot(pm0, pm_same)
    out['sales_delta'] = round(100 * (out['sales_month'] - prev) / prev) if prev else None
    # em negociação no funil e negociações paradas
    stages = await stages_for(co)
    open_ids = [s['id'] for s in stages if s['kind'] == 'open']
    neg = await db.contacts.find({'company_id': cid, 'stage': {'$in': open_ids[1:]}, **me_q}, {'_id': 0, 'value': 1, 'last_at': 1}).to_list(20000) if len(open_ids) > 1 else []
    out['open_n'] = len(neg); out['open_value'] = round(sum(c.get('value') or 0 for c in neg), 2)
    st = [c for c in neg if aware(c.get('last_at')) and aware(c['last_at']) <= t - timedelta(days=3)]
    out['stale_n'] = len(st); out['stale_value'] = round(sum(c.get('value') or 0 for c in st), 2)
    # Pix ou boleto gerado na plataforma de pagamento e ainda não pago (últimos 3 dias)
    if not mine:
        pe = await db.checkout_events.find({'company_id': cid, 'kind': 'pending', 'resolved': {'$ne': True}, 'at': {'$gte': t - timedelta(days=3)}}, {'_id': 0, 'value': 1}).to_list(2000)
        out['pay_n'] = len(pe); out['pay_value'] = round(sum(p.get('value') or 0 for p in pe), 2)
    # pós-venda: clientes na coluna "A contatar"
    oq = {'company_id': cid, 'stage_id': 'todo', 'closed_at': None, **({'assigned_to': {'$in': [None, user['id']]}} if mine else {})}
    out['comeback'] = await db.opps.count_documents(oq)
    # clientes quentes esperando resposta do time (a Nanda passou ou está em copiloto)
    import temperature
    hq = {'company_id': cid, 'temp': 'quente', 'last_dir': 'in', **({'assigned_to': {'$in': [None, user['id']]}} if mine else {})}
    out['hot_waiting'] = sum(1 for c in await db.contacts.find(hq, {'_id': 0}).to_list(2000) if is_waiting(c) and temperature.effective(c)[0] == 'quente')
    # o que a Nanda fez hoje
    if not mine:
        outs = await db.messages.find({'company_id': cid, 'dir': 'out', 'by': {'$regex': r'\(IA\)$'}, 'at': {'$gte': day0}}, {'_id': 0, 'contact_id': 1}).to_list(20000)
        out['nanda_people'] = len({m['contact_id'] for m in outs})
        out['nanda_appts'] = await db.appointments.count_documents({'company_id': cid, 'by': {'$regex': r'\(IA\)$'}, 'created_at': {'$gte': day0}})
        # conversas esperando sem ninguém responsável e gente do time ausente
        unas = 0
        for c in await db.contacts.find({'company_id': cid, 'last_dir': 'in', 'assigned_to': None, 'needs_human': True}, {'_id': 0}).to_list(5000):
            if is_waiting(c): unas += 1
        out['unassigned'] = unas
        out['away'] = await db.users.count_documents({'company_id': cid, 'active': True, 'away': True})
    # próximo horário de hoje (atendente: só os da agenda dela)
    aq = {'company_id': cid, 'status': {'$in': ['scheduled', 'confirmed', 'arrived', 'in_service']}, 'start': {'$gte': t - timedelta(minutes=30), '$lt': day1}}
    if mine:
        s = await db.agenda_settings.find_one({'company_id': cid}, {'_id': 0, 'pros': 1}) or {}
        pids = [p['id'] for p in s.get('pros') or [] if p.get('user_id') == user['id']]
        aq['pro_id'] = {'$in': pids}
    aps = await db.appointments.find(aq, {'_id': 0, 'start': 1, 'contact_name': 1, 'service_name': 1, 'pro_name': 1, 'status': 1}).sort('start', 1).to_list(200)
    out['appts_left'] = len(aps)
    if aps:
        a = aps[0]
        out['next'] = {'start': aware(a['start']).isoformat(), 'name': a.get('contact_name') or '', 'service': a.get('service_name') or '', 'pro': a.get('pro_name') or '', 'confirmed': a.get('status') == 'confirmed'}
    return out
