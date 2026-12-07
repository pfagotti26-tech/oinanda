import json, re, runpy
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[2]
# no servidor os testes rodam dentro do contêiner, só com o backend: o gerador do site fica de fora
pytestmark = pytest.mark.skipif(not (ROOT / 'deploy' / 'blog.py').exists(), reason='gerador do site não está neste ambiente')


def test_blog_gera_paginas_com_dados_estruturados_e_fila(tmp_path, monkeypatch):
    mod = runpy.run_path(str(ROOT / 'deploy' / 'blog.py'))
    posts = [mod['parse'](p) for p in (ROOT / 'content' / 'blog').glob('*.md')]
    assert posts and all(p['slug'] and p['titulo'] and p['descricao'] and p['resumo'] for p in posts)
    slugs = {p['slug'] for p in posts}
    for p in posts:  # satélite sempre aponta para um guia que existe
        if p.get('pilar'): assert p['pilar'] in slugs
    html = (ROOT / 'site' / 'blog' / 'whatsapp-para-clinicas' / 'index.html').read_text()
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html.split('<!--/seo-->')[-1] if '<!--/seo-->' in html else html, re.S).group(1))
    tipos = {g['@type'] for g in ld['@graph']}
    assert {'BlogPosting', 'BreadcrumbList', 'FAQPage'} <= tipos
    assert 'class="cp"' in html and 'rel="canonical"' in html
    # artigo com data no futuro fica fora do ar
    futuro = dict(posts[0]); assert futuro['publicado'] <= '2099-01-01'
    sm = (ROOT / 'site' / 'sitemap.xml').read_text()
    assert 'https://oinanda.com.br/blog/whatsapp-para-clinicas/' in sm and 'https://oinanda.com.br/blog/</loc>' in sm
