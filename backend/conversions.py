"""Cadastro como conversão: o servidor avisa o Google Analytics quando uma conta nova é criada.

Nada roda dentro do sistema (sem cookie, sem script de terceiros na área logada). O site, só quando a pessoa
aceitou os cookies, passa o identificador do Analytics no link de cadastro (?ga=...); sem ele, o cadastro é
contado do mesmo jeito, só sem saber de qual anúncio veio. Ligado com deploy/set-analytics.sh (GA_MP_SECRET).
"""
import logging, os, re, secrets, time
import httpx

log = logging.getLogger('oinanda.conversions')
GA_ID = os.environ.get('GA_MEASUREMENT_ID', 'G-R0DJQRKMH0')
URL = 'https://www.google-analytics.com/mp/collect'
CID = re.compile(r'^\d{5,12}\.\d{9,11}$')  # formato do cookie _ga (ex.: 1234567890.1765000000)


def client_id(acq):
    v = (acq or {}).get('ga') or ''
    return v if CID.match(v) else f'{secrets.randbelow(10**10)}.{int(time.time())}'


def payload(co, acq, method):
    acq = acq or {}
    params = {'method': method, 'segmento': co.get('segment') or 'outro', 'lp': acq.get('lp') or '',
              'equipe': co.get('team_size') or '', 'engagement_time_msec': 1}
    for k in ('source', 'medium', 'campaign'):
        if acq.get(k): params['utm_' + k] = acq[k][:100]
    return {'client_id': client_id(acq), 'non_personalized_ads': False,
            'events': [{'name': 'sign_up', 'params': {k: v for k, v in params.items() if v != ''}}]}


async def signup(co, acq, method='email'):
    """Manda o sign_up para o GA4. Nunca derruba o cadastro: qualquer falha só vai para o log."""
    secret = os.environ.get('GA_MP_SECRET', '')
    if not secret: return False
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post(URL, params={'measurement_id': GA_ID, 'api_secret': secret}, json=payload(co, acq, method))
        if r.status_code >= 300: log.warning('GA sign_up recusado: %s', r.status_code)
        return r.status_code < 300
    except Exception as e:
        log.warning('GA sign_up falhou: %s', e)
        return False
