#!/usr/bin/env python3
"""SEO do site: canônico, dados estruturados (schema.org), og:url/og:image absolutos, sitemap.xml e robots.txt.

Rodar depois de deploy/lp-nichos.py, sempre que uma página do site mudar:
    python3 deploy/lp-nichos.py && python3 deploy/seo.py
É idempotente: o bloco gerado fica entre <!--seo--> e <!--/seo--> e é trocado a cada execução.
"""
import html, json, re
from datetime import date
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / 'site'
APP = Path(__file__).resolve().parent.parent / 'app'
BASE = 'https://oinanda.com.br'

# páginas que entram na busca (as com noindex, como /segmentos/ e /antiga/, ficam de fora)
PAGES = [
    ('', 'index.html', 1.0, 'weekly'),
    ('clinicas/', 'clinicas/index.html', 0.9, 'weekly'),
    ('saloes/', 'saloes/index.html', 0.9, 'weekly'),
    ('studios/', 'studios/index.html', 0.9, 'weekly'),
    ('imobiliarias/', 'imobiliarias/index.html', 0.9, 'weekly'),
    ('lojas/', 'lojas/index.html', 0.9, 'weekly'),
    ('infoprodutos/', 'infoprodutos/index.html', 0.9, 'weekly'),
    ('guia/7-erros-whatsapp/', 'guia/7-erros-whatsapp/index.html', 0.6, 'monthly'),
    ('privacidade/', 'privacidade/index.html', 0.2, 'yearly'),
    ('termos/', 'termos/index.html', 0.2, 'yearly'),
]
PRODUCT_PAGES = {'', 'clinicas/', 'saloes/', 'studios/', 'imobiliarias/', 'lojas/', 'infoprodutos/'}


def text(s):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', s))).strip()


def meta(s, name):
    m = re.search(r'<meta name="%s" content="([^"]*)"' % name, s)
    return html.unescape(m.group(1)) if m else ''


def faq(s):
    """Perguntas visíveis na página (blocos <details><summary>...</summary><p>...</p></details>)."""
    out = []
    for q, a in re.findall(r'<details><summary>(.*?)</summary>(.*?)</details>', s, flags=re.S):
        q, a = text(q), text(a)
        if q and a:
            out.append({'@type': 'Question', 'name': q, 'acceptedAnswer': {'@type': 'Answer', 'text': a}})
    return out


def schema(path, s):
    url = BASE + '/' + path
    title = text(re.search(r'<title>(.*?)</title>', s, flags=re.S).group(1))
    org = {'@type': 'Organization', '@id': BASE + '/#org', 'name': 'Oi Nanda', 'url': BASE + '/',
           'logo': BASE + '/favicon.png', 'legalName': 'Fagotti Marketing Direto Ltda',
           'contactPoint': {'@type': 'ContactPoint', 'contactType': 'customer support', 'telephone': '+55-11-93942-5660',
                            'availableLanguage': 'Portuguese'},
           'sameAs': ['https://www.instagram.com/oinanda.app/']}
    graph = [org, {'@type': 'WebPage', '@id': url + '#page', 'url': url, 'name': title, 'description': meta(s, 'description'),
                   'inLanguage': 'pt-BR', 'isPartOf': {'@type': 'WebSite', '@id': BASE + '/#site', 'url': BASE + '/', 'name': 'Oi Nanda',
                                                        'publisher': {'@id': BASE + '/#org'}}}]
    if path in PRODUCT_PAGES:
        graph.append({'@type': 'SoftwareApplication', '@id': BASE + '/#app', 'name': 'Oi Nanda',
                      'applicationCategory': 'BusinessApplication', 'operatingSystem': 'Web, Android, iOS',
                      'description': 'CRM de vendas com IA para WhatsApp, Instagram e Messenger. A Nanda responde os clientes na hora, '
                                     'marca horários e organiza cada cliente no funil.',
                      'url': BASE + '/', 'publisher': {'@id': BASE + '/#org'},
                      'offers': {'@type': 'Offer', 'price': '89', 'priceCurrency': 'BRL', 'url': BASE + '/#precos',
                                 'description': 'A partir de R$ 89 por mês. 7 dias grátis, sem cartão.'}})
        q = faq(s)
        if q:
            graph.append({'@type': 'FAQPage', '@id': url + '#faq', 'mainEntity': q})
    return {'@context': 'https://schema.org', '@graph': graph}


def apply(path, file):
    p = SITE / file
    s = p.read_text()
    s = re.sub(r'\n?<!--seo-->.*?<!--/seo-->', '', s, flags=re.S)
    url = BASE + '/' + path
    # og:url e og:image precisam ser endereços completos para WhatsApp, Instagram e Google lerem
    if '<meta property="og:url"' in s:
        s = re.sub(r'(<meta property="og:url" content=")[^"]*', lambda m: m.group(1) + url, s, count=1)
    s = s.replace('<meta property="og:image" content="/og.png">', f'<meta property="og:image" content="{BASE}/og.png">')
    block = ('<!--seo-->\n<link rel="canonical" href="%s">\n<script type="application/ld+json">%s</script>\n<!--/seo-->'
             % (url, json.dumps(schema(path, s), ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')))
    i = s.index('</head>')
    s = s[:i] + block + '\n' + s[i:]
    p.write_text(s)


def main():
    for path, file, _, _ in PAGES:
        apply(path, file)
    today = date.today().isoformat()
    urls = ''.join(f'  <url><loc>{BASE}/{path}</loc><lastmod>{today}</lastmod><changefreq>{cf}</changefreq><priority>{pr}</priority></url>\n'
                   for path, _, pr, cf in PAGES)
    # blog (gerado por deploy/blog.py): índice e cada artigo, com a data de atualização de cada um
    pj = SITE / 'blog' / 'posts.json'
    if pj.exists():
        posts = json.loads(pj.read_text())
        urls += f'  <url><loc>{BASE}/blog/</loc><lastmod>{max([p["atualizado"] for p in posts] or [today])}</lastmod><changefreq>daily</changefreq><priority>0.8</priority></url>\n'
        urls += ''.join(f'  <url><loc>{BASE}{p["url"]}</loc><lastmod>{p["atualizado"]}</lastmod><changefreq>monthly</changefreq><priority>0.7</priority></url>\n' for p in posts)
    (SITE / 'sitemap.xml').write_text('<?xml version="1.0" encoding="UTF-8"?>\n'
                                      '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + urls + '</urlset>\n')
    (SITE / 'robots.txt').write_text('User-agent: *\nAllow: /\nDisallow: /api/\nDisallow: /l/\n\nSitemap: %s/sitemap.xml\n' % BASE)
    # o sistema (app.oinanda.com.br) é área logada: fora da busca
    (APP / 'robots.txt').write_text('User-agent: *\nDisallow: /\n')
    print('ok:', len(PAGES), 'páginas')


if __name__ == '__main__':
    main()
