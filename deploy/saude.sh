#!/usr/bin/env bash
# Saúde do servidor, a cada minuto: grava uma linha em /var/log/oinanda-saude.log e avisa no celular (ntfy) quando ficar lento.
# Colunas: hora · resposta do sistema (ms, inclui o banco) · carga · CPU roubada pelo vizinho (%) · CPU livre (%) · memória livre (MB) · swap usado (MB) · conexões SSH abertas · conexões HTTPS
# Ver as últimas: bash saude.sh ver   (ou: tail -n 60 /var/log/oinanda-saude.log)
cd "$(dirname "$0")"
LOG=/var/log/oinanda-saude.log
if [ "${1:-}" = ver ]; then
  echo "hora                      resp_ms carga roubada% livre% mem_MB swap_MB ssh https"; tail -n "${2:-60}" "$LOG"; exit 0
fi
TOPIC="$(grep '^NTFY_TOPIC=' .env 2>/dev/null | cut -d= -f2- | tr -d '"')"
avisa(){ [ -n "$TOPIC" ] && curl -fsS -m 10 -H "Title: Oi Nanda" -H "Priority: high" -d "$1" "https://ntfy.sh/$TOPIC" >/dev/null || true; }
# resposta do sistema pelo mesmo caminho dos clientes (Caddy + API + banco), medida aqui dentro
r=$(curl -s -o /dev/null -m 20 -w '%{http_code} %{time_total}' --resolve app.oinanda.com.br:443:127.0.0.1 https://app.oinanda.com.br/api/health 2>/dev/null)
ms=$(echo "$r" | awk '$1==200{printf "%d", $2*1000}')
[ -z "$ms" ] && ms=99999   # não respondeu (ou respondeu erro): conta como fora do ar
# CPU em 2 segundos: roubada (steal) e livre (idle)
read -r st id < <(vmstat 2 2 | tail -1 | awk '{print $17, $15}')
carga=$(cut -d' ' -f1 /proc/loadavg)
mem=$(awk '/MemAvailable/{printf "%d",$2/1024}' /proc/meminfo)
swap=$(awk '/SwapTotal/{t=$2}/SwapFree/{f=$2}END{printf "%d",(t-f)/1024}' /proc/meminfo)
ssh=$(ss -Htn state established '( sport = :22 )' 2>/dev/null | wc -l)
https=$(ss -Htn state established '( sport = :443 )' 2>/dev/null | wc -l)
printf '%s %7s %5s %8s %6s %6s %7s %3s %5s\n' "$(date -Is)" "$ms" "$carga" "${st:-?}" "${id:-?}" "$mem" "$swap" "$ssh" "$https" >> "$LOG"
# aviso: 2 minutos seguidos lento (> 2 s) ou o vizinho roubando > 25% da CPU
STATE=/var/tmp/oinanda-saude.lento
ruim=""
[ "$ms" -gt 2000 ] && ruim="respondendo em $((ms/1000)) s"
[ "${st:-0}" -gt 25 ] 2>/dev/null && ruim="${ruim:+$ruim, }servidor vizinho usando ${st}% da CPU"
if [ -n "$ruim" ]; then
  n=$(( $(cat "$STATE" 2>/dev/null || echo 0) + 1 )); echo $n > "$STATE"
  [ "$n" = 2 ] && avisa "Sistema lento: $ruim (memória livre ${mem} MB, carga $carga). Detalhes: bash saude.sh ver"
else
  [ -f "$STATE" ] && [ "$(cat "$STATE")" -ge 2 ] && avisa "Sistema voltou ao normal (resposta em ${ms} ms)."
  rm -f "$STATE"
fi
exit 0
