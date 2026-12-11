"""Resultados dos produtos de revenda: quanto vendeu, lucro, de onde veio (indicação, reposição, balcão), profissionais e ranking.

Venda = venda não cancelada com itens do tipo "produto". Custo: o dos lotes de onde a venda saiu (stock_out);
sem lote, o último custo do produto; sem nenhum, o item entra sem custo (fica fora da margem e o produto pede "informar custo").
Origem: venda ligada a um pedido de cuidados pós (care_id) é "indicação" ou "reposição" conforme o pedido; venda de um produto
que teve aviso de reposição enviado nos 30 dias antes também é "reposição"; o resto é "balcão".
Comissão por profissional: a do módulo de comissão (commissions._calc), só das vendas que nasceram da indicação dela.
"""
from datetime import timedelta, datetime, time as dtime
from typing import Literal
from fastapi import APIRouter, Depends
from core import db, now, current_user
from whatsapp import aware

router = APIRouter()
MES = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro', 'outubro', 'novembro', 'dezembro']


def _range(company, per):
    import agenda
    tz = agenda.tz_of(company); t = now().astimezone(tz)
    m0 = datetime.combine(t.date().replace(day=1), dtime(0), tz)
    if per == 'last':
        e = m0; s = datetime.combine((m0 - timedelta(days=1)).date().replace(day=1), dtime(0), tz)
        ps = datetime.combine((s - timedelta(days=1)).date().replace(day=1), dtime(0), tz); pe = s
        label = MES[s.month - 1]
    elif per == '90':
        e = now(); s = e - timedelta(days=90); ps, pe = s - timedelta(days=90), s; label = 'últimos 90 dias'
    else:
        s, e = m0, now(); days = (e - s).total_seconds()
        pe = datetime.combine((m0 - timedelta(days=1)).date().replace(day=1), dtime(0), tz)
        ps, pe = pe, pe + timedelta(seconds=days)  # mesmo pedaço do mês passado
        label = MES[s.month - 1]
    return s, e, ps, pe, label, tz


def _paid(it):
    return it.get('total') if it.get('total') is not None else (it.get('qty') or 1) * (it.get('price') or 0) - (it.get('discount') or 0)


async def _sales(cid, prods, s, e):
    return [x for x in await db.sales.find({'company_id': cid, 'status': {'$ne': 'cancelled'}, 'date': {'$gte': s, '$lt': e}, 'items.product_id': {'$in': list(prods)}}, {'_id': 0}).to_list(20000)]


@router.get('/products/results')
async def results(per: Literal['month', 'last', '90'] = 'month', user=Depends(current_user)):
    company = user['company']; cid = company['id']
    s, e, ps, pe, label, tz = _range(company, per)
    prods = {p['id']: p for p in await db.products.find({'company_id': cid, 'kind': 'produto'}, {'_id': 0}).to_list(1000)}
    if not prods: return {'empty': True}
    lots = {l['id']: l for l in await db.stock_lots.find({'company_id': cid}, {'_id': 0, 'id': 1, 'cost': 1}).to_list(20000)}
    sales = await _sales(cid, prods, s, e)
    prev = await _sales(cid, prods, ps, pe)
    care = {o['sale_id']: o for o in await db.care_orders.find({'company_id': cid, 'sale_id': {'$in': [x['id'] for x in sales]}}, {'_id': 0}).to_list(5000)}
    rmsgs = await db.restock_msgs.find({'company_id': cid, 'status': 'sent', 'sent_at': {'$gte': s - timedelta(days=30), '$lt': e}}, {'_id': 0, 'contact_id': 1, 'product_id': 1, 'sent_at': 1}).to_list(10000)
    rset = {}
    for m in rmsgs: rset.setdefault((m['contact_id'], m['product_id']), []).append(aware(m['sent_at']))
    tot = cost = cost_base = 0.0; origin = {'kit': [0.0, 0], 'rep': [0.0, 0], 'desk': [0.0, 0]}; rep_people = set()
    per_p = {}
    days = {}
    for x in sales:
        d = aware(x['date']); o = care.get(x['id'])
        src = ('rep' if o.get('source') == 'restock' else 'kit') if o else None
        out = x.get('stock_out') or {}
        val_sale = 0.0; by_src = {}
        for it in x.get('items') or []:
            pid = it.get('product_id')
            if pid not in prods: continue
            v = _paid(it) or 0; q = it.get('qty') or 1
            if not src and any(t <= d and d - t <= timedelta(days=30) for t in rset.get((x['contact_id'], pid), [])): isrc = 'rep'
            else: isrc = src or 'desk'
            origin[isrc][0] += v; by_src[isrc] = by_src.get(isrc, 0) + v
            if isrc == 'rep': rep_people.add(x['contact_id'])
            rec = out.get(pid) or {}
            c = sum((lots.get(l, {}).get('cost') or 0) * qq for l, qq in rec.get('lots') or [] if lots.get(l, {}).get('cost') is not None)
            covered = sum(qq for l, qq in rec.get('lots') or [] if lots.get(l, {}).get('cost') is not None)
            lc = prods[pid].get('last_cost')
            if covered < q and lc is not None: c += lc * (q - covered); covered = q
            pp = per_p.setdefault(pid, {'units': 0, 'value': 0.0, 'cost': 0.0, 'cost_base': 0.0})
            pp['units'] += q; pp['value'] += v
            if covered >= q:
                pp['cost'] += c; pp['cost_base'] += v; cost += c; cost_base += v
            tot += v; val_sale += v
        if by_src: origin[max(by_src, key=by_src.get)][1] += 1  # a venda conta na origem que trouxe mais valor
        if val_sale:
            k = d.astimezone(tz).date().isoformat(); days[k] = days.get(k, 0) + val_sale
    prev_tot = sum(_paid(it) or 0 for x in prev for it in x.get('items') or [] if it.get('product_id') in prods)
    margin = round(100 * (cost_base - cost) / cost_base) if cost_base else None
    profit = round(cost_base - cost, 2) if cost_base else None
    # funil
    co = await db.care_orders.find({'company_id': cid, 'created_at': {'$gte': s, '$lt': e}, 'status': {'$ne': 'review'}}, {'_id': 0}).to_list(10000)
    def fun(rows):
        sent = [r for r in rows if r['status'] != 'unsent']
        ans = [r for r in sent if r['status'] in ('pickup', 'delivery', 'ask_addr', 'declined', 'sold')]
        return {'sent': len(sent), 'answered': len(ans), 'bought': len([r for r in sent if r['status'] == 'sold'])}
    kit_rows = [r for r in co if r.get('source') != 'restock']
    rm = await db.restock_msgs.find({'company_id': cid, 'status': 'sent', 'sent_at': {'$gte': s, '$lt': e}}, {'_id': 0, 'reply': 1, 'id': 1}).to_list(10000)
    rep_sold = await db.care_orders.count_documents({'company_id': cid, 'source': 'restock', 'status': 'sold', 'created_at': {'$gte': s, '$lt': e}})
    funnel = {'kit': fun(kit_rows), 'rep': {'sent': len(rm), 'answered': len([m for m in rm if m.get('reply')]), 'bought': max(rep_sold, origin['rep'][1])}}
    pending = await db.care_orders.count_documents({'company_id': cid, 'status': {'$in': ['pickup', 'delivery']}})
    pending_v = sum(o.get('total') or 0 for o in await db.care_orders.find({'company_id': cid, 'status': {'$in': ['pickup', 'delivery']}}, {'_id': 0, 'total': 1}).to_list(500))
    # profissionais
    pros = []
    if (company.get('segment') or 'outro') in ('clinica', 'salao'):
        import agenda, commissions
        st = await agenda.settings_for(company)
        pmap = {p['id']: p for p in st.get('pros') or []}
        by = {}
        for r in kit_rows:
            k = r.get('pro_id') or r.get('pro_name') or '?'
            b = by.setdefault(k, {'id': r.get('pro_id'), 'name': r.get('pro_name') or 'Sem profissional', 'sent': 0, 'sold': 0, 'value': 0.0, 'sales': set()})
            if r['status'] != 'unsent': b['sent'] += 1
            if r['status'] == 'sold': b['sold'] += 1; b['value'] += r.get('total') or 0; b['sales'].add(r.get('sale_id'))
        lines = []
        if by:
            try: _, lines, _ = await commissions._calc(cid, s, e, s, e)
            except Exception: lines = []
        for k, b in by.items():
            uid_ = (pmap.get(b['id']) or {}).get('user_id')
            com = round(sum(l['commission'] for l in lines if l['sale_id'] in b['sales'] and l['user_id'] == uid_), 2) if uid_ else None
            pros.append({'name': b['name'], 'sent': b['sent'], 'sold': b['sold'], 'pct': round(100 * b['sold'] / b['sent']) if b['sent'] else 0,
                         'value': round(b['value'], 2), 'commission': com, 'has_user': bool(uid_), 'color': (pmap.get(b['id']) or {}).get('color')})
        pros.sort(key=lambda p: -p['value'])
    # produtos
    rank = []
    for pid, pp in per_p.items():
        # "voltam a comprar": de quem já comprou o produto alguma vez, quantos compraram mais de uma vez (histórico todo)
        rank.append({'id': pid, 'name': prods[pid]['name'], 'units': pp['units'], 'value': round(pp['value'], 2),
                     'margin': round(100 * (pp['cost_base'] - pp['cost']) / pp['cost_base']) if pp['cost_base'] else None})
    hist = {}
    for x in await db.sales.find({'company_id': cid, 'status': {'$ne': 'cancelled'}, 'items.product_id': {'$in': [r['id'] for r in rank]}}, {'_id': 0, 'contact_id': 1, 'items.product_id': 1}).to_list(50000):
        for it in x.get('items') or []:
            if it.get('product_id') in per_p: hist.setdefault(it['product_id'], {}).setdefault(x['contact_id'], 0); hist[it['product_id']][x['contact_id']] += 1
    for r in rank:
        h = hist.get(r['id'], {})
        r['back'] = round(100 * len([1 for v in h.values() if v > 1]) / len(h)) if len(h) >= 3 else None
    rank.sort(key=lambda r: -r['value'])
    if rank:
        ms = [r for r in rank if r['margin'] is not None]
        if ms: max(ms, key=lambda r: r['margin'])['seal'] = 'profit'
        bs = [r for r in rank if r['back']]
        if bs:
            b = max(bs, key=lambda r: r['back'])
            b['seal'] = 'back' if not b.get('seal') else b['seal']
    idle = [p for p in prods.values() if p.get('stock_on') and (p.get('stock_qty') or 0) > 0 and p['id'] not in per_p]
    # dias (para o gráfico)
    series = []
    d0 = s.astimezone(tz).date(); d1 = (e - timedelta(seconds=1)).astimezone(tz).date()
    while d0 <= d1:
        series.append(round(days.get(d0.isoformat(), 0), 2)); d0 += timedelta(days=1)
    return {'empty': False, 'label': label, 'total': round(tot, 2), 'prev': round(prev_tot, 2),
            'growth': round(100 * (tot - prev_tot) / prev_tot) if prev_tot else None, 'profit': profit, 'margin': margin, 'missing_cost': cost_base < tot - 0.01,
            'sales': len(sales), 'origin': {k: {'value': round(v[0], 2), 'count': v[1]} for k, v in origin.items()},
            'kit_conv': round(100 * funnel['kit']['bought'] / funnel['kit']['sent']) if funnel['kit']['sent'] else None,
            'rep_value': round(origin['rep'][0], 2), 'rep_people': len(rep_people), 'funnel': funnel, 'pros': pros, 'products': rank, 'series': series,
            'pending': pending, 'pending_value': round(pending_v, 2), 'idle': [{'id': p['id'], 'name': p['name'], 'qty': p.get('stock_qty')} for p in idle][:3],
            'kits': (company.get('segment') or 'outro') in ('clinica', 'salao')}
