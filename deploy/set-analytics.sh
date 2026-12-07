#!/usr/bin/env bash
# Liga o cadastro como conversão: o servidor avisa o Google Analytics a cada conta nova.
# A chave vem do Analytics (Admin › Fluxos de dados › Site e app Oi Nanda › Chaves secretas da API Measurement Protocol).
# Ela não aparece na tela nem no histórico.
set -euo pipefail
cd "$(dirname "$0")"
bash ensure-env.sh
read -rsp "Cole a chave secreta do Analytics (não aparece enquanto cola) e aperte Enter: " KEY; echo
KEY="$(printf '%s' "$KEY" | sed 's/\x1b\[20[01]~//g' | tr -cd 'A-Za-z0-9_-')"
[ ${#KEY} -ge 16 ] || { echo "Chave vazia ou curta demais. Nada foi alterado."; exit 1; }
echo "Chave recebida: começa com ${KEY:0:4}… e tem ${#KEY} caracteres."
CODE=$(curl -s -o /dev/null -w '%{http_code}' -X POST "https://www.google-analytics.com/mp/collect?measurement_id=G-R0DJQRKMH0&api_secret=$KEY" \
  -H 'Content-Type: application/json' -d '{"client_id":"1.1","events":[{"name":"teste_servidor","params":{"engagement_time_msec":1}}]}')
[ "$CODE" = "204" ] || [ "$CODE" = "200" ] || { echo "O Google não aceitou o envio (código $CODE). Nada foi alterado."; exit 1; }
sed -i '/^GA_MP_SECRET=/d' .env
echo "GA_MP_SECRET=$KEY" >> .env
docker compose up -d --force-recreate api >/dev/null
echo "PRONTO: cadastros novos passam a aparecer no Analytics como sign_up."
