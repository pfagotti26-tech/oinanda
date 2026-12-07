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
       ('Funciona com a agenda que eu já uso?', 'A agenda fica no Oi Nanda, por profissional. Se você usa o Google Agenda, ele sincroniza.'),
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
 'studios': dict(seg='studio', demo='studio', nome='studios e academias', title='Oi Nanda para studios e academias: aula experimental marcada e aluno que não some',
  desc='A Nanda responde quem chega pelo WhatsApp e Instagram, marca a aula experimental, puxa a matrícula e chama de volta o aluno que sumiu. Para pilates, funcional, academias e boxes. A partir de R$ 89/mês.',
  badge='Para studios de pilates, funcional, academias e boxes',
  h1='Aula experimental marcada. <br><span class="hl">Aluno que não some.</span>',
  lead='A Nanda responde quem chega pelo anúncio ou pelo Instagram, marca a aula experimental, chama para a matrícula enquanto a experiência está fresca e traz de volta quem parou de aparecer.',
  dores=[('Lead do anúncio esfriando', 'A pessoa perguntou o valor às 21h. Quando alguém respondeu, no dia seguinte, ela já tinha esquecido.',
          'Resposta em segundos, com os seus planos. Ela já sai da conversa com a aula experimental marcada.'),
         ('Experimental que não vira matrícula', 'Fez a aula, gostou, disse que ia pensar. Ninguém voltou a falar com ela.',
          'Depois da aula, a Nanda chama enquanto a experiência está fresca e tira as dúvidas sobre os planos.'),
         ('Aluno que some', 'Pagou o trimestre, foi três semanas e sumiu. Na renovação, já não volta.',
          'Sem aparecer há 30 dias? A Nanda chama de volta, com cuidado, antes de virar cancelamento.'),
         ('Renovação esquecida', 'O plano venceu e ninguém avisou. O aluno ficou sem treinar e foi para outro lugar.',
          'Sete dias antes de vencer, a Nanda lembra e deixa a renovação garantida.')],
  dia=[('06:30', 'Lembretes das aulas experimentais de hoje saem sozinhos. Quem não confirmou recebe um toque perto do horário.'),
       ('09:00', 'Uma aluna que fez a experimental ontem recebe o convite para a matrícula. Fecha o trimestral.'),
       ('12:20', '"Pilates ajuda na hérnia de disco?" A Nanda não dá orientação de saúde: passa para o professor.'),
       ('18:45', 'Lead do anúncio pergunta valores. A Nanda responde e marca a experimental para sábado.'),
       ('21:30', 'Cinco alunos que não aparecem há 30 dias recebem uma mensagem. Dois respondem e voltam na semana.'),
       ('Seg 7h', 'No painel: experimentais marcadas, matrículas da semana e quem está para vencer.')],
  nunca=['Dá orientação de saúde ou de lesão', 'Inventa plano, preço ou desconto', 'Marca aula em turma que já está cheia'],
  faq=[('A Nanda marca a aula experimental na minha agenda?', 'Marca. Ela só oferece horário livre de verdade, por professor ou por turma, e confirma na véspera.'),
       ('Ela vende o plano?', 'Ela explica os planos que você ensinou e manda o seu link ou a sua chave Pix quando o aluno quer fechar. Quem quer negociar vai para você.'),
       ('Serve para box de crossfit e academia grande?', 'Serve. Você pode ter várias pessoas do time no mesmo número, cada conversa com um dono.'),
       ('E a avaliação física ou de saúde?', 'A Nanda não faz. Qualquer pergunta de saúde vai direto para o professor.')],
  skip={'boleto_pix', 'carrinho', 'esfriou_1'}),
 'imobiliarias': dict(seg='imobiliaria', demo='imob', nome='imobiliárias', title='Oi Nanda para imobiliárias e corretores: lead do portal atendido na hora e visita marcada',
  desc='A Nanda responde o lead do portal e do anúncio na hora, qualifica, marca a visita e passa para o corretor quem está pronto para fazer proposta. A partir de R$ 89/mês.',
  badge='Para imobiliárias e corretores',
  h1='Lead do portal atendido <span class="hl">na hora.</span> <br>Visita marcada.',
  lead='Quem pergunta de um imóvel pergunta em cinco imobiliárias ao mesmo tempo. A Nanda responde primeiro, entende o que a pessoa procura, marca a visita e passa para o corretor com o resumo pronto.',
  dores=[('Lead que esfria em minutos', 'O interessado mandou mensagem às 20h. O corretor viu às 9h, e ele já tinha visitado com outra imobiliária.',
          'Resposta em segundos, a qualquer hora, com os dados do imóvel que você cadastrou.'),
         ('Corretor perdendo tempo com curioso', 'Metade das conversas é de quem não tem renda, não tem fiador ou só quer saber o preço.',
          'A Nanda faz as perguntas que você definir e passa para o corretor só quem está pronto.'),
         ('Visita marcada que não acontece', 'O corretor foi até o imóvel e o cliente não apareceu.',
          'Confirmação na véspera e lembrete no dia. Desmarcou? Ela já oferece outro horário.'),
         ('Depois da visita, silêncio', 'O cliente gostou, disse que ia conversar em casa e ninguém voltou a falar com ele.',
          'Depois da visita, a Nanda mantém o contato e avisa o corretor quando ele quer fazer proposta.')],
  dia=[('08:10', 'Lembretes das visitas de hoje saem sozinhos, com o endereço.'),
       ('11:30', 'Lead do portal pergunta se o apartamento aceita pet. A Nanda responde com o que está cadastrado.'),
       ('14:00', '"Vocês fazem por 3.800?" Proposta de valor vai direto para o corretor, com o resumo.'),
       ('20:45', 'Interessado em 2 dormitórios na Saúde: a Nanda pergunta renda, garantia e prazo, e marca a visita para sábado.'),
       ('22:15', 'Um cliente pergunta de um imóvel que não está na lista. A Nanda não inventa preço: anota e passa para o time.'),
       ('Seg 8h', 'No painel: visitas da semana, propostas em aberto e de qual portal veio cada lead.')],
  nunca=['Informa preço de imóvel que não está cadastrado', 'Dá orientação jurídica', 'Negocia valor: proposta vai sempre para o corretor'],
  faq=[('A Nanda sabe dos meus imóveis?', 'Ela responde com os imóveis e as condições que você ensinar. O que não estiver cadastrado, ela não inventa: passa para o time.'),
       ('Cada corretor tem o seu atendimento?', 'Sim. Todos atendem no mesmo número, cada conversa com um dono. Se um corretor sai, os clientes ficam na imobiliária.'),
       ('Ela marca a visita na agenda do corretor?', 'Marca, nos horários livres de cada corretor, e confirma na véspera.'),
       ('Funciona com lead de portal?', 'Funciona para quem chega pelo WhatsApp, Instagram e Messenger, incluindo o lead do portal que chama no WhatsApp.')]),
 'lojas': dict(seg='loja', demo='loja', nome='lojas', title='Oi Nanda para lojas: venda no WhatsApp e no Instagram, até às 23h',
  desc='A Nanda responde preço, tamanho e frete no WhatsApp e no Instagram, manda o seu link de pagamento e chama de volta quem pediu preço e sumiu. Para lojas físicas e e-commerce. A partir de R$ 89/mês.',
  badge='Para lojas físicas e e-commerce',
  h1='Quem pergunta o preço <br><span class="hl">leva para casa.</span>',
  lead='"Tem no M?", "quanto é o frete?", "aceita Pix?". A Nanda responde na hora, no WhatsApp e no Direct, manda o seu link de pagamento e chama de volta quem pediu preço e sumiu.',
  dores=[('Direct lotado depois do post', 'O post bombou e chegaram 80 mensagens perguntando preço. Metade ficou sem resposta.',
          'A Nanda responde preço, tamanho, frete e prazo de entrega de todo mundo, no WhatsApp e no Instagram.'),
         ('Pediu preço e sumiu', 'A cliente perguntou, achou caro ou se distraiu, e ninguém voltou a falar com ela.',
          'No dia seguinte, a Nanda retoma com educação e tira a dúvida que faltava.'),
         ('Pix gerado e não pago', 'Gerou o pagamento no site e não terminou. A venda ficou no caminho.',
          'Conecte a sua plataforma e a Nanda chama no WhatsApp quem parou no pagamento, com o link e a ajuda.'),
         ('Cliente que compra uma vez só', 'Comprou, gostou e não voltou mais. A loja não lembra dela.',
          'Depois de 45 dias, a Nanda convida para a próxima compra com o que chegou de novo.')],
  dia=[('09:15', '"Chegou meu pedido?" A Nanda responde o que pode e passa para o time quem tem problema com entrega.'),
       ('11:40', 'Três clientes que pediram preço ontem recebem a retomada. Uma fecha no Pix.'),
       ('15:20', '"Tem a calça no 48?" Tamanho fora da lista: a Nanda não promete estoque e chama o time.'),
       ('20:00', 'Post novo no Instagram. A Nanda responde as 40 mensagens do Direct com preço e link.'),
       ('23:10', 'Uma cliente fecha dois vestidos pelo WhatsApp, com o seu link de pagamento.'),
       ('Seg 9h', 'No painel: vendas da semana, quem parou no pagamento e de onde veio cada cliente.')],
  nunca=['Promete estoque sem conferir', 'Inventa desconto ou frete', 'Esconde problema de entrega: vai direto para o time'],
  faq=[('Funciona no Direct do Instagram?', 'Funciona. Instagram, WhatsApp e Messenger caem na mesma caixa, e a Nanda responde nos três.'),
       ('Ela recebe o pagamento?', 'Ela manda o link ou a chave Pix que você já usa. O dinheiro cai direto na sua conta.'),
       ('Conecta com a minha loja virtual?', 'Conecta com plataformas de pagamento como Mercado Pago, Asaas e Stripe: venda aprovada entra sozinha e quem parou no pagamento é chamado de volta.'),
       ('E troca e defeito?', 'A Nanda explica a política que você ensinou. Problema de pedido vai sempre para uma pessoa do time.')],
  skip={'renova_7d', 'volta_7d', 'esfriou_3'}),
 'infoprodutos': dict(seg='lancamento', demo='info', nome='infoprodutos', title='Oi Nanda para infoprodutos e lançamentos: todo lead respondido e boleto recuperado',
  desc='A Nanda responde todos os leads do lançamento na hora, tira dúvidas do curso, recupera boleto e Pix sem pagar e passa para o closer quem está pronto. Integra com Hotmart, Kiwify e Eduzz. A partir de R$ 89/mês.',
  badge='Para infoprodutores, cursos online e mentorias',
  h1='Todo lead respondido. <br><span class="hl">Boleto recuperado.</span>',
  lead='No carrinho aberto, chegam centenas de mensagens ao mesmo tempo. A Nanda responde todas, pelo nome, tira as dúvidas do curso, recupera quem gerou boleto e não pagou e passa para o closer quem está pronto.',
  dores=[('Carrinho aberto, time afogado', 'Abriu o carrinho e chegaram 500 mensagens. O time respondeu 100.',
          'A Nanda responde todas na hora, com o que você ensinou sobre o produto. Ninguém espera.'),
         ('Boleto e Pix esquecidos', 'Gerou o boleto, ficou com dúvida, e ninguém perguntou se precisava de ajuda.',
          'Chega da Hotmart, Kiwify ou Eduzz e a Nanda chama no WhatsApp com o link e a ajuda. Quem já pagou sai da lista sozinho.'),
         ('Closer falando com quem não vai comprar', 'O time passa o dia em conversa de curioso e perde quem estava pronto.',
          'A Nanda tira as dúvidas e passa para o closer só quem quer comprar, com o resumo da conversa.'),
         ('Dois vendedores na mesma pessoa', 'Cada um manda uma mensagem diferente. O lead percebe e desconfia.',
          'Cada conversa tem um dono. Quem assume vê tudo que já foi falado.')],
  dia=[('08:00', 'Quem gerou boleto ontem e não pagou recebe uma mensagem com o link e a ajuda.'),
       ('10:30', '"Serve para quem está começando?" A Nanda responde com o que você ensinou sobre o curso.'),
       ('14:15', 'Um lead pergunta se dá para parcelar em 12x. Respondido, com o link do checkout.'),
       ('20:00', 'Carrinho aberto: 300 mensagens em uma hora. Todas respondidas, pelo nome.'),
       ('21:40', 'Quem está pronto para fechar vai para o closer, com o resumo da conversa.'),
       ('Dia seguinte', 'No painel: vendas aprovadas, boletos recuperados e de qual anúncio veio cada lead.')],
  nunca=['Promete resultado ou ganho com o curso', 'Inventa bônus, desconto ou prazo', 'Manda mensagem para quem já pagou'],
  faq=[('Integra com Hotmart, Kiwify e Eduzz?', 'Integra. Venda aprovada entra sozinha no funil e boleto, Pix e carrinho abandonado viram mensagem no WhatsApp.'),
       ('Aguenta o volume de um lançamento?', 'Aguenta. A Nanda responde várias conversas ao mesmo tempo e o time pega só quem precisa de gente.'),
       ('Posso ter vários closers?', 'Pode. Cada pessoa do time tem o seu login e as conversas podem ser divididas por rodízio.'),
       ('A Meta cobra pelas mensagens?', 'Responder quem te chama é grátis por 24 horas. Mensagem que você inicia, como a de boleto, custa centavos e o valor aparece antes de enviar.')],
  skip=set()),
}

# conversas de exemplo dos ramos que a página principal não mostra
DEMOS = """N.studio={t:'Studio',c:'#5B47C9',who:['Juliana Reis','Instagram'],h:'21:12',st:['Novo contato','Experimental marcada','Fez a aula','Matriculou'],at:1,
 sum:'Quer pilates para dor nas costas. Experimental marcada sábado, 9h. Prefere manhã.',
 m:[['in','Oi! Quanto é o pilates?'],['out','Oi, Juliana! O plano de 2x por semana sai R$ 320 por mês, e a primeira aula é grátis. Quer marcar uma experimental?'],['in','quero! sábado de manhã tem?'],['out','Tenho sábado às 9h ou às 10h. Qual fica melhor?'],['in','9h'],['note','Aula experimental marcada · sábado, 9h']],
 l:[['Juliana Reis','9h','agora'],['Marcos P.','Paguei o trimestral!','20 min'],['Renata','Tem aula domingo?','1 h']]};
N.info={t:'Infoproduto',c:'#0E7C86',who:['Bruno Alves','WhatsApp'],h:'22:40',st:['Novo lead','Interessado','Link enviado','Comprou'],at:3,
 sum:'Viu a aula 3, estava com dúvida sobre parcelamento. Comprou em 12x no cartão.',
 m:[['in','Vi a aula 3. O curso serve pra quem tá começando?'],['out','Serve sim, Bruno! O módulo 1 começa do zero e você tem 7 dias de garantia. Quer o link?'],['in','parcela em 12x?'],['out','Parcela sim, em até 12x no cartão. Aqui está o link: pay.exemplo.com/curso'],['in','comprei!'],['note','Venda aprovada · entrou no funil']],
 l:[['Bruno Alves','comprei!','agora'],['Carla M.','Gerei o boleto','30 min'],['Diego','Tem certificado?','1 h']]};
"""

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
    au = [r for r in niches.recipes_for(n['seg']) if r['key'] not in n.get('skip', SKIP)][:6]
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
   window.oiTrack&&oiTrack('generate_lead',{{lp:'{slug}',segmento:'{seg}'}});window.oiFB&&oiFB('Lead',{{content_name:'{slug}',content_category:'formulario'}});
   f.outerHTML='<div class="ok">Recebido! Uma pessoa do time te chama no WhatsApp no horário comercial. Se preferir agora, <a href="https://wa.me/{WA}">chame a Nanda</a>.</div>'}}
  catch(x){{b.disabled=false;b.textContent='Quero que me chamem';er.textContent=x.message}}}}}})();
</script>'''

# conversa no celular do topo, por ramo (nomes fictícios)
PH = {
 'clinica': ('Clínica Bella','CB',[('me','Oi! Quanto custa a limpeza de pele?','22:47'),('it','Oi, Helena! A limpeza de pele é R$ 180 e leva uns 60 minutos. Tenho sábado às 9h ou 10h30. Qual fica melhor?','22:47'),('me','10h30!','22:48'),('it','Marcado: sábado, 10h30. Te lembro na sexta.','22:48')]),
 'salao': ('Bella Hair','BH',[('me','Oi! Tem horário pra escova amanhã?','21:12'),('it','Oi, Bruna! Tenho amanhã às 14h e às 16h. A escova sai por R$ 70. Qual prefere?','21:12'),('me','16h!','21:13'),('it','Marcado: amanhã, 16h. Te lembro de manhã.','21:13')]),
 'studio': ('Studio Movimento','SM',[('me','Quanto é o pilates 2x por semana?','20:31'),('it','Oi, Carla! O plano 2x por semana é R$ 280 por mês. Quer fazer uma aula experimental grátis?','20:31'),('me','Quero!','20:32'),('it','Tenho quinta às 7h ou às 18h. Qual fica melhor?','20:32')]),
 'imob': ('Lar Imóveis','LI',[('me','O apê da Rua das Flores ainda está disponível?','23:02'),('it','Está sim, Rafael! 2 quartos, R$ 2.300 + condomínio. Quer visitar?','23:02'),('me','Amanhã dá?','23:03'),('it','Dá sim! O corretor vai te chamar agora para combinar o horário.','23:03')]),
 'loja': ('Loja Aurora','LA',[('me','Tem o vestido azul no M?','22:15'),('it','Tem sim, Juliana! Sai por R$ 189 e chega amanhã. Quer que eu separe?','22:15'),('me','Quero!','22:16'),('it','Separado! Te mando o link de pagamento agora.','22:16')]),
 'info': ('Método Leve','ML',[('me','O curso tem certificado?','00:40'),('it','Tem sim, Patrícia! São 8 módulos, acesso por 1 ano e certificado. Sai por R$ 497, à vista ou parcelado no cartão.','00:40'),('me','Como faço pra comprar?','00:41'),('it','Te mando o link agora. Qualquer dúvida, é só chamar.','00:41')]),
}
def phone(k):
    n,ini,ms=PH[k]
    c=''.join(f'<p class="{d}">{t}<i>{h}{" ✓✓" if d=="me" else ""}</i></p>' for d,t,h in ms)
    return (f'<div class="ph"><div class="ph-s"><span>9:41</span><i></i></div><div class="ph-h"><span class="bk">‹</span><span class="pa">{ini}</span><span><b>{n}</b><small>online</small></span></div>'
            f'<div class="ph-c"><span class="dt">Hoje</span>{c}</div><div class="ph-f"><span>Mensagem</span></div></div><!--/ph-->')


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
    sub("const K=Object.keys(N);", DEMOS + "const K=Object.keys(N);")
    s = re.sub(r'<div class="ph">.*?<!--/ph-->', lambda m: phone(n['demo']), s, count=1, flags=re.S)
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
    # canônico, dados estruturados, sitemap e robots ficam sempre em dia com as páginas
    import runpy; runpy.run_path(os.path.join(ROOT, 'deploy', 'seo.py'), run_name='__main__')
