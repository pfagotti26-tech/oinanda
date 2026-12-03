#!/usr/bin/env python3
"""Gera as landing pages por ramo (site/<slug>/index.html) a partir da página principal (site/index.html).

Uma fonte só: preço, prova, perguntas gerais, rodapé e visual vêm da página principal; cada ramo troca o topo,
ganha as dores do ramo, um dia de exemplo, as automações que JÁ VÊM PRONTAS no sistema (lidas de backend/niches.py,
nunca inventadas) e perguntas próprias. Os botões levam ao cadastro com o ramo já escolhido e a origem marcada (UTM).

Rodar depois de mudar a página principal ou os textos abaixo:  python3 deploy/lp-nichos.py
"""
import html, os, re, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'backend'))
import niches  # noqa: E402

E = html.escape
WA = '5511939425660'
APP = 'https://app.oinanda.com.br/cadastro'

NICHOS = {
 'clinicas': dict(seg='clinica', demo='clinica', nome='clínicas', title='Oi Nanda para clínicas: agenda cheia e orçamento que fecha pelo WhatsApp',
  desc='A Nanda responde a paciente na hora, marca a avaliação, confirma na véspera e retoma o orçamento parado. Para clínicas de estética, odontologia e saúde. A partir de R$ 89/mês.',
  badge='Para clínicas de estética, odontologia e saúde',
  h1='Agenda cheia, <span class="hl">menos falta</span> <br>e orçamento que fecha.',
  lead='A Nanda responde a paciente na hora, marca a avaliação na sua agenda, confirma na véspera e volta no orçamento que ficou parado. A recepção fica com quem precisa de gente.',
  dores=[('Falta na avaliação', 'A paciente marcou, ninguém lembrou e ela não veio. O horário vazio custou um anúncio.',
          'Confirmação com botão um dia antes e lembrete no dia para quem não respondeu. Faltou? A Nanda já oferece um novo horário.'),
         ('Orçamento parado', 'Recebeu o orçamento, ficou pensando, e ninguém voltou a falar com ela.',
          'No prazo certo, a Nanda retoma, tira a dúvida e oferece reservar o horário. Lembrada, não cobrada.'),
         ('Pergunta fora do horário', '"Quanto custa o botox?" às 22h de sábado. Na segunda, ela já marcou em outro lugar.',
          'Resposta em segundos, com os seus preços e as suas regras. O que é clínico vai direto para a equipe.'),
         ('Recepção sobrecarregada', 'Telefone, balcão e WhatsApp ao mesmo tempo. Alguém sempre fica esperando.',
          'A Nanda cuida do repetitivo e passa a conversa para a recepção quando a paciente quer fechar, com o resumo pronto.')],
  dia=[('07:00', 'Confirmações das avaliações de hoje saem sozinhas. Quem não respondeu recebe um lembrete às 10h.'),
       ('09:40', 'Um orçamento parado há 3 dias recebe a retomada. A paciente pede para marcar.'),
       ('12:30', '"Vocês fazem lipo de papada?" Não está no que a clínica ensinou: a Nanda não inventa e passa para a equipe.'),
       ('17:30', 'Chega uma paciente do anúncio de harmonização, com a origem marcada. Avaliação agendada.'),
       ('22:50', '"Quanto é a limpeza de pele?" Respondida com o seu preço. Avaliação marcada para sábado.'),
       ('Seg 8h', 'No painel: quem faltou, orçamentos em aberto e de onde veio cada paciente.')],
  nunca=['Dá orientação clínica ou diagnóstico', 'Inventa preço ou promete resultado', 'Esconde a conversa da equipe: tudo fica no histórico'],
  faq=[('A Nanda dá orientação clínica?', 'Não. Ela tira dúvidas de preço, horário e preparo que a clínica ensinou. Qualquer pergunta clínica, reação ou queixa vai para a equipe na hora.'),
       ('Ela cobra o sinal?', 'Se você quiser, ela manda a sua chave Pix ou o link de pagamento que você já usa. O dinheiro cai direto na sua conta.'),
       ('Funciona com a agenda que eu já uso?', 'A agenda fica no Oi Nanda, por profissional e por sala. Se você usa o Google Agenda, ele sincroniza.'),
       ('E a LGPD?', 'Cada pessoa do time só vê o que o papel dela permite, e fica registrado quem fez o quê. A paciente pode pedir para sair da lista a qualquer momento.')]),
 'saloes': dict(seg='salao', demo='salao', nome='salões', title='Oi Nanda para salões e barbearias: horário marcado pelo WhatsApp enquanto você atende',
  desc='A Nanda responde a cliente, mostra os horários livres de cada profissional, confirma na véspera e chama de volta quem sumiu. Para salões, barbearias e esmalterias. A partir de R$ 89/mês.',
  badge='Para salões, barbearias e esmalterias',
  h1='Horário marcado <span class="hl">pelo WhatsApp</span> <br>enquanto você atende.',
  lead='Com a mão no cabelo da cliente, não dá para responder o celular. A Nanda responde, mostra os horários livres de cada profissional, confirma na véspera e chama de volta quem sumiu.',
  dores=[('Celular apitando no meio do atendimento', 'Você para o que está fazendo para responder "quanto é a escova?" ou deixa a cliente esperando.',
          'A Nanda responde preço, horário e endereço sozinha. Você só olha o que precisa de você.'),
         ('Buraco na agenda', 'A cliente esquece, não vem, e o horário de sábado fica vazio.',
          'Confirmação na véspera com botão e lembrete no dia. Faltou? Ela já oferece outro horário.'),
         ('Cliente que some', 'Fez o corte uma vez, gostou e não voltou mais. Ninguém lembrou dela.',
          'Trinta dias depois, a Nanda chama de volta: "tá na hora de dar aquele trato, quer marcar?"'),
         ('Agenda no caderno', 'Cada profissional com a sua agenda, e a recepção tentando juntar tudo pelo WhatsApp.',
          'Uma agenda só, por profissional. A Nanda só oferece horário que está livre de verdade.')],
  dia=[('08:00', 'Lembretes do dia saem sozinhos. Quem não confirmou recebe um toque poucas horas antes.'),
       ('10:15', '"Tem horário pra unha hoje?" A Nanda olha a agenda da manicure e marca às 15h.'),
       ('13:40', 'Uma cliente pergunta de progressiva com formol. A Nanda não inventa: passa para a dona.'),
       ('19:30', 'Mensagem do Instagram: "quanto é corte e hidratação?" Respondida, horário marcado para quinta.'),
       ('21:10', 'Três clientes que não vêm há 30 dias recebem o convite para voltar. Duas marcam.'),
       ('Sáb 8h', 'Agenda cheia e confirmada antes de abrir a porta.')],
  nunca=['Marca em horário que já está ocupado', 'Inventa preço ou desconto', 'Promete o que só você pode avaliar, como química e coloração'],
  faq=[('Cada profissional tem a sua agenda?', 'Sim. A Nanda oferece os horários livres de cada um e respeita o tempo de cada serviço.'),
       ('E se a cliente quiser falar comigo?', 'A Nanda passa a conversa para você na hora, com o resumo. Você assume com um toque e ela para de responder.'),
       ('Funciona no Instagram também?', 'Funciona. Direct do Instagram, WhatsApp e Messenger caem na mesma caixa.'),
       ('Serve para barbearia?', 'Serve. Os preços, serviços e o jeito de falar são os que você ensinar.')]),
}

# só as automações que fazem sentido mostrar para o ramo (as de plataforma de curso ficam de fora)
SKIP = {'boleto_pix', 'carrinho', 'renova_7d', 'volta_7d'}

CSS = '''<style id="nx">
.nx-dor{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
.nx-d{background:#fff;border:1px solid var(--line);border-radius:22px;padding:22px 22px 20px;display:flex;flex-direction:column;gap:12px}
.nx-d h3{margin:0;font-size:18px;letter-spacing:-.01em}
.nx-d .sem{margin:0;color:var(--ink2);font-size:15px;line-height:1.5;padding-left:28px;position:relative}
.nx-d .com{margin:0;font-size:15px;line-height:1.5;padding:12px 14px 12px 42px;position:relative;background:var(--ok-soft);border-radius:14px;color:#0B4A3B}
.nx-d .sem::before{content:"✕";position:absolute;left:0;top:1px;width:20px;height:20px;border-radius:50%;background:var(--coral-soft);color:var(--coral-ink);font-size:11px;font-weight:800;display:grid;place-items:center}
.nx-d .com::before{content:"✓";position:absolute;left:14px;top:13px;width:20px;height:20px;border-radius:50%;background:var(--ok);color:#fff;font-size:11px;font-weight:800;display:grid;place-items:center}
.nx-dia{max-width:760px;margin:0 auto;display:flex;flex-direction:column;gap:0;position:relative}
.nx-dia::before{content:"";position:absolute;left:74px;top:10px;bottom:10px;width:2px;background:var(--coral-soft)}
.nx-h{display:grid;grid-template-columns:64px 22px minmax(0,1fr);gap:0 10px;align-items:start;padding:10px 0}
.nx-h time{font-weight:800;font-size:14px;color:var(--coral-ink);text-align:right;padding-top:2px;white-space:nowrap}
.nx-h i{width:14px;height:14px;border-radius:50%;background:#fff;border:3px solid var(--coral);margin:4px 0 0 1px;position:relative;z-index:1}
.nx-h p{margin:0;font-size:15.5px;line-height:1.55;color:var(--ink)}
.nx-ex{text-align:center;color:var(--ink3);font-size:13px;margin-top:14px}
.nx-au{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}
.nx-a{background:#fff;border:1px solid var(--line);border-radius:18px;padding:16px 18px}
.nx-a b{display:block;font-size:15px;margin-bottom:4px}.nx-a span{font-size:14px;color:var(--ink2);line-height:1.45}
.nx-st{display:flex;flex-wrap:wrap;justify-content:center;gap:8px;margin:0 auto 26px;max-width:760px}
.nx-st span{background:#fff;border:1px solid var(--line);border-radius:99px;padding:6px 13px;font-size:13.5px;font-weight:700;color:var(--ink2)}
.nx-st span+span::before{content:"→ ";color:var(--ink3);font-weight:600}
.nx-nv{display:flex;flex-wrap:wrap;justify-content:center;gap:10px;margin-top:22px}
.nx-nv span{display:inline-flex;align-items:center;gap:8px;background:#fff;border:1px solid var(--line);border-radius:14px;padding:8px 14px;font-size:14px;font-weight:600;max-width:100%;text-align:left}
.nx-nv span::before{content:"";flex:none;width:18px;height:18px;border-radius:50%;background:var(--coral-soft) url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23C44A2C' stroke-width='3' stroke-linecap='round'%3E%3Cpath d='M6 6l12 12M18 6 6 18'/%3E%3C/svg%3E") center/10px no-repeat}
.nx-lf{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:28px;align-items:center;background:#fff;border:1px solid var(--line);border-radius:26px;padding:clamp(22px,4vw,40px)}
.nx-lf h2{margin:0 0 8px;font-size:clamp(24px,3vw,32px);letter-spacing:-.02em}.nx-lf p{margin:0;color:var(--ink2)}
.nx-lf form{display:grid;gap:10px}.nx-lf input[type=text],.nx-lf input[type=tel]{font:inherit;font-size:16px;border:1px solid var(--line);border-radius:14px;padding:13px 14px;background:#fff;color:var(--ink);width:100%}
.nx-lf .ck{margin:0;font-size:13px;color:var(--ink3)}.nx-lf .hp{position:absolute;left:-9999px}
.nx-lf .ok{background:var(--ok-soft);color:#0B4A3B;border-radius:14px;padding:16px;font-weight:600}.nx-lf .er{color:var(--coral-ink);font-size:14px;min-height:1em}
@media (max-width:760px){.nx-dor,.nx-au,.nx-lf{grid-template-columns:1fr}.nx-dia::before{left:62px}.nx-h{grid-template-columns:52px 22px minmax(0,1fr)}}
.stage .tabs{display:none}
</style>'''

def secoes(slug, n):
    nk = niches.NICHES[n['seg']]
    au = [r for r in niches.recipes_for(n['seg']) if r['key'] not in SKIP][:6]
    etapas = [s[0] for s in nk['stages'] if s[1] != 'lost']
    dores = ''.join(f'<div class="nx-d"><h3>{E(t)}</h3><p class="sem">{E(a)}</p><p class="com">{E(b)}</p></div>' for t, a, b in n['dores'])
    dia = ''.join(f'<div class="nx-h"><time>{E(h)}</time><i></i><p>{E(t)}</p></div>' for h, t in n['dia'])
    auto = ''.join(f'<div class="nx-a"><b>{E(r["name"])}</b><span>{E(r["why"])}</span></div>' for r in au)
    return f'''
<section class="soft"><div class="wrap">
 <div class="head"><span class="eyb">O que trava a venda</span><h2>O que acontece hoje nas {E(n["nome"])}. E o que muda com a Nanda.</h2></div>
 <div class="nx-dor">{dores}</div>
</div></section>

<section><div class="wrap">
 <div class="head"><span class="eyb">Na prática</span><h2>Um dia com a Nanda</h2><p class="lead">Enquanto o time atende quem está na frente, ela cuida de quem está no WhatsApp.</p></div>
 <div class="nx-dia">{dia}</div>
 <p class="nx-ex">Dia de exemplo, para mostrar como funciona.</p>
 <div class="nx-nv">{''.join(f'<span>{E(x)}</span>' for x in n["nunca"])}</div>
 <p class="nx-ex">O que a Nanda nunca faz.</p>
</div></section>

<section class="soft"><div class="wrap">
 <div class="head"><span class="eyb">Já vem pronto</span><h2>Funil e automações montados para {E(n["nome"])}</h2><p class="lead">Você liga o que quiser e ajusta o texto. Nada sai sem você ver antes.</p></div>
 <div class="nx-st">{''.join(f'<span>{E(s)}</span>' for s in etapas)}</div>
 <div class="nx-au">{auto}</div>
</div></section>
'''

LEAD = '''
<section style="padding-top:0"><div class="wrap">
 <div class="nx-lf"><div><span class="eyb">Prefere conversar antes?</span><h2>A gente te chama no WhatsApp.</h2><p>Deixe seu nome e WhatsApp. Uma pessoa do time Oi Nanda te chama para tirar dúvidas e, se quiser, configurar junto com você.</p></div>
  <form id="nxF" novalidate><input class="hp" type="text" name="website" tabindex="-1" autocomplete="off" aria-hidden="true">
   <input type="text" name="name" placeholder="Seu nome" autocomplete="name" required minlength="2" maxlength="80">
   <input type="tel" name="phone" placeholder="Seu WhatsApp com DDD" autocomplete="tel" required inputmode="tel" maxlength="24">
   <p class="ck">Ao enviar, você aceita que o time do Oi Nanda te chame nesse WhatsApp. Nada de spam.</p>
   <button class="btn c" type="submit">Quero que me chamem</button><p class="er" id="nxE" role="alert"></p></form></div>
</div></section>
'''

def leadjs(seg, slug):
    return f'''<script>
(()=>{{const q=new URLSearchParams(location.search),keep=['utm_source','utm_medium','utm_campaign','utm_content','utm_term','gclid','fbclid'],ex=new URLSearchParams({{segmento:'{seg}',lp:'{slug}'}});
 keep.forEach(k=>{{if(q.get(k))ex.set(k,q.get(k))}});if(!q.get('utm_source'))ex.set('utm_source','site');if(!q.get('utm_campaign'))ex.set('utm_campaign','lp-{slug}');
 document.querySelectorAll('a[href^="https://app.oinanda.com.br/cadastro"]').forEach(a=>{{a.href='https://app.oinanda.com.br/cadastro?'+ex.toString()}});
 const f=document.getElementById('nxF');if(!f)return;f.onsubmit=async e=>{{e.preventDefault();const er=document.getElementById('nxE');er.textContent='';
  const d=new FormData(f),ph=(d.get('phone')||'').replace(/\\D/g,'');if((d.get('name')||'').trim().length<2)return er.textContent='Escreva seu nome.';if(ph.length<10)return er.textContent='Confira o WhatsApp: DDD e número.';
  const b=f.querySelector('button');b.disabled=true;b.textContent='Enviando...';
  try{{const r=await fetch('/api/site/lead',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{name:d.get('name').trim(),phone:d.get('phone'),segment:'{seg}',consent:true,source:'lp-{slug} '+[...ex].filter(([k])=>k.startsWith('utm')||k.endsWith('clid')).map(([k,v])=>k+'='+v).join('&'),website:d.get('website')||''}})}});
   const j=await r.json().catch(()=>({{}}));if(!r.ok)throw new Error(j.detail||'Não deu para enviar. Tente de novo.');
   f.outerHTML='<div class="ok">Recebido! Uma pessoa do time te chama no WhatsApp no horário comercial. Se preferir agora, <a href="https://wa.me/{WA}">chame a Nanda</a>.</div>'}}
  catch(x){{b.disabled=false;b.textContent='Quero que me chamem';er.textContent=x.message}}}}}})();
</script>'''

def gerar(slug, n, base):
    s = base
    def sub(old, new, count=1):
        nonlocal s
        if old not in s: raise SystemExit(f'[{slug}] não achei na página principal: {old[:70]}...')
        s = s.replace(old, new, count)
    sub(re.search(r'<title>.*?</title>', s).group(0), f'<title>{E(n["title"])}</title>')
    s = re.sub(r'(<meta name="description" content=")[^"]*', lambda m: m.group(1) + E(n['desc']), s, count=1)
    s = re.sub(r'(<meta property="og:description" content=")[^"]*', lambda m: m.group(1) + E(n['desc']), s, count=1)
    s = re.sub(r'(<meta property="og:title" content=")[^"]*', lambda m: m.group(1) + E(n['title']), s, count=1)
    s = re.sub(r'(<link rel="canonical" href=")[^"]*', lambda m: m.group(1) + f'https://oinanda.com.br/{slug}/', s, count=1)
    s = re.sub(r'(<meta property="og:url" content=")[^"]*', lambda m: m.group(1) + f'https://oinanda.com.br/{slug}/', s, count=1)
    # recursos relativos (imagens, vídeo) apontam para a raiz
    s = re.sub(r'(src|href|poster)="(?!https?:|/|#|mailto:|tel:|data:)([^"]+)"', r'\1="/\2"', s)
    s = s.replace("v.src='video/", "v.src='/video/")
    s = re.sub(r'(<h1>).*?(</h1>)', lambda m: m.group(1) + n['h1'] + m.group(2), s, count=1, flags=re.S)
    s = re.sub(r'(<header class="hero"><div class="wrap">\s*<span class="badge"><i>.*?</i>)[^<]*', lambda m: m.group(1) + E(n['badge']), s, count=1, flags=re.S)
    s = re.sub(r'(<header class="hero">.*?<p class="lead">).*?(</p>)', lambda m: m.group(1) + E(n['lead']) + m.group(2), s, count=1, flags=re.S)
    sub('Conversa de exemplo. Escolha o seu tipo de negócio acima.', 'Conversa de exemplo.')
    sub("play('clinica');", f"auto=false;play('{n['demo']}');")
    sub('\n<section id="como">', secoes(slug, n) + '\n<section id="como">')
    sub('\n<section class="fin">', LEAD + '\n<section class="fin">')
    # perguntas do ramo entram antes das gerais
    fq = ''.join(f'<details><summary>{E(a)}</summary><p>{E(b)}</p></details>' for a, b in n['faq'])
    sub('<div class="faq">\n', '<div class="faq">\n' + fq + '\n')
    sub('</head>', CSS + '</head>')
    sub('</body>', leadjs(n['seg'], slug) + '</body>')
    # o logo volta para a página principal
    s = s.replace('<a class="logo" href="#">', '<a class="logo" href="/">')
    os.makedirs(os.path.join(ROOT, 'site', slug), exist_ok=True)
    with open(os.path.join(ROOT, 'site', slug, 'index.html'), 'w') as f: f.write(s)
    return len(s)

if __name__ == '__main__':
    base = open(os.path.join(ROOT, 'site', 'index.html')).read()
    for slug, n in NICHOS.items():
        print(f'site/{slug}/index.html', gerar(slug, n, base), 'bytes')
