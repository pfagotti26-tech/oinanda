"""Faturamento líquido: quanto entrou de verdade depois das taxas da maquininha e das comissões.

Taxa de cada venda: pela forma de pagamento que está na venda e pelas taxas que a empresa cadastrou
(Pix, débito, crédito à vista, parcelado em 2 a 6 vezes, parcelado em 7 a 12 vezes, boleto em R$ fixo).
Venda sem forma de pagamento entra sem taxa e aparece no aviso "sem forma de pagamento".
Comissão: a do módulo de comissão (commissions._calc), no mesmo período.
Só venda confirmada (status ok). Só gestores veem.
"""
from datetime import timedelta
from typing import Literal
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from core import db, now, audit, managers
from whatsapp import aware
from prodres import _range, _paid

router = APIRouter()
DEF = {'pix_pct': 0, 'debito_pct': 0, 'credito_pct': 0, 'parc_2_6_pct': 0, 'parc_7_12_pct': 0, 'boleto_fixed': 0}
PAYG = [('pix', 'Pix'), ('debito', 'Débito'), ('credito', 'Crédito à vista'), ('parcelado', 'Parcelado'), ('dinheiro', 'Dinheiro'),
        ('boleto', 'Boleto'), ('outro', 'Transferência e outros'), ('none', 'Sem forma de pagamento')]


class FeesIn(BaseModel):
    pix_pct: float = Field(default=0, ge=0, le=30)
    debito_pct: float = Field(default=0, ge=0, le=30)
    credito_pct: float = Field(default=0, ge=0, le=30)
    parc_2_6_pct: float = Field(default=0, ge=0, le=40)
    parc_7_12_pct: float = Field(default=0, ge=0, le=40)
    boleto_fixed: float = Field(default=0, ge=0, le=100)


async def fees_of(cid):
    f = await db.fee_settings.find_one({'company_id': cid}, {'_id': 0, 'company_id': 0}) or {}
    return {**DEF, **f}


def group_of(s):
    p = s.get('payment') or ''
    if p == 'pix': return 'pix'
    if p == 'cartao_debito': return 'debito'
    if p == 'cartao_credito': return 'credito' if (s.get('installments') or 1) <= 1 else 'parcelado'
    if p == 'dinheiro': return 'dinheiro'
    if p == 'boleto': return 'boleto'
    if p in ('transferencia', 'outro'): return 'outro'
    return 'none'


def fee_of(s, f):
    v = s.get('total') or 0; g = group_of(s)
    if g == 'pix': return v * f['pix_pct'] / 100
    if g == 'debito': return v * f['debito_pct'] / 100
    if g == 'credito': return v * f['credito_pct'] / 100
    if g == 'parcelado': return v * (f['parc_2_6_pct'] if (s.get('installments') or 2) <= 6 else f['parc_7_12_pct']) / 100
    if g == 'boleto': return min(v, f['boleto_fixed'])
    return 0.0


@router.get('/finance/fees')
async def get_fees(user=Depends(managers)):
    return await fees_of(user['company_id'])


@router.put('/finance/fees')
async def put_fees(body: FeesIn, request: Request, user=Depends(managers)):
    await db.fee_settings.update_one({'company_id': user['company_id']}, {'$set': {'company_id': user['company_id'], **body.model_dump(), 'updated_at': now()}}, upsert=True)
    await audit(request, user, 'Ajustou as taxas da maquininha', '')
    return await fees_of(user['company_id'])


async def _sum(cid, s, e, f):
    sales = await db.sales.find({'company_id': cid, 'status': 'ok', 'date': {'$gte': s, '$lt': e}}, {'_id': 0}).to_list(50000)
    import commissions
    _, lines, _ = await commissions._calc(cid, None, None, s, e)
    comm_sale = {}
    for l in lines: comm_sale[l['sale_id']] = comm_sale.get(l['sale_id'], 0) + l['commission']
    sold = sum(x.get('total') or 0 for x in sales)
    fees = sum(fee_of(x, f) for x in sales)
    comm = sum(comm_sale.values())
    return sales, lines, comm_sale, round(sold, 2), round(fees, 2), round(comm, 2)


@router.get('/finance/net')
async def net(per: Literal['month', 'last', '90'] = 'month', user=Depends(managers)):
    company = user['company']; cid = company['id']
    s, e, ps, pe, label, tz = _range(company, per)
    f = await fees_of(cid)
    sales, lines, comm_sale, sold, fees, comm = await _sum(cid, s, e, f)
    _, _, _, psold, pfees, pcomm = await _sum(cid, ps, pe, f)
    netv = round(sold - fees - comm, 2); pnet = round(psold - pfees - pcomm, 2)
    # por forma de pagamento
    pay = {k: {'id': k, 'name': n, 'value': 0.0, 'fee': 0.0, 'count': 0} for k, n in PAYG}
    for x in sales:
        g = pay[group_of(x)]; g['value'] += x.get('total') or 0; g['fee'] += fee_of(x, f); g['count'] += 1
    by_pay = [{**v, 'value': round(v['value'], 2), 'fee': round(v['fee'], 2)} for v in pay.values() if v['count']]
    # por semana (do começo do período), com o mesmo pedaço do período anterior
    days = max(1, (e - s).days + (1 if (e - s).seconds else 0))
    nb = min(13, max(1, (days + 6) // 7))
    weeks = [{'label': f'{(s + timedelta(days=7 * i)).astimezone(tz):%d/%m}', 'cur': 0.0, 'prev': 0.0} for i in range(nb)]
    for x in sales:
        i = min(nb - 1, max(0, (aware(x['date']) - s).days // 7)); weeks[i]['cur'] += x.get('total') or 0
    for x in await db.sales.find({'company_id': cid, 'status': 'ok', 'date': {'$gte': ps, '$lt': pe}}, {'_id': 0, 'date': 1, 'total': 1}).to_list(50000):
        i = (aware(x['date']) - ps).days // 7
        if 0 <= i < nb: weeks[i]['prev'] += x.get('total') or 0
    for w in weeks: w['cur'] = round(w['cur'], 2); w['prev'] = round(w['prev'], 2)
    # o que mais deu dinheiro de verdade (por item vendido)
    comm_item = {}
    for l in lines:
        k = (l['sale_id'], l['item'].split(' · ')[0]); comm_item[k] = comm_item.get(k, 0) + l['commission']
    prods = {}
    for x in sales:
        items = x.get('items') or []
        gross = sum(_paid(i) for i in items) or 0
        factor = (x.get('total') or 0) / gross if gross else 0
        fee = fee_of(x, f)
        for it in items:
            paid = _paid(it) * factor
            share = paid / (x.get('total') or 1) if x.get('total') else 0
            k = it.get('product_id') or it.get('name')
            p = prods.setdefault(k, {'name': it.get('name') or 'Item', 'sold': 0.0, 'net': 0.0, 'qty': 0})
            c = comm_item.get((x['id'], it.get('name') or ''), 0)
            p['sold'] += paid; p['net'] += paid - fee * share - c; p['qty'] += it.get('qty') or 1
    products = sorted(({**v, 'sold': round(v['sold'], 2), 'net': round(v['net'], 2)} for v in prods.values()), key=lambda v: -v['net'])
    none = pay.get('none')
    return {'label': label, 'per': per, 'sold': sold, 'fees': fees, 'commissions': comm, 'net': netv, 'prev_net': pnet,
            'growth': round(100 * (netv - pnet) / pnet) if pnet > 0 else None, 'count': len(sales),
            'by_pay': by_pay, 'weeks': weeks, 'products': products[:8], 'others': round(sum(p['net'] for p in products[8:]), 2),
            'no_pay': {'count': none['count'], 'value': round(none['value'], 2)}, 'fees_set': any(f[k] for k in DEF), 'fees_cfg': f}
