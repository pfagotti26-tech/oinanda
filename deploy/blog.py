#!/usr/bin/env python3
"""Blog do site: gera /blog/ (índice) e /blog/<slug>/ a partir de content/blog/*.md.

Formato do .md: cabeçalho entre --- (chave: valor, e listas com "- ") e o corpo num markdown simples:
  ## Título {#ancora}   ### Subtítulo   parágrafos   - listas   1. listas   | tabelas |
  **negrito**  [texto](/link/)
  :::modelo Título       (mensagem pronta, com botão Copiar)
  :::dica Título         (destaque)
  :::cta                 (chamada para testar a Nanda, já no tom do ramo)
  :::faq  ? pergunta / resposta   (vira perguntas frequentes e dados estruturados)
  :::   fecha o bloco

Rodar: python3 deploy/blog.py  (o lp-nichos.py e o seo.py não precisam rodar antes).
Os artigos com "publicado" no futuro ficam de fora até a data chegar (fila de publicação diária).
"""
import html, json, math, re
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / 'content' / 'blog'
SITE = ROOT / 'site'
OUT = SITE / 'blog'
BASE = 'https://oinanda.com.br'
MES = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro', 'outubro', 'novembro', 'dezembro']

# ramo: nome, página do ramo, cor, ícone (mesmos traços do site)
RAMOS = {
    'clinicas': ('Clínicas e estética', '/clinicas/', '#E8603F', '<path d="M12 3l1.9 4.6 4.6 1.9-4.6 1.9L12 16l-1.9-4.6L5.5 9.5l4.6-1.9z"/><path d="M18.5 15l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z"/>'),
    'saloes': ('Salões e barbearias', '/saloes/', '#B4548C', '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M20 4 8.1 15.9M14.5 14.5 20 20M8.1 8.1 12 12"/>'),
    'studios': ('Studios e academias', '/studios/', '#2F7DD1', '<path d="M6.5 6.5v11M17.5 6.5v11M3.5 9v6M20.5 9v6M6.5 12h11"/>'),
    'imobiliarias': ('Imobiliárias e corretores', '/imobiliarias/', '#0A7C62', '<path d="M3 11 12 4l9 7"/><path d="M5 10v10h14V10"/><path d="M10 20v-5h4v5"/>'),
    'lojas': ('Lojas e e-commerce', '/lojas/', '#7A5AF8', '<path d="M6 7h12l-1 13H7z"/><path d="M9 7a3 3 0 0 1 6 0"/>'),
    'infoprodutos': ('Infoprodutores e cursos', '/infoprodutos/', '#D9822B', '<path d="M4 6h11v12H4z"/><path d="m15 10 5-3v10l-5-3"/>'),
    'geral': ('Vendas pelo WhatsApp', '/', '#17212B', '<path d="M12 3a9 9 0 0 0-7.8 13.4L3 21l4.7-1.2A9 9 0 1 0 12 3z"/>'),
}
ASK = {'clinicas': 'Oi! Quanto custa a limpeza de pele?', 'saloes': 'Oi! Tem horário pra mechas no sábado?', 'studios': 'Oi, quanto é o pilates?',
       'imobiliarias': 'Oi! O apê do anúncio ainda está disponível?', 'lojas': 'Tem esse vestido no M?', 'infoprodutos': 'O curso serve pra iniciante?',
       'geral': 'Oi! Vocês atendem hoje?'}
TIPOS = {'guia': 'Guia completo', 'modelos': 'Modelos prontos', 'resposta': 'Na prática', 'checklist': 'Checklist', 'glossario': 'Glossário'}
AUTOR = {'name': 'Paulo Fagotti', 'role': 'Fundador do Oi Nanda', 'bio': 'Mais de 20 anos em marketing e vendas. Criou o Oi Nanda para que nenhum cliente fique sem resposta.'}
# guias que já existem fora do gerador e entram no índice
EXTRA = [{'slug': None, 'url': '/guia/7-erros-whatsapp/', 'tipo': 'guia', 'ramo': 'geral', 'titulo': 'Os 7 erros que fazem você perder venda no WhatsApp',
          'descricao': 'Os erros mais comuns no atendimento pelo WhatsApp e o que fazer em cada um.', 'leitura': '6', 'publicado': '2026-11-01'}]

ICONS = {
    'copy': '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/></svg>',
    'clock': '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
    'bolt': '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M13 2 4 14h7l-1 8 9-12h-7z"/></svg>',
    'arrow': '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M13 6l6 6-6 6"/></svg>',
    'wa': '<svg viewBox="0 0 24 24"><path d="M12 3a9 9 0 0 0-7.8 13.4L3 21l4.7-1.2A9 9 0 1 0 12 3z" fill="currentColor"/></svg>',
    'check': '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 5 5 9-10"/></svg>',
    'shield': '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2.5 4 5.6v6.1c0 5 3.4 8.6 8 9.8 4.6-1.2 8-4.8 8-9.8V5.6z"/><path d="m9 12 2 2 4-4"/></svg>',
}


# ---------------------------------------------------------------- leitura dos .md
def parse(path):
    raw = path.read_text()
    m = re.match(r'---\n(.*?)\n---\n(.*)', raw, re.S)
    head, body = m.group(1), m.group(2)
    meta, key = {}, None
    for line in head.split('\n'):
        if line.startswith('- ') and key:
            meta.setdefault(key, []).append(line[2:].strip())
        elif ':' in line:
            key, v = line.split(':', 1)
            key = key.strip(); v = v.strip()
            meta[key] = v if v else []
    meta['body'] = body
    meta['modelos'] = [m.strip() for m in re.findall(r':::modelo [^\n]*\n(.*?)\n:::', body, re.S)]
    meta['url'] = f'/blog/{meta["slug"]}/'
    meta.setdefault('ramo', 'geral'); meta.setdefault('tipo', 'guia')
    return meta


def esc(s): return html.escape(s, quote=True)


def inline(s):
    s = esc(s)
    s = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', s)
    s = re.sub(r'\[([^\]]+)\]\(([^)\s]+)\)', lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>', s)
    return s


def slugify(s):
    import unicodedata
    s = unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', '-', s).strip('-')[:60]


def body_html(a):
    """Corpo do artigo. Devolve (html, sumário [(id, título)], perguntas [(q, a)])."""
    lines = a['body'].split('\n')
    out, toc, faqs, i, nmod = [], [], [], 0, 0
    para = []

    def flush():
        if para: out.append('<p>' + inline(' '.join(para)) + '</p>'); para.clear()

    while i < len(lines):
        ln = lines[i].rstrip()
        if not ln.strip():
            flush(); i += 1; continue
        if ln.startswith(':::'):
            flush()
            kind, _, title = ln[3:].partition(' ')
            j = i + 1; inner = []
            while j < len(lines) and lines[j].strip() != ':::':
                inner.append(lines[j]); j += 1
            i = j + 1
            if kind == 'modelo':
                nmod += 1
                txt = '\n'.join(inner).strip()
                body = '<br>'.join(re.sub(r'\[([^\]]+)\]', r'<mark>[\1]</mark>', esc(x)) for x in txt.split('\n'))
                out.append(f'<figure class="md"><figcaption><span>{esc(title)}</span><button type="button" class="cp" data-t="{esc(txt)}" aria-label="Copiar a mensagem: {esc(title)}">{ICONS["copy"]}<em>Copiar</em></button></figcaption>'
                           f'<div class="bb"><p>{body}</p><small>{ICONS["check"]}{ICONS["check"]}</small></div></figure>')
            elif kind == 'dica':
                out.append(f'<aside class="tip"><b>{ICONS["bolt"]}{esc(title)}</b><p>{inline(" ".join(x.strip() for x in inner if x.strip()))}</p></aside>')
            elif kind == 'cta':
                out.append(cta_block(a))
            elif kind == 'faq':
                q = None; ans = []
                for x in inner + ['? ']:
                    if x.startswith('? '):
                        if q: faqs.append((q, ' '.join(ans).strip()))
                        q, ans = x[2:].strip(), []
                    elif x.strip(): ans.append(x.strip())
                out.append('<div class="fq">' + ''.join(f'<details><summary>{inline(q)}</summary><p>{inline(r)}</p></details>' for q, r in faqs) + '</div>')
            continue
        h = re.match(r'(#{2,3}) (.+?)(?: \{#([\w-]+)\})?$', ln)
        if h:
            flush()
            lvl, txt, aid = len(h.group(1)), h.group(2), h.group(3) or slugify(h.group(2))
            if lvl == 2: toc.append((aid, txt))
            out.append(f'<h{lvl} id="{aid}">{inline(txt)}</h{lvl}>'); i += 1; continue
        if ln.startswith('|'):
            flush(); rows = []
            while i < len(lines) and lines[i].startswith('|'):
                cells = [c.strip() for c in lines[i].strip().strip('|').split('|')]
                if not all(re.fullmatch(r':?-+:?', c) for c in cells): rows.append(cells)
                i += 1
            th = ''.join(f'<th scope="col">{inline(c)}</th>' for c in rows[0])
            tb = ''.join('<tr>' + ''.join(f'<td data-l="{esc(rows[0][k])}">{inline(c)}</td>' for k, c in enumerate(r)) + '</tr>' for r in rows[1:])
            out.append(f'<div class="tw"><table><thead><tr>{th}</tr></thead><tbody>{tb}</tbody></table></div>'); continue
        if re.match(r'(- |\d+\. )', ln):
            flush(); ordered = bool(re.match(r'\d+\. ', ln)); items = []
            while i < len(lines) and re.match(r'(- |\d+\. )', lines[i]):
                items.append(re.sub(r'^(- |\d+\. )', '', lines[i]).strip()); i += 1
            tag = 'ol' if ordered else 'ul'
            out.append(f'<{tag}>' + ''.join(f'<li>{inline(x)}</li>' for x in items) + f'</{tag}>'); continue
        para.append(ln.strip()); i += 1
    flush()
    return '\n'.join(out), toc, faqs


def cta_block(a):
    nome, lp, _, _ = RAMOS[a['ramo']]
    extra = f'<a class="lk" href="{lp}">Ver a Nanda para {nome.split(" e ")[0].lower()} {ICONS["arrow"]}</a>' if a['ramo'] != 'geral' else ''
    return (f'<aside class="cta"><div><span class="ey">Teste grátis por 7 dias</span><h2>Deixe a Nanda cuidar disso para você</h2>'
            f'<p>Ela responde na hora com os seus preços, marca na agenda e chama a sua equipe quando precisa. Sem cartão e sem fidelidade.</p>'
            f'<div class="ca"><a class="btn c" href="https://app.oinanda.com.br/cadastro">Testar 7 dias grátis</a>{extra}</div></div>'
            f'<div class="cb" aria-hidden="true"><div class="cbm i">Oi! Quanto custa?</div><div class="cbm o">Oi, Ana! Já te explico 😊 e tenho horário amanhã às 10h. Pode ser?</div><div class="cbm i">Pode!</div></div></aside>')


# ---------------------------------------------------------------- pedaços da página
def data_br(iso):
    d = date.fromisoformat(iso); return f'{d.day} de {MES[d.month - 1]} de {d.year}'


def bubble_txt(t, n):
    t = ' '.join(t.split())
    if len(t) > n: t = t[:n].rsplit(' ', 1)[0].rstrip('.,;:!?') + '…'
    t = re.sub(r'\[nome\]', 'Ana', t, flags=re.I)
    return re.sub(r'\[([^\]]+)\]', r'\1', esc(t))  # ilustração: sem colchetes, com um nome de exemplo


def reply(a):
    return a['modelos'][0] if a.get('modelos') else 'Oi! Atendemos sim 😊 Tenho horário hoje às 16h ou amanhã às 10h. Qual fica melhor?'


CHK = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 5 5 9-10"/></svg>'


def scene(a):
    """Cena de cada capa: um pedaço de tela do dia a dia daquele ramo (guias) ou do formato (satélites), para nenhuma capa repetir."""
    t, r = a['tipo'], a['ramo']
    if t == 'modelos':
        n = len(a.get('modelos') or [])
        return (f'<div class="sn sn-mod"><div class="stw"><div class="stk b2"></div><div class="stk b1"></div><div class="stk"><span class="stl">Modelo 1</span><i></i><i></i><i class="s"></i><em>{ICONS["copy"]}Copiar</em></div></div>'
                f'<div class="big"><b>{n}</b><span>mensagens<br>prontas</span></div></div>')
    if t == 'resposta':
        q = a.get('pergunta') or ASK[r]
        return (f'<div class="sn sn-q"><div class="qb">{esc(q)}</div><div class="qs">Visto às 21:04 <em>✓✓</em></div>'
                f'<div class="qt"><span></span><span></span><span></span></div></div>')
    if r == 'clinicas':
        rows = [('09:00', 'Ana', 'ok', 'Confirmado'), ('10:00', 'Júlia', 'ok', 'Confirmado'), ('11:00', 'Livre', 'free', 'Encaixar'), ('14:00', 'Carla', 'wait', 'Aguardando'), ('15:00', 'Bia', 'ok', 'Confirmado')]
        li = ''.join(f'<li class="{c}"><time>{h}</time><span>{esc(n)}</span><em>{esc(st)}</em></li>' for h, n, c, st in rows)
        return f'<div class="sn sn-ag"><div class="pn"><b>Agenda · quinta</b><ul>{li}</ul></div></div>'
    if r == 'saloes':
        cells = ''.join(f'<span>{h}</span>' for h in ['9h', '10h', '11h', '13h', '14h', '15h', '16h', '17h'])
        return f'<div class="sn sn-sl"><div class="pn"><b>Sábado <small>lotado</small></b><div class="gd">{cells}</div><div class="wl">{ICONS["clock"]}3 na lista de espera</div></div></div>'
    if r == 'studios':
        st = [('Pediu informação', 'd'), ('Aula experimental', 'd'), ('Matrícula', 'n')]
        li = ''.join(f'<li class="{c}"><i>{CHK}</i><span>{esc(x)}</span></li>' for x, c in st)
        return f'<div class="sn sn-st"><div class="pn"><b>Mariana · Pilates</b><ol>{li}</ol><div class="pl">Plano 2x por semana</div></div></div>'
    if r == 'imobiliarias':
        return ('<div class="sn sn-im"><div class="pn"><div class="ph"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">'
                f'{RAMOS[r][3]}</svg><span>4 leads novos</span></div><b>Apê 2 quartos · Pinheiros</b><small>R$ 680 mil · 68 m²</small><div class="vs">{CHK}Visita sábado, 10h</div></div></div>')
    if r == 'lojas':
        sz = ''.join(f'<span class="{"on" if z == "M" else ""}">{z}</span>' for z in ['P', 'M', 'G', 'GG'])
        return ('<div class="sn sn-lj"><div class="pn"><div class="ph"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">'
                f'{RAMOS[r][3]}</svg></div><div class="pi"><b>Vestido midi</b><small>R$ 189 · 3x sem juros</small><div class="sz">{sz}</div><div class="ok">{CHK}Pedido confirmado</div></div></div></div>')
    if r == 'infoprodutos':
        return ('<div class="sn sn-px"><div class="pn"><small>Curso Método Leve</small><b>Pix gerado · R$ 497</b>'
                f'<div class="pw">{ICONS["clock"]}Aguardando pagamento · há 12 min</div><div class="bar"><i></i></div><div class="ok">{CHK}Pago depois do lembrete</div></div></div>')
    nt = [('Ana', 'Oi! Vocês atendem hoje?', '3 h'), ('Rafael', 'Quanto custa?', '5 h'), ('Bia', 'Tem horário amanhã?', 'ontem')]
    li = ''.join(f'<li><span class="av2">{n[0]}</span><div><b>{n}</b><small>{esc(m)}</small></div><em>{w}</em></li>' for n, m, w in nt)
    return f'<div class="sn sn-nt"><div class="pn"><b>Sem resposta <small>3</small></b><ul>{li}</ul></div></div>'


DEVICE = {'clinicas': 'ph', 'saloes': 'ph', 'studios': 'ph', 'lojas': 'ph', 'imobiliarias': 'nb', 'infoprodutos': 'nb', 'geral': 'nb'}


def cover(a, size=''):
    cor = RAMOS[a['ramo']][2]
    sc = scene(a)
    if a['tipo'] == 'guia':  # guias: a cena aparece dentro de um celular ou de um notebook
        dev = DEVICE.get(a['ramo'], 'nb')
        if dev == 'ph':
            sc = f'<div class="dv dv-ph"><div class="scr"><div class="sb"><span>9:41</span><i></i></div>{sc}</div></div>'
        else:
            sc = f'<div class="dv dv-nb"><div class="lid"><div class="scr"><div class="tb"><i></i><i></i><i></i><span>Oi Nanda</span></div>{sc}</div></div><div class="bs"></div></div>'
    foto = OUT / 'img' / f'pessoa-{a["ramo"]}.webp'
    pp = ''
    if a['tipo'] == 'guia' and foto.exists():  # pessoa do ramo (gerada por IA, sem fundo) ao lado do aparelho
        pp = f'<img class="pp" src="/blog/img/{foto.name}" alt="" decoding="async">'
    return (f'<div class="cv {size}{" wp" if pp else ""}" style="--k:{cor}" aria-hidden="true"><span class="cvt">{esc(TIPOS.get(a["tipo"], "Artigo"))}</span>{pp}{sc}</div>')


def meta_line(a):
    n = len(a.get('modelos') or [])
    return (f'{ICONS["clock"]}{a["leitura"]} min' + (f'<i></i>{ICONS["copy"]}{n} mensage{"ns" if n > 1 else "m"} pronta{"s" if n > 1 else ""}' if n else ''))


def card(a, big=False):
    nome = RAMOS[a['ramo']][0]
    return (f'<a class="cd{" big" if big else ""}{" fe" if big == "fe" else ""}" href="{a["url"]}" data-r="{a["ramo"]}">{cover(a)}<div class="ct"><span class="tg">{esc(nome)}</span>'
            f'<h3>{esc(a["titulo"])}</h3><p>{esc(a["descricao"])}</p><small>{meta_line(a)}</small></div></a>')


def shell(title, desc, url, head_extra, body, tracking):
    track_head, track_foot = tracking
    return f'''<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>{esc(title)}</title><meta name="description" content="{esc(desc)}"><link rel="canonical" href="{BASE}{url}"><link rel="icon" href="/favicon.png">
<meta property="og:type" content="article"><meta property="og:title" content="{esc(title)}"><meta property="og:description" content="{esc(desc)}"><meta property="og:url" content="{BASE}{url}"><meta property="og:image" content="{BASE}/og.png"><meta property="og:locale" content="pt_BR"><meta name="twitter:card" content="summary_large_image">
<link rel="preconnect" href="https://fonts.googleapis.com"><link href="https://fonts.googleapis.com/css2?family=Manrope:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<style>{CSS}</style>
{track_head}
{head_extra}
</head><body>
<div class="pg" id="pg"></div>
<nav id="nav"><div class="wrap"><a class="logo" href="/" aria-label="Oi Nanda, página inicial"><i>oi</i><b>Nanda</b></a>
<div class="links"><a href="/blog/">Blog</a><a href="/#nichos">Para quem é</a><a href="/#precos">Preço</a></div><span class="sp"></span><a class="in" href="https://app.oinanda.com.br/">Entrar</a><a class="btn p" href="https://app.oinanda.com.br/cadastro">Testar grátis</a></div></nav>
{body}
{FOOTER}
{track_foot}
<script>
var pg=document.getElementById('pg'),art=document.querySelector('article');
if(pg&&art)addEventListener('scroll',function(){{var r=art.getBoundingClientRect(),t=Math.min(1,Math.max(0,-r.top/(r.height-innerHeight)));pg.style.transform='scaleX('+t+')'}},{{passive:true}});
document.querySelectorAll('.cp').forEach(function(b){{b.onclick=function(){{var t=b.dataset.t,ok=function(){{b.classList.add('ok');b.querySelector('em').textContent='Copiado';setTimeout(function(){{b.classList.remove('ok');b.querySelector('em').textContent='Copiar'}},1800)}};
 (navigator.clipboard?navigator.clipboard.writeText(t):Promise.reject()).then(ok,function(){{var x=document.createElement('textarea');x.value=t;document.body.appendChild(x);x.select();try{{document.execCommand('copy');ok()}}catch(e){{}}x.remove()}});
 window.oiTrack&&oiTrack('modelo_copiado',{{lp:'blog',artigo:location.pathname.split('/')[2]||''}})}}}});
var tc=document.querySelectorAll('.toc a');if(tc.length&&'IntersectionObserver'in window){{var io=new IntersectionObserver(function(es){{es.forEach(function(e){{if(e.isIntersecting){{tc.forEach(function(a){{a.classList.toggle('on',a.getAttribute('href')==='#'+e.target.id)}})}}}})}},{{rootMargin:'-20% 0px -70% 0px'}});document.querySelectorAll('article h2[id]').forEach(function(h){{io.observe(h)}})}}
var fl=document.querySelectorAll('.fl button');fl.forEach(function(b){{b.onclick=function(){{fl.forEach(function(x){{x.setAttribute('aria-pressed',x===b)}});var r=b.dataset.r;document.querySelectorAll('.gr .cd').forEach(function(c){{c.hidden=r!=='todos'&&c.dataset.r!==r}})}}}});
</script>
</body></html>'''


def article_page(a, all_posts, tracking):
    body, toc, faqs = body_html(a)
    nome, lp, cor, _ = RAMOS[a['ramo']]
    url = a['url']
    pilar = next((p for p in all_posts if p['slug'] == a.get('pilar')), None)
    irmaos = [p for p in all_posts if p is not a and p['ramo'] == a['ramo'] and p is not pilar]
    rel = ([pilar] if pilar else []) + irmaos
    rel += [p for p in all_posts if p is not a and p not in rel][: max(0, 3 - len(rel))]
    rel = rel[:3]
    graph = [
        {'@type': 'BlogPosting', '@id': BASE + url + '#post', 'headline': a['titulo'], 'description': a['descricao'], 'inLanguage': 'pt-BR',
         'datePublished': a['publicado'], 'dateModified': a.get('atualizado', a['publicado']), 'mainEntityOfPage': BASE + url, 'image': BASE + '/og.png',
         'author': {'@type': 'Person', 'name': AUTOR['name'], 'jobTitle': AUTOR['role'], 'worksFor': {'@id': BASE + '/#org'}},
         'publisher': {'@type': 'Organization', '@id': BASE + '/#org', 'name': 'Oi Nanda', 'url': BASE + '/', 'logo': {'@type': 'ImageObject', 'url': BASE + '/favicon.png'}},
         'articleSection': nome, **({'isPartOf': {'@id': BASE + pilar['url'] + '#post'}} if pilar else {})},
        {'@type': 'BreadcrumbList', 'itemListElement': [
            {'@type': 'ListItem', 'position': 1, 'name': 'Início', 'item': BASE + '/'},
            {'@type': 'ListItem', 'position': 2, 'name': 'Blog', 'item': BASE + '/blog/'},
            {'@type': 'ListItem', 'position': 3, 'name': a['titulo'], 'item': BASE + url}]}]
    if faqs:
        graph.append({'@type': 'FAQPage', '@id': BASE + url + '#faq', 'mainEntity': [
            {'@type': 'Question', 'name': q, 'acceptedAnswer': {'@type': 'Answer', 'text': re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', r)}} for q, r in faqs]})
    ld = '<script type="application/ld+json">' + json.dumps({'@context': 'https://schema.org', '@graph': graph}, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/') + '</script>'
    head_extra = f'<meta property="article:published_time" content="{a["publicado"]}">{ld}'
    toc_html = ''.join(f'<li><a href="#{i}">{esc(t)}</a></li>' for i, t in toc)
    resumo = ''.join(f'<li>{ICONS["check"]}<span>{inline(x)}</span></li>' for x in a.get('resumo', []))
    serie = (f'<a class="srs" href="{pilar["url"]}"><span>Parte do guia</span><b>{esc(pilar["titulo"])}</b>{ICONS["arrow"]}</a>' if pilar else '')
    page = f'''<main class="ar" style="--k:{cor}"><div class="wrap">
<nav class="bc" aria-label="Você está em"><a href="/">Início</a><span>/</span><a href="/blog/">Blog</a><span>/</span><a href="/blog/#{a['ramo']}">{esc(nome)}</a></nav>
<header class="ah"><div class="aht"><span class="tg">{esc(TIPOS.get(a['tipo'], 'Artigo'))} · {esc(nome)}</span><h1>{esc(a['titulo'])}</h1><p class="ld">{inline(a['lead'])}</p>
<div class="by"><span class="av" aria-hidden="true">PF</span><div><b>{AUTOR['name']}</b><small>{AUTOR['role']} · {data_br(a.get('atualizado', a['publicado']))}</small></div></div>
<div class="fx"><span>{meta_line(a)}</span></div></div>
<div class="hv">{cover(a, "hero")}</div></header>
<div class="ag"><article>
{serie}
<section class="rs" aria-label="Resumo"><b>Resumo em 30 segundos</b><ul>{resumo}</ul></section>
<details class="tcm"><summary>Neste artigo</summary><ol class="toc">{toc_html}</ol></details>
{body}
<footer class="au"><span class="av" aria-hidden="true">PF</span><div><b>{AUTOR['name']}</b><small>{AUTOR['role']}</small><p>{AUTOR['bio']}</p></div></footer>
</article>
<aside class="sd"><div class="st"><b>Neste artigo</b><ol class="toc">{toc_html}</ol>
<div class="mini"><span class="ey">Oi Nanda</span><p>A Nanda responde seus clientes no WhatsApp na hora, com os seus preços.</p><a class="btn c" href="https://app.oinanda.com.br/cadastro">Testar 7 dias grátis</a><small>Sem cartão · cancele quando quiser</small></div></div></aside>
</div>
<section class="rl"><h2>Continue lendo</h2><div class="gr">{"".join(card(p) for p in rel)}</div></section>
</div></main>'''
    return shell(a.get('seo_titulo') or a['titulo'], a['descricao'], url, head_extra, page, tracking)


def index_page(posts, tracking):
    ordem = list(RAMOS)
    guias = sorted([p for p in posts if p['tipo'] == 'guia'], key=lambda p: (ordem.index(p['ramo']), p['publicado']))
    resto = sorted([p for p in posts if p['tipo'] != 'guia'], key=lambda p: p['publicado'], reverse=True)
    usados = [k for k in RAMOS if any(p['ramo'] == k for p in posts)]
    chips = '<button type="button" data-r="todos" aria-pressed="true">Todos</button>' + ''.join(
        f'<button type="button" data-r="{k}" aria-pressed="false">{esc(RAMOS[k][0])}</button>' for k in usados)
    ld = '<script type="application/ld+json">' + json.dumps({'@context': 'https://schema.org', '@type': 'Blog', '@id': BASE + '/blog/#blog', 'name': 'Blog do Oi Nanda',
          'url': BASE + '/blog/', 'inLanguage': 'pt-BR', 'publisher': {'@id': BASE + '/#org'},
          'blogPost': [{'@type': 'BlogPosting', 'headline': p['titulo'], 'url': BASE + p['url']} for p in posts if p.get('slug')]}, ensure_ascii=False, separators=(',', ':')) + '</script>'
    body = f'''<main class="bx"><header class="bh"><div class="wrap"><span class="ey">Blog do Oi Nanda</span><h1>Venda mais no WhatsApp <span class="hl">sem viver no celular</span></h1>
<p>Guias, mensagens prontas e respostas para o dia a dia de quem atende cliente pelo WhatsApp e pelo Instagram. Escrito para o seu ramo, para usar hoje.</p>
<div class="fl" role="group" aria-label="Filtrar por ramo">{chips}</div></div></header>
<div class="wrap"><section><h2 class="sh">Guias completos</h2><div class="gr">{card(guias[0], 'fe')}{"".join(card(p) for p in guias[1:])}</div></section>
<section><h2 class="sh">Mensagens prontas e respostas</h2><div class="gr">{"".join(card(p) for p in resto)}</div></section>
<aside class="cta wide"><div><span class="ey">Teste grátis por 7 dias</span><h2>Ou deixe a Nanda responder por você</h2><p>Ela atende na hora, a qualquer hora, com os seus preços, e passa para a sua equipe quem está pronto para fechar.</p><div class="ca"><a class="btn c" href="https://app.oinanda.com.br/cadastro">Testar 7 dias grátis</a><a class="lk" href="/">Ver como funciona {ICONS["arrow"]}</a></div></div></aside>
</div></main>'''
    return shell('Blog do Oi Nanda: vendas e atendimento pelo WhatsApp', 'Guias, mensagens prontas e respostas para quem vende pelo WhatsApp e Instagram: clínicas, salões, studios, imobiliárias, lojas e infoprodutores.',
                 '/blog/', ld, body, tracking)


# ---------------------------------------------------------------- estilo
CSS = '''
:root{--bg:#fff;--soft:#FFF6F1;--ink:#17212B;--ink2:#4B5968;--ink3:#8593A1;--line:#EFE6DF;--coral:#E8603F;--coral-ink:#C44A2C;--ok:#0A7C62;--wa:#25D366;--font:'Manrope',system-ui,-apple-system,'Segoe UI',sans-serif;--w:1160px}
*{box-sizing:border-box;margin:0;padding:0}html{scroll-behavior:smooth}[hidden]{display:none!important}
body{background:var(--bg);color:var(--ink);font-family:var(--font);font-size:17px;line-height:1.6;-webkit-font-smoothing:antialiased}a{color:inherit}
.wrap{max-width:var(--w);margin:0 auto;padding-left:max(20px,env(safe-area-inset-left,0px));padding-right:max(20px,env(safe-area-inset-right,0px))}
h1,h2,h3{font-weight:800;letter-spacing:-.03em;line-height:1.12;text-wrap:balance}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;font:inherit;font-weight:800;font-size:16px;padding:14px 24px;border-radius:14px;border:1.5px solid var(--line);background:#fff;color:var(--ink);text-decoration:none;transition:transform .15s,box-shadow .15s}
.btn:hover{transform:translateY(-1px)}.btn.p{background:var(--ink);border-color:var(--ink);color:#fff}.btn.c{background:var(--coral);border-color:var(--coral);color:#fff;box-shadow:0 10px 24px rgba(232,96,63,.28)}
.ey{font-size:12.5px;font-weight:800;letter-spacing:.08em;text-transform:uppercase;color:var(--coral-ink)}
.hl{background:linear-gradient(transparent 62%,#FFD9CB 62%);padding:0 .08em}
.pg{position:fixed;top:0;left:0;right:0;height:3px;background:var(--coral);transform:scaleX(0);transform-origin:0 0;z-index:20}
nav#nav{position:sticky;top:env(safe-area-inset-top,0px);z-index:9;background:rgba(255,255,255,.9);backdrop-filter:blur(12px);border-bottom:1px solid var(--line)}
nav#nav .wrap{display:flex;align-items:center;gap:28px;height:66px}
.logo{display:inline-flex;flex-direction:column;align-items:flex-start;background:var(--coral);border-radius:13px;padding:5px 12px 7px 11px;line-height:1;text-decoration:none}
.logo i{font-style:normal;font-weight:700;font-size:10px;background:#fff;color:var(--coral);border-radius:6px 6px 6px 2px;padding:1px 5px 2px;transform:rotate(-5deg);margin-bottom:2px}.logo b{color:#fff;font-size:20px;font-weight:700;letter-spacing:-.8px}
nav .links{display:flex;gap:24px}nav .links a{text-decoration:none;font-weight:600;font-size:15px;color:var(--ink2)}nav .links a:hover{color:var(--ink)}nav .sp{flex:1}
nav .in{font-weight:700;font-size:15px;text-decoration:none;color:var(--ink2)}nav .btn{padding:10px 18px;font-size:14.5px;border-radius:12px}
/* artigo */
.ar{padding-block:22px 72px}.bc{display:flex;flex-wrap:wrap;gap:8px;font-size:13.5px;color:var(--ink3)}.bc a{text-decoration:none;color:var(--ink2);font-weight:600}.bc a:hover{color:var(--coral-ink)}
.ah{padding-block:28px 8px}.tg{display:inline-block;font-size:12.5px;font-weight:800;color:var(--k,var(--coral-ink));background:color-mix(in srgb,var(--k,var(--coral)) 11%,#fff);border-radius:99px;padding:4px 11px}
.ah h1{font-size:clamp(30px,4.4vw,48px);margin:14px 0 14px}.ld{font-size:clamp(18px,1.8vw,20px);color:var(--ink2);line-height:1.55;max-width:44em}
.by{display:flex;align-items:center;gap:12px;margin-top:22px}.av{flex:none;width:42px;height:42px;border-radius:50%;background:var(--ink);color:#fff;display:grid;place-items:center;font-weight:800;font-size:14px}
.by b{display:block;font-size:15px}.by small{color:var(--ink3);font-size:13.5px}
.ag{display:grid;grid-template-columns:minmax(0,720px) 280px;gap:64px;justify-content:space-between;margin-top:30px}
article{min-width:0;font-size:18px;line-height:1.75;color:#26323E}
article>p,article li{color:#2B3744}article>p{margin:0 0 20px}article strong{color:var(--ink)}
article h2{font-size:clamp(24px,2.6vw,30px);margin:54px 0 16px;scroll-margin-top:90px}article h3{font-size:20px;margin:34px 0 10px;scroll-margin-top:90px}
article ul,article ol{margin:0 0 22px;padding-left:24px}article li{margin:8px 0;padding-left:4px}article li::marker{color:var(--coral);font-weight:800}
article a{color:var(--coral-ink);text-decoration-thickness:1.5px;text-underline-offset:3px;font-weight:600}
.srs{display:flex;align-items:center;gap:12px;text-decoration:none!important;border:1px solid var(--line);border-radius:14px;padding:12px 16px;margin-bottom:22px;color:var(--ink)!important;font-weight:400!important}
.srs span{font-size:12px;font-weight:800;text-transform:uppercase;letter-spacing:.06em;color:var(--ink3);white-space:nowrap}.srs b{flex:1;font-size:15px;line-height:1.35}.srs svg{width:18px;height:18px;color:var(--coral)}
.rs{background:var(--soft);border:1px solid #F7DCD0;border-radius:20px;padding:22px 24px;margin:0 0 28px}.rs b{font-size:14px;font-weight:800;text-transform:uppercase;letter-spacing:.06em;color:var(--coral-ink)}
.rs ul{list-style:none;padding:0;margin:12px 0 0}.rs li{display:flex;gap:10px;margin:10px 0;padding:0;font-size:16.5px;line-height:1.55}.rs li svg{flex:none;width:20px;height:20px;color:var(--ok);margin-top:3px}
.tcm{display:none;border:1px solid var(--line);border-radius:16px;padding:14px 18px;margin-bottom:26px}.tcm summary{font-weight:800;cursor:pointer;font-size:15.5px}.tcm .toc{margin-top:10px}
.toc{list-style:none;padding:0;counter-reset:t}.toc li{margin:0;padding:0}.toc a{display:block;text-decoration:none;color:var(--ink2);font-size:14.5px;line-height:1.4;padding:7px 0 7px 14px;border-left:2px solid var(--line);font-weight:600}
.toc a:hover{color:var(--ink)}.toc a.on{color:var(--coral-ink);border-color:var(--coral)}
.sd{min-width:0}.st{position:sticky;top:96px}.st>b{display:block;font-size:13px;font-weight:800;text-transform:uppercase;letter-spacing:.07em;color:var(--ink3);margin-bottom:12px}
.mini{margin-top:28px;border:1px solid var(--line);border-radius:20px;padding:20px;background:linear-gradient(180deg,#fff,var(--soft))}.mini p{font-size:15px;line-height:1.5;color:var(--ink2);margin:8px 0 14px}.mini .btn{width:100%;font-size:15px;padding:12px 16px}.mini small{display:block;text-align:center;font-size:12.5px;color:var(--ink3);margin-top:8px}
/* mensagem pronta: balão do WhatsApp */
.md{margin:22px 0 26px;border-radius:20px;background:#EFE7DD;background-image:radial-gradient(rgba(0,0,0,.035) 1px,transparent 1px);background-size:14px 14px;padding:14px 16px 18px;border:1px solid #E6DACC}
.md figcaption{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:12px}.md figcaption span{font-size:12.5px;line-height:1.35;font-weight:800;color:#5B4B3B;text-transform:uppercase;letter-spacing:.05em}
.cp{display:inline-flex;align-items:center;gap:6px;font:inherit;font-size:13.5px;font-weight:800;border:0;border-radius:99px;background:#fff;color:var(--ink);padding:7px 13px;cursor:pointer;box-shadow:0 2px 6px rgba(0,0,0,.08);min-height:36px}
.cp svg{width:15px;height:15px}.cp em{font-style:normal}.cp.ok{background:var(--ok);color:#fff}
.bb{position:relative;max-width:560px;margin-left:auto;background:#D9FDD3;border-radius:14px 4px 14px 14px;padding:10px 14px 22px;box-shadow:0 1px 1px rgba(0,0,0,.08)}
.bb p{font-size:16.5px;line-height:1.55;color:#111B21;margin:0}.bb mark{background:rgba(232,96,63,.14);color:#9A3A20;border-radius:4px;padding:0 3px;font-weight:700}
.bb small{position:absolute;right:10px;bottom:5px;display:flex;color:#53BDEB}.bb small svg{width:15px;height:15px;margin-left:-8px}
.tip{border-left:4px solid var(--coral);background:#FFF9F6;border-radius:0 16px 16px 0;padding:16px 20px;margin:24px 0}.tip b{display:flex;align-items:center;gap:8px;font-size:16px}.tip b svg{width:18px;height:18px;color:var(--coral)}.tip p{margin-top:6px;font-size:16.5px;color:var(--ink2)}
.tw{overflow-x:auto;margin:20px 0 28px;border:1px solid var(--line);border-radius:16px}
table{width:100%;border-collapse:collapse;font-size:15.5px;line-height:1.45}th{background:#FBF7F4;text-align:left;font-size:13px;text-transform:uppercase;letter-spacing:.04em;color:var(--ink3);padding:12px 16px}
td{padding:13px 16px;border-top:1px solid var(--line);vertical-align:top}
.fq details{border-bottom:1px solid var(--line)}.fq summary{list-style:none;cursor:pointer;font-weight:800;font-size:17.5px;padding:18px 36px 18px 0;position:relative;line-height:1.4}
.fq summary::-webkit-details-marker{display:none}.fq summary::after{content:"+";position:absolute;right:4px;top:14px;font-size:24px;color:var(--coral);font-weight:500}.fq details[open] summary::after{content:"–"}
.fq p{padding:0 0 18px;color:var(--ink2);font-size:17px;margin:0}
.au{display:flex;gap:14px;margin-top:48px;padding-top:28px;border-top:1px solid var(--line)}.au b{font-size:16px}.au small{display:block;color:var(--ink3);font-size:13.5px}.au p{font-size:15.5px;color:var(--ink2);margin-top:6px;line-height:1.55}
/* chamada */
.cta{display:grid;grid-template-columns:1fr 250px;gap:28px;align-items:center;background:radial-gradient(60% 90% at 100% 0,#FFE3D6 0,transparent 70%),var(--soft);border:1px solid #F7DCD0;color:var(--ink);border-radius:26px;padding:32px;margin:40px 0;overflow:hidden}
.cta h2{color:var(--ink);font-size:clamp(24px,2.6vw,30px);margin:8px 0 10px}.cta p{color:var(--ink2);font-size:16.5px;line-height:1.55;margin:0}
.ca{display:flex;flex-wrap:wrap;align-items:center;gap:12px 20px;margin-top:20px}.cta .lk{display:inline-flex;align-items:center;gap:6px;color:var(--ink)!important;font-weight:700;text-decoration:none;font-size:15.5px}.cta .lk svg{width:16px;height:16px}
.cb{display:flex;flex-direction:column;gap:8px}.cbm{font-size:14px;line-height:1.4;padding:9px 12px;border-radius:14px;max-width:92%}.cbm.i{background:#fff;color:var(--ink);box-shadow:0 1px 2px rgba(0,0,0,.06);align-self:flex-start;border-top-left-radius:4px}.cbm.o{background:#D9FDD3;color:#111B21;align-self:flex-end;border-top-right-radius:4px}
.cta.wide{margin:56px 0 80px}
/* cartões */
.rl{margin-top:72px}.rl h2,.sh{font-size:clamp(24px,2.6vw,30px);margin-bottom:20px}
.gr{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:22px}.gr.g2{grid-template-columns:repeat(2,minmax(0,1fr))}
.cd{display:flex;flex-direction:column;text-decoration:none;border:1px solid var(--line);border-radius:22px;overflow:hidden;background:#fff;transition:transform .18s,box-shadow .18s}
.cd:hover{transform:translateY(-3px);box-shadow:0 18px 40px -22px rgba(23,33,43,.35)}
.ct{padding:18px 20px 20px;display:flex;flex-direction:column;gap:8px;flex:1}.ct .tg{align-self:flex-start;--k:var(--ink2);font-size:12px}.ct h3{font-size:19px;line-height:1.3;letter-spacing:-.02em}.big .ct h3{font-size:23px}
.ct p{font-size:15px;color:var(--ink2);line-height:1.5}.ct small{margin-top:auto;padding-top:6px;display:flex;align-items:center;gap:6px;font-size:13px;color:var(--ink3);font-weight:600}.ct small svg{width:15px;height:15px}
.cd[data-r] .ct .tg{color:var(--ink2);background:#F4EFEB}
/* capas: uma cena de tela por ramo (guias) e por formato (satélites) */
.cv{position:relative;aspect-ratio:16/9;max-width:100%;overflow:hidden;display:grid;place-items:center;background:radial-gradient(70% 100% at 100% 0,color-mix(in srgb,var(--k) 26%,#fff) 0,transparent 70%),linear-gradient(135deg,color-mix(in srgb,var(--k) 6%,#fff),color-mix(in srgb,var(--k) 15%,#fff));color:var(--k)}
.cv .cvt{position:absolute;left:14px;top:12px;z-index:3;font-size:11px;font-weight:800;background:#fff;color:var(--k);border-radius:99px;padding:4px 10px;text-transform:uppercase;letter-spacing:.05em;box-shadow:0 2px 6px rgba(0,0,0,.06)}
.sn{width:76%;max-width:330px;font-size:12px;line-height:1.3;color:var(--ink);margin-top:16px}
.pn{background:#fff;border-radius:14px;padding:12px 14px;box-shadow:0 14px 30px -14px rgba(23,33,43,.35),0 1px 2px rgba(0,0,0,.05);transform:rotate(-1.5deg)}
.pn>b{display:flex;align-items:center;gap:6px;font-size:12.5px;margin-bottom:8px}.pn>b small{font-size:10px;font-weight:800;color:#fff;background:var(--k);border-radius:99px;padding:2px 7px}
.sn ul,.sn ol{list-style:none;padding:0;margin:0}
.sn-ag li{display:grid;grid-template-columns:38px 1fr auto;gap:6px;align-items:center;padding:5px 4px;border-top:1px solid #F2ECE7}.sn-ag li:first-child{border:0}
.sn-ag time{font-weight:800;color:var(--ink3);font-size:11px}.sn-ag span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.sn-ag em{font-style:normal;font-size:10px;font-weight:800;border-radius:99px;padding:2px 7px}
.sn-ag .ok em{background:#E6F6F0;color:var(--ok)}.sn-ag .wait em{background:#FFF4DC;color:#9A6A00}.sn-ag .free span{color:var(--k);font-weight:800}.sn-ag .free em{background:var(--k);color:#fff}.sn-ag .free{background:color-mix(in srgb,var(--k) 8%,#fff);border-radius:8px;border-top-color:transparent}
.sn-sl .gd{display:grid;grid-template-columns:repeat(4,1fr);gap:5px}.sn-sl .gd span{font-size:11px;font-weight:800;text-align:center;padding:6px 0;border-radius:8px;background:color-mix(in srgb,var(--k) 14%,#fff);color:var(--k)}
.sn-sl .wl,.sn-px .pw{display:flex;align-items:center;gap:5px;margin-top:9px;font-size:11px;font-weight:700;color:var(--ink2)}.sn-sl .wl svg,.sn-px .pw svg{width:13px;height:13px}
.sn-st ol li{display:flex;align-items:center;gap:8px;padding:5px 0;font-weight:700}.sn-st li i{width:20px;height:20px;border-radius:50%;display:grid;place-items:center;background:var(--ok);color:#fff}.sn-st li i svg{width:12px;height:12px}
.sn-st li.n i{background:var(--k)}.sn-st li.n span{color:var(--k)}.sn-st .pl{margin-top:8px;font-size:11px;font-weight:800;color:var(--ok);background:#E6F6F0;border-radius:8px;padding:5px 8px;display:inline-block}
.sn-im .ph,.sn-lj .ph{position:relative;height:60px;border-radius:10px;background:color-mix(in srgb,var(--k) 16%,#fff);display:grid;place-items:center;margin-bottom:8px}.sn-im .ph svg,.sn-lj .ph svg{width:32px;height:32px}
.sn-im .ph span{position:absolute;right:6px;top:6px;font-size:10px;font-weight:800;background:#fff;color:var(--k);border-radius:99px;padding:2px 7px}
.sn-im b,.sn-lj b,.sn-px b{display:block;font-size:13px}.sn-im small,.sn-lj small,.sn-px small{display:block;color:var(--ink3);font-size:11px;font-weight:600;margin-top:2px}
.vs,.ok{display:inline-flex;align-items:center;gap:5px;margin-top:8px;font-size:11px;font-weight:800;color:var(--ok);background:#E6F6F0;border-radius:8px;padding:5px 8px}.vs svg,.ok svg{width:12px;height:12px}
.sn-lj .pn{display:flex;gap:12px;align-items:center}.sn-lj .ph{flex:0 0 70px;height:92px;margin:0}.sn-lj .pi{min-width:0}.sn-lj .sz{display:flex;gap:4px;margin-top:7px}.sn-lj .sz span{font-size:10px;font-weight:800;border:1.5px solid #E9E2DC;border-radius:6px;padding:2px 6px;color:var(--ink2)}.sn-lj .sz .on{border-color:var(--k);background:var(--k);color:#fff}
.sn-px .pn>small{margin:0 0 2px}.sn-px .bar{height:6px;border-radius:99px;background:#F2ECE7;margin-top:8px;overflow:hidden}.sn-px .bar i{display:block;width:62%;height:100%;background:var(--k);border-radius:99px}
.sn-nt li{display:flex;align-items:center;gap:8px;padding:5px 0;border-top:1px solid #F2ECE7}.sn-nt li:first-child{border:0}.sn-nt li div{flex:1;min-width:0}.sn-nt li b{display:block;font-size:12px}.sn-nt li small{display:block;color:var(--ink3);font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sn-nt em{font-style:normal;font-size:10px;font-weight:800;color:#C0392B}.av2{flex:none;width:24px;height:24px;border-radius:50%;background:color-mix(in srgb,var(--k) 18%,#fff);color:var(--k);display:grid;place-items:center;font-weight:800;font-size:11px}
.sn-mod{display:flex;align-items:center;gap:18px;width:80%}.stw{position:relative;flex:1;min-width:0}
.stk{position:relative;z-index:2;background:#D9FDD3;border-radius:12px;padding:10px 12px 12px;box-shadow:0 12px 26px -12px rgba(23,33,43,.35);transform:rotate(-2deg)}
.stk.b1,.stk.b2{position:absolute;inset:0;z-index:1;background:#fff}.stk.b1{transform:rotate(3deg) translate(8px,4px)}.stk.b2{transform:rotate(7deg) translate(16px,8px);opacity:.7}
.stl{display:block;font-size:10px;font-weight:800;text-transform:uppercase;letter-spacing:.05em;color:#5B4B3B;margin-bottom:6px}.stk i{display:block;height:7px;border-radius:99px;background:rgba(17,27,33,.14);margin:5px 0}.stk i.s{width:60%}
.stk em{display:inline-flex;align-items:center;gap:4px;margin-top:6px;font-style:normal;font-size:10.5px;font-weight:800;background:#fff;border-radius:99px;padding:3px 8px;color:var(--ink)}.stk em svg{width:11px;height:11px}
.sn-mod .big{flex:none;display:flex;flex-direction:column;align-items:center;color:var(--k)}.sn-mod .big b{font-size:46px;line-height:1;letter-spacing:-.04em}.sn-mod .big span{font-size:10.5px;font-weight:800;text-align:center;text-transform:uppercase;letter-spacing:.04em;color:var(--ink2);margin-top:4px}
.sn-q{display:flex;flex-direction:column;align-items:flex-start;width:78%}.qb{background:#fff;border-radius:16px 16px 16px 4px;padding:12px 16px;font-size:17px;font-weight:800;line-height:1.3;box-shadow:0 14px 30px -14px rgba(23,33,43,.35);letter-spacing:-.01em}
.qs{margin:6px 0 0 6px;font-size:10.5px;color:var(--ink3);font-weight:600}.qs em{font-style:normal;color:#53BDEB}.qt{display:flex;gap:4px;margin:10px 0 0 6px;opacity:.35}.qt span{width:7px;height:7px;border-radius:50%;background:var(--ink2)}
/* capa com pessoa: a pessoa à esquerda, o aparelho à direita */
.cv.wp .pp{position:absolute;left:4%;bottom:0;height:92%;width:auto;max-width:none;z-index:1;filter:drop-shadow(0 18px 24px rgba(23,33,43,.18))}
.cv.wp .dv{left:68%;z-index:2}.cv.wp::after{content:"";position:absolute;left:-10%;bottom:-30%;width:70%;aspect-ratio:1;border-radius:50%;background:color-mix(in srgb,var(--k) 22%,#fff);z-index:0}
.cv.wp .pp,.cv.wp .dv{z-index:2}.cv.wp .cvt{z-index:5}.cv.wp .dv-nb{width:290px;left:66%}.cv.wp .pp{left:2%}
.cv.hero.wp .dv{left:72%;top:22%}.cv.hero.wp .dv-nb{transform:translateX(-50%) scale(.72)}.cv.hero.wp .dv-ph{transform:translateX(-50%) rotate(-5deg) scale(.9)}.cv.hero.wp .pp{left:-2%;height:96%}
/* aparelhos: celular e notebook em volta da cena dos guias */
.dv{position:absolute;left:50%;top:15%;transform-origin:50% 0}
.dv .sn{width:100%;max-width:none;margin:0}.dv .pn{transform:none;box-shadow:0 1px 3px rgba(0,0,0,.06);border-radius:12px}
.dv-ph{width:178px;transform:translateX(-50%) rotate(-5deg);background:#141C24;border-radius:30px;padding:8px;box-shadow:0 30px 50px -24px rgba(23,33,43,.55),inset 0 0 0 1.5px #2C3743}
.dv-ph .scr{position:relative;background:#F5F1EC;border-radius:23px;height:330px;overflow:hidden;padding:30px 9px 10px}
.dv-ph .scr::before{content:"";position:absolute;left:50%;top:7px;width:54px;height:15px;border-radius:99px;background:#141C24;transform:translateX(-50%)}
.dv-ph .sb{position:absolute;left:16px;right:16px;top:8px;display:flex;justify-content:space-between;font-size:9px;font-weight:800;color:var(--ink)}.dv-ph .sb i{width:16px;height:8px;border-radius:2px;border:1.5px solid var(--ink)}
.dv-ph .pn{padding:10px;font-size:11px}.dv-ph .pn>b{font-size:11.5px}
.dv-ph .sn-ag li{grid-template-columns:30px 1fr auto;gap:4px;font-size:10px}.dv-ph .sn-ag em{font-size:8.5px;padding:2px 5px}.dv-ph .sn-ag time{font-size:9.5px}
.dv-ph .sn-sl .gd{grid-template-columns:repeat(3,1fr)}.dv-ph .sn-sl .gd span:nth-child(n+7){display:none}
.dv-ph .sn-lj .pn{flex-direction:column;align-items:stretch}.dv-ph .sn-lj .ph{flex:none;height:84px;width:100%}
.dv-nb{width:340px;transform:translateX(-50%)}.dv-nb .lid{background:#141C24;border-radius:14px 14px 0 0;padding:9px 9px 0;box-shadow:0 30px 50px -24px rgba(23,33,43,.5)}
.dv-nb .scr{position:relative;background:#F5F1EC;border-radius:6px 6px 0 0;height:205px;overflow:hidden;padding:30px 16px 12px}
.dv-nb .tb{position:absolute;left:0;right:0;top:0;height:20px;background:#fff;border-bottom:1px solid #EEE6DF;display:flex;align-items:center;gap:4px;padding:0 9px}.dv-nb .tb i{width:6px;height:6px;border-radius:50%;background:#E2D9D1}.dv-nb .tb span{margin-left:8px;font-size:9px;font-weight:800;color:var(--ink3)}
.dv-nb .bs{height:11px;width:116%;margin-left:-8%;background:linear-gradient(#E4E8EC,#C9CFD5);border-radius:0 0 14px 14px}
.cd:not(.fe) .cv .dv{transform:translateX(-50%) scale(.86)}.cd:not(.fe) .cv .dv-ph{transform:translateX(-50%) rotate(-5deg) scale(.86)}
.cd.fe .cv .dv{top:12%;transform:translateX(-50%) scale(1.25)}.cd.fe .cv .dv-ph{transform:translateX(-50%) rotate(-5deg) scale(1.2)}
.cv.hero .dv{top:12%;transform:translateX(-50%) scale(1.02)}.cv.hero .dv-ph{transform:translateX(-50%) rotate(-5deg) scale(1.05)}
.cd.fe .cv .dv .sn,.cv.hero .dv .sn,.cd:not(.fe) .cv .dv .sn{transform:none;margin:0;width:100%}
.dv-ph .sn-ag li{grid-template-columns:30px auto 1fr}.dv-ph .sn-ag span{overflow:visible}.dv-ph .sn-ag em{justify-self:end}
.cv.hero{aspect-ratio:5/4.4;border-radius:26px;border:1px solid var(--line);box-shadow:0 30px 60px -34px rgba(23,33,43,.35)}.cv.hero .sn{transform:scale(1.18);margin-top:0;width:72%}.cv.hero .cvt{display:none}
.cd.fe .cv .sn{transform:scale(1.25)}
.cd:not(.fe) .cv{aspect-ratio:16/10}.cd:not(.fe) .cv .sn{transform:scale(.88);margin-top:22px}
.ct small i{width:3px;height:3px;border-radius:50%;background:var(--ink3);margin:0 4px}
.ah{display:grid;grid-template-columns:minmax(0,1fr) 360px;gap:56px;align-items:center;max-width:none}
.aht{max-width:780px}.fx{margin-top:18px}.fx span{display:inline-flex;align-items:center;gap:6px;font-size:13.5px;font-weight:700;color:var(--ink2);background:#F6F2EE;border-radius:99px;padding:6px 12px}
.fx svg{width:15px;height:15px}.fx i{width:3px;height:3px;border-radius:50%;background:var(--ink3);margin:0 4px}
/* índice */
.cd.fe{grid-column:1/-1;flex-direction:row}.cd.fe .cv{flex:0 0 56%;aspect-ratio:auto;min-height:300px}.cd.fe .ct{padding:32px 34px;justify-content:center}.cd.fe .ct h3{font-size:clamp(24px,2.4vw,30px)}.cd.fe .ct p{font-size:16.5px}
@media(max-width:860px){.cd.fe{flex-direction:column}.cd.fe .cv{flex:none;aspect-ratio:16/10;min-height:0}.cd.fe .ct{padding:20px}.cd.fe .cv .sn{transform:none}}

.bh{padding-block:clamp(40px,6vw,72px) 28px;background:radial-gradient(40% 70% at 10% 0,#FFE9DC 0,transparent 70%),radial-gradient(40% 70% at 95% 0,#EFEAFF 0,transparent 70%)}
.bh h1{font-size:clamp(34px,5vw,56px);margin:12px 0 14px;max-width:16em}.bh p{font-size:clamp(17px,1.8vw,19px);color:var(--ink2);max-width:40em}
.fl{display:flex;gap:8px;overflow-x:auto;margin-top:26px;padding-bottom:4px;scrollbar-width:none}.fl::-webkit-scrollbar{display:none}
.fl button{flex:none;font:inherit;font-size:14.5px;font-weight:700;border:1.5px solid var(--line);background:#fff;color:var(--ink2);border-radius:99px;padding:9px 16px;cursor:pointer;min-height:42px}
.fl button[aria-pressed="true"]{background:var(--ink);border-color:var(--ink);color:#fff}
.bx section{margin-top:44px}
/* rodapé (igual ao site) */
footer.ft{padding-block:56px 28px;background:#fff;border-top:1px solid var(--line);color:var(--ink2);font-size:14px}
.ft-g{display:grid;grid-template-columns:1.5fr 1.1fr 1fr 1.1fr .8fr;gap:32px}.ft-b p{margin:12px 0 14px;line-height:1.5;max-width:26em;color:var(--ink2)}
.ft-m{display:inline-flex;align-items:center;gap:6px;font-size:12.5px;font-weight:800;color:#0A7C62;background:#E6F6F0;border-radius:99px;padding:4px 10px}.ft-m svg{width:14px;height:14px}
.ft-w{display:flex;align-items:center;gap:8px;margin-top:14px;color:var(--ink);font-weight:700;text-decoration:none}.ft-w svg{width:18px;height:18px;color:#25D366}
.ft-c{display:flex;flex-direction:column;gap:9px}.ft-c b{font-size:12.5px;font-weight:800;letter-spacing:.06em;text-transform:uppercase;color:var(--ink);margin-bottom:4px}.ft-c a{color:var(--ink2);font-weight:500;line-height:1.35;text-decoration:none}.ft-c a:hover{color:var(--coral-ink)}
.ft-l{margin-top:40px;padding-top:20px;border-top:1px solid var(--line);font-size:13px;color:var(--ink3)}
.ck{position:fixed;left:max(18px,env(safe-area-inset-left,0px));bottom:max(18px,env(safe-area-inset-bottom,0px));z-index:60;max-width:380px;background:#fff;border:1px solid var(--line);border-radius:18px;padding:14px 16px;box-shadow:0 24px 50px -24px rgba(23,33,43,.45);display:flex;flex-direction:column;gap:10px}
.ck p{margin:0;font-size:13.5px;color:var(--ink2);line-height:1.45}.ck a{color:var(--ink);font-weight:700}.ck div{display:flex;gap:8px;justify-content:flex-end}
.ck button{font:inherit;font-size:13.5px;font-weight:800;border-radius:10px;padding:8px 16px;cursor:pointer;border:1px solid var(--line);background:#fff;color:var(--ink2)}.ck .ck-y{background:var(--ink);border-color:var(--ink);color:#fff}
@media(max-width:1040px){.ah{grid-template-columns:minmax(0,1fr)}.hv{display:none}.ag{grid-template-columns:minmax(0,1fr);gap:0}.sd{display:none}.tcm{display:block}.ag article{max-width:720px}}
@media(max-width:980px){.ft-g{grid-template-columns:1fr 1fr}.ft-b{grid-column:1/-1}.gr{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:860px){nav .links{display:none}nav .in{display:none}}
@media(max-width:640px){body{font-size:16.5px}article{font-size:17px}.gr,.gr.g2{grid-template-columns:minmax(0,1fr)}.cta{grid-template-columns:1fr;padding:26px 22px}.cb{display:none}
 .md{margin-left:-6px;margin-right:-6px;padding:12px 12px 16px}.bb p{font-size:16px}.cp{padding:6px 11px;font-size:13px}.md figcaption span{font-size:11.5px}.rs{padding:18px}.ah{padding-top:20px}
 table thead{display:none}table,tbody,tr,td{display:block;width:100%}tr{border-top:1px solid var(--line);padding:12px 16px}tr:first-child{border-top:0}td{border:0;padding:2px 0;font-size:15px}td:first-child{font-weight:800;font-size:16px;padding-bottom:4px}td:not(:first-child)::before{content:attr(data-l) ": ";font-weight:700;color:var(--ink3)}
 .ck{left:12px;right:84px;bottom:12px;max-width:none;padding:12px 14px}.ft-g{gap:28px 18px}}
@media(max-width:640px){.cd:not(.fe) .cv.wp .dv{left:70%}.cd:not(.fe) .cv.wp .dv-nb{transform:translateX(-50%) scale(.7)}.cd:not(.fe) .cv.wp .dv-ph{transform:translateX(-50%) rotate(-5deg) scale(.78)}}
@media(prefers-reduced-motion:reduce){html{scroll-behavior:auto}.cd,.btn{transition:none}}
'''


def tracking_blocks():
    """Medição e aviso de cookies: os mesmos do site (copiados do index.html, para não divergir)."""
    s = (SITE / 'index.html').read_text()
    a = s.index('<script>\n/* Google Analytics'); b = s.index('</script>', a) + 9
    c = s.index('<div class="ck" id="ck"'); d = s.index('</script>', c) + 9
    return s[a:b], s[c:d]


def footer_html():
    s = (SITE / 'index.html').read_text()
    f = s[s.index('<footer class="ft">'):s.index('</footer>') + 9]
    return f if 'href="/blog/"' in f else f.replace('<b>Conteúdo</b>', '<b>Conteúdo</b><a href="/blog/">Blog</a>', 1)


FOOTER = ''


def main(hoje=None):
    global FOOTER
    hoje = hoje or date.today().isoformat()
    FOOTER = footer_html()
    posts = sorted((parse(p) for p in SRC.glob('*.md')), key=lambda p: p['publicado'], reverse=True)
    no_ar = [p for p in posts if p['publicado'] <= hoje]
    tracking = tracking_blocks()
    OUT.mkdir(exist_ok=True)
    vivos = set()
    for p in no_ar:
        d = OUT / p['slug']; d.mkdir(exist_ok=True); vivos.add(p['slug'])
        (d / 'index.html').write_text(article_page(p, no_ar, tracking))
    for d in OUT.iterdir():  # artigo tirado da fila ou com data no futuro: some do site
        if d.is_dir() and d.name not in vivos and d.name != 'img':  # img/ guarda as fotos das capas
            for f in d.iterdir(): f.unlink()
            d.rmdir()
    (OUT / 'index.html').write_text(index_page(no_ar + [dict(e) for e in EXTRA], tracking))
    (OUT / 'posts.json').write_text(json.dumps([{'url': p['url'], 'publicado': p['publicado'], 'atualizado': p.get('atualizado', p['publicado'])} for p in no_ar], ensure_ascii=False))
    print(f'blog: {len(no_ar)} no ar, {len(posts) - len(no_ar)} na fila')
    import runpy; runpy.run_path(str(ROOT / 'deploy' / 'seo.py'), run_name='__main__')  # sitemap com os artigos


if __name__ == '__main__':
    main()
