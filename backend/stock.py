"""Estoque dos produtos de revenda (cuidados em casa): entrada por lote, contagem, ajuste e baixa sozinha na venda.

Só vale para itens do catálogo do tipo "produto". Serviços e insumos do procedimento não entram aqui.
Cada entrada vira um lote (quantidade, validade mês/ano, custo). A venda tira do lote que vence primeiro.
Se a venda pede mais do que tem, o que faltou fica em `stock_short` (estoque negativo) e a próxima entrada paga primeiro.
No produto ficam `stock_qty` (quanto tem agora, pode ser negativo), `stock_min`, `last_days` (quanto dura na paciente),
`size` e `last_cost`. A venda guarda em `stock_out` de quais lotes saiu, para devolver certo se for editada, cancelada ou apagada.
"""
from datetime import timedelta
from typing import Optional, List
from fastapi import APIRouter, Request, Depends, HTTPException
from pydantic import BaseModel, Field
from core import db, now, uid, audit, current_user, managers
from whatsapp import aware

router = APIRouter()
EXP = r'^\d{4}-(0[1-9]|1[0-2])$'
SOON_DAYS = 60      # lote que vence em até 2 meses: "vencendo"
IDLE_DAYS = 60      # sem venda há 60 dias: "parado"
RATE_DAYS = 30      # ritmo de venda: últimos 30 dias
LOW_DAYS = 7        # acaba em até 7 dias no ritmo atual: "precisa repor"


def _ym(d):
    return f'{d.year:04d}-{d.month:02d}'


def _ym_add(ym, months):
    y, m = int(ym[:4]), int(ym[5:])
    m += months
    y += (m - 1) // 12
    return f'{y:04d}-{(m - 1) % 12 + 1:02d}'


async def _lots(cid, pid):
    rows = await db.stock_lots.find({'company_id': cid, 'product_id': pid, 'qty': {'$gt': 0}}, {'_id': 0}).to_list(500)
    rows.sort(key=lambda x: (x.get('exp') or '9999-99', aware(x.get('at')) or now()))  # vence primeiro, depois o mais antigo
    return rows


async def _refresh(cid, pid):
    """Recalcula `stock_qty` a partir dos lotes e do que ficou faltando."""
    p = await db.products.find_one({'id': pid, 'company_id': cid}, {'_id': 0, 'id': 1, 'stock_short': 1})
    if p is None: return 0
    lots = await _lots(cid, pid)
    q = round(sum(x['qty'] for x in lots) - (p.get('stock_short') or 0), 3)
    await db.products.update_one({'id': pid}, {'$set': {'stock_qty': q, 'stock_on': True}})
    return q


async def _move(cid, pid, kind, qty, by, **extra):
    await db.stock_moves.insert_one({'id': uid(), 'company_id': cid, 'product_id': pid, 'kind': kind, 'qty': qty, 'by': by, 'at': now(), **extra})


async def _put_in(cid, pid, qty, exp, cost, by, kind='in', reason=''):
    """Entrada: primeiro paga o que ficou faltando em vendas anteriores; o resto vira lote."""
    p = await db.products.find_one({'id': pid, 'company_id': cid}, {'_id': 0, 'stock_short': 1}) or {}
    short = p.get('stock_short') or 0
    pay = min(short, qty)
    if pay: await db.products.update_one({'id': pid}, {'$set': {'stock_short': round(short - pay, 3)}})
    rest = round(qty - pay, 3)
    if rest > 0:
        await db.stock_lots.insert_one({'id': uid(), 'company_id': cid, 'product_id': pid, 'qty': rest, 'got': qty, 'exp': exp, 'cost': cost, 'at': now(), 'by': by})
    await _move(cid, pid, kind, qty, by, exp=exp, cost=cost, reason=reason)


async def _take(cid, pid, qty):
    """Tira `qty` dos lotes que vencem primeiro. O que faltar vira estoque negativo. Devolve de onde saiu."""
    took, left = [], qty
    for lot in await _lots(cid, pid):
        if left <= 0: break
        t = min(lot['qty'], left)
        await db.stock_lots.update_one({'id': lot['id']}, {'$set': {'qty': round(lot['qty'] - t, 3)}})
        took.append([lot['id'], t]); left = round(left - t, 3)
    if left > 0:
        p = await db.products.find_one({'id': pid}, {'_id': 0, 'stock_short': 1}) or {}
        await db.products.update_one({'id': pid}, {'$set': {'stock_short': round((p.get('stock_short') or 0) + left, 3)}})
    return {'lots': took, 'short': left}


async def _give_back(cid, pid, rec):
    """Desfaz uma baixa: devolve aos mesmos lotes e tira o que tinha ficado negativo."""
    for lot_id, q in rec.get('lots') or []:
        lot = await db.stock_lots.find_one({'id': lot_id, 'company_id': cid}, {'_id': 0, 'qty': 1})
        if lot is not None: await db.stock_lots.update_one({'id': lot_id}, {'$set': {'qty': round(lot['qty'] + q, 3)}})
    if rec.get('short'):
        p = await db.products.find_one({'id': pid}, {'_id': 0, 'stock_short': 1}) or {}
        cur = p.get('stock_short') or 0
        await db.products.update_one({'id': pid}, {'$set': {'stock_short': round(max(0, cur - rec['short']), 3)}})
        extra = round(rec['short'] - cur, 3)  # a falta já tinha sido paga por uma entrada: volta como unidade de verdade
        if extra > 0:
            await db.stock_lots.insert_one({'id': uid(), 'company_id': cid, 'product_id': pid, 'qty': extra, 'got': extra, 'exp': None, 'cost': None, 'at': now(), 'by': 'devolução'})


async def _set_total(cid, pid, target, by, kind, reason=''):
    cur = await _refresh(cid, pid)
    diff = round(target - cur, 3)
    if diff > 0:
        await _put_in(cid, pid, diff, None, None, by, kind=kind, reason=reason)
    elif diff < 0:
        await _take(cid, pid, -diff)
        await _move(cid, pid, kind, diff, by, reason=reason)
    return await _refresh(cid, pid), diff


# ---------- venda ----------
async def sync_sale(company_id, sale_new=None, sale_old=None, by=''):
    """Chamado ao criar, editar, cancelar ou apagar uma venda. Só mexe em produtos que já têm estoque controlado."""
    old = (sale_old or {}).get('stock_out') or {}
    want = {}
    if sale_new and sale_new.get('status') != 'cancelled':
        for it in sale_new.get('items') or []:
            if it.get('product_id'): want[it['product_id']] = want.get(it['product_id'], 0) + (it.get('qty') or 0)
    ids = set(want) | set(old)
    if not ids: return {}
    tracked = {p['id'] for p in await db.products.find({'company_id': company_id, 'id': {'$in': list(ids)}, 'kind': 'produto', 'stock_on': True}, {'_id': 0, 'id': 1}).to_list(100)}
    out, sid = {}, (sale_new or sale_old or {}).get('id')
    for pid in ids:
        had = old.get(pid)
        n = want.get(pid, 0) if pid in tracked else 0
        if had and round(had.get('qty', 0), 3) == round(n, 3):
            out[pid] = had; continue
        if had:
            await _give_back(company_id, pid, had)
            await _move(company_id, pid, 'sale_undo', had.get('qty', 0), by, sale_id=sid)
        if n > 0:
            r = await _take(company_id, pid, n)
            out[pid] = {'qty': n, **r}
            await _move(company_id, pid, 'sale', -n, by, sale_id=sid)
        if had or n: await _refresh(company_id, pid)
    if sid: await db.sales.update_one({'id': sid}, {'$set': {'stock_out': out}})
    return out


# ---------- leitura ----------
def _status(p, lots, sold30, last_sale, first_at, today):
    q = p.get('stock_qty') or 0
    mn = p.get('stock_min')
    rate = sold30 / RATE_DAYS if sold30 else 0
    days = int(q / rate) if rate and q > 0 else (0 if q <= 0 else None)
    soon_lim = _ym_add(_ym(today), 2)
    soon = [x for x in lots if x.get('exp') and x['exp'] <= soon_lim]
    gone = sum(x['qty'] for x in soon if x['exp'] < _ym(today))
    idle = None
    ref = aware(last_sale) or aware(first_at)
    if q > 0 and ref and (now() - ref).days >= IDLE_DAYS: idle = (now() - ref).days
    low = q <= 0 or (mn is not None and q <= mn) or (days is not None and days <= LOW_DAYS)
    if low:
        group = 'repor'
        say = 'Acabou' if q <= 0 else (f'Acaba em {days} dia' + ('' if days == 1 else 's') if days is not None and rate else 'Abaixo do mínimo')
    elif soon:
        group = 'vencendo'
        n = sum(x['qty'] for x in soon); first = min(x['exp'] for x in soon)
        say = (f'{_n(gone)} venceram' if gone else f'{_n(n)} vence' + ('' if n == 1 else 'm') + f' em {MES[int(first[5:]) - 1]}/{first[2:4]}')
    else:
        group = 'ok'
        say = f'Parado há {idle} dias' if idle else (f'Dá para uns {days} dias' if days is not None else 'Sem vendas ainda')
    return {'group': group, 'say': say, 'days_left': days, 'per_day': round(rate, 2), 'idle_days': idle,
            'soon': [{'exp': x['exp'], 'qty': x['qty']} for x in soon], 'expired': gone}


MES = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez']


def _n(v):
    return str(int(v)) if float(v).is_integer() else str(v).replace('.', ',')


@router.get('/stock')
async def stock(user=Depends(current_user)):
    cid = user['company_id']
    from zoneinfo import ZoneInfo
    today = now().astimezone(ZoneInfo(user['company'].get('timezone') or 'America/Sao_Paulo')).date()
    prods = await db.products.find({'company_id': cid, 'kind': 'produto', 'active': {'$ne': False}}, {'_id': 0}).sort('name', 1).to_list(1000)
    since = now() - timedelta(days=RATE_DAYS)
    moves = await db.stock_moves.find({'company_id': cid, 'kind': {'$in': ['sale', 'sale_undo']}, 'at': {'$gte': now() - timedelta(days=400)}}, {'_id': 0}).to_list(20000)
    first = {}
    for m in await db.stock_moves.find({'company_id': cid}, {'_id': 0, 'product_id': 1, 'at': 1}).to_list(20000):
        a = aware(m['at'])
        if m['product_id'] not in first or a < first[m['product_id']]: first[m['product_id']] = a
    rows, tot_q, tot_v, sold_q, sold_v = [], 0, 0, 0, 0
    for p in prods:
        pid = p['id']
        lots = await _lots(cid, pid) if p.get('stock_on') else []
        mine = [m for m in moves if m['product_id'] == pid]
        s30 = -sum(m['qty'] for m in mine if aware(m['at']) >= since)
        last = max((aware(m['at']) for m in mine if m['kind'] == 'sale'), default=None)
        r = {'id': pid, 'name': p['name'], 'price': p.get('price'), 'size': p.get('size') or '', 'on': bool(p.get('stock_on')),
             'qty': p.get('stock_qty') or 0, 'min': p.get('stock_min'), 'last_days': p.get('last_days'), 'last_cost': p.get('last_cost'),
             'lots': [{'id': x['id'], 'qty': x['qty'], 'exp': x.get('exp'), 'cost': x.get('cost'), 'at': x.get('at')} for x in lots],
             'sold30': max(0, s30)}
        if p.get('stock_on'):
            r.update(_status(p, lots, max(0, s30), last, first.get(pid), today))
            tot_q += max(0, r['qty']); tot_v += max(0, r['qty']) * (p.get('price') or 0)
            sold_q += max(0, s30); sold_v += max(0, s30) * (p.get('price') or 0)
        else:
            r.update({'group': 'new', 'say': 'Ainda não contado'})
        rows.append(r)
    order = {'repor': 0, 'vencendo': 1, 'ok': 2, 'new': 3}
    rows.sort(key=lambda r: (order[r['group']], r.get('days_left') if r.get('days_left') is not None else 9999, r['name'].lower()))
    acts = []
    rep = [r for r in rows if r['group'] == 'repor']
    if rep:
        r = rep[0]
        acts.append({'kind': 'repor', 'id': r['id'], 'title': f'{r["name"]}: ' + r['say'].lower(),
                     'sub': f'{_n(r["qty"])} unidade' + ('' if r['qty'] == 1 else 's') + (f' · vende {_n(r["per_day"])} por dia' if r.get('per_day') else (f' · mínimo {r["min"]}' if r.get('min') is not None else '')),
                     'more': len(rep) - 1})
    ven = [r for r in rows if r['group'] == 'vencendo']
    if ven:
        r = ven[0]
        acts.append({'kind': 'vencendo', 'id': r['id'], 'title': f'{r["name"]}: ' + r['say'], 'sub': 'A venda já tira desse lote primeiro', 'more': len(ven) - 1})
    par = [r for r in rows if r.get('idle_days')]
    if par:
        r = max(par, key=lambda x: x['idle_days'])
        acts.append({'kind': 'parado', 'id': r['id'], 'title': f'{r["name"]} parado', 'sub': f'{r["idle_days"]} dias sem venda · {_n(r["qty"])} unidades', 'more': len(par) - 1})
    return {'rows': rows, 'actions': acts, 'total_qty': tot_q, 'total_value': round(tot_v, 2), 'sold30_qty': sold_q, 'sold30_value': round(sold_v, 2),
            'attention': len(rep) + len(ven) + len(par), 'started': any(r['on'] for r in rows)}


# ---------- escrita ----------
class InIn(BaseModel):
    qty: float = Field(gt=0, le=100000)
    exp: Optional[str] = Field(default=None, pattern=EXP)
    cost: Optional[float] = Field(default=None, ge=0, le=1_000_000)


async def _product(user, pid):
    p = await db.products.find_one({'id': pid, 'company_id': user['company_id']}, {'_id': 0})
    if not p: raise HTTPException(404, 'Produto não encontrado.')
    if p.get('kind') != 'produto': raise HTTPException(400, 'Só produtos têm estoque. Serviços ficam de fora.')
    return p


def _who(user): return user.get('impersonated_by') or user['name']


@router.post('/stock/{pid}/in')
async def stock_in(pid: str, body: InIn, request: Request, user=Depends(current_user)):
    p = await _product(user, pid)
    await _put_in(user['company_id'], pid, body.qty, body.exp, body.cost, _who(user))
    if body.cost is not None: await db.products.update_one({'id': pid}, {'$set': {'last_cost': body.cost}})
    q = await _refresh(user['company_id'], pid)
    await audit(request, user, 'Deu entrada no estoque', f'{p["name"]} · {_n(body.qty)} un')
    return {'ok': True, 'qty': q}


class AdjIn(BaseModel):
    qty: float = Field(ge=0, le=100000)
    reason: str = Field(default='', max_length=120)


@router.post('/stock/{pid}/adjust')
async def stock_adjust(pid: str, body: AdjIn, request: Request, user=Depends(current_user)):
    p = await _product(user, pid)
    q, diff = await _set_total(user['company_id'], pid, body.qty, _who(user), 'adjust', body.reason.strip())
    await audit(request, user, 'Ajustou o estoque', f'{p["name"]} · {"+" if diff > 0 else ""}{_n(diff)} · {body.reason.strip() or "sem motivo"}')
    return {'ok': True, 'qty': q}


class CountItem(BaseModel):
    product_id: str
    qty: float = Field(ge=0, le=100000)


class CountIn(BaseModel):
    items: List[CountItem] = Field(min_length=1, max_length=1000)


@router.post('/stock/count')
async def stock_count(body: CountIn, request: Request, user=Depends(current_user)):
    cid, n = user['company_id'], 0
    for it in body.items:
        p = await _product(user, it.product_id)
        before = p.get('stock_qty') or 0
        if p.get('stock_on') and round(before, 3) == round(it.qty, 3): continue
        if not p.get('stock_on'): await db.products.update_one({'id': p['id']}, {'$set': {'stock_on': True, 'stock_qty': 0}})
        await _set_total(cid, p['id'], it.qty, _who(user), 'count', 'contagem')
        n += 1
    await audit(request, user, 'Contou o estoque', f'{n} produto' + ('' if n == 1 else 's') + ' com diferença')
    return {'ok': True, 'changed': n}


class CfgIn(BaseModel):
    min: Optional[float] = Field(default=None, ge=0, le=100000)
    last_days: Optional[int] = Field(default=None, ge=1, le=3650)
    size: str = Field(default='', max_length=20)


@router.patch('/stock/{pid}')
async def stock_cfg(pid: str, body: CfgIn, user=Depends(managers)):
    await _product(user, pid)
    await db.products.update_one({'id': pid}, {'$set': {'stock_min': body.min, 'last_days': body.last_days, 'size': body.size.strip()}})
    return {'ok': True}


@router.get('/stock/{pid}/moves')
async def stock_moves(pid: str, user=Depends(current_user)):
    await _product(user, pid)
    rows = await db.stock_moves.find({'company_id': user['company_id'], 'product_id': pid}, {'_id': 0}).sort('at', -1).to_list(50)
    return rows


async def low_alerts(company_id):
    """Produtos com estoque controlado que estão no mínimo ou abaixo (para o sino)."""
    rows = await db.products.find({'company_id': company_id, 'kind': 'produto', 'stock_on': True, 'active': {'$ne': False}},
                                  {'_id': 0, 'id': 1, 'name': 1, 'stock_qty': 1, 'stock_min': 1}).to_list(1000)
    return [r for r in rows if (r.get('stock_qty') or 0) <= 0 or (r.get('stock_min') is not None and (r.get('stock_qty') or 0) <= r['stock_min'])]
