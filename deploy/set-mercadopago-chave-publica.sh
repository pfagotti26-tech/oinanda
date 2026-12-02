#!/usr/bin/env bash
# Pagamento com cartão dentro do Oi Nanda (sem sair para a página do Mercado Pago).
# 1º passo: guarda a Public Key. Só o admin (Paulo) vê o formulário novo, para conferir.
# 2º passo: rode de novo com "ligar" para valer para todos os clientes:  bash set-mercadopago-chave-publica.sh ligar
set -euo pipefail
cd "$(dirname "$0")"
bash ensure-env.sh
if [ "${1:-}" = "ligar" ]; then
  grep -q '^MP_PUBLIC_KEY=APP_USR-' .env || { echo "Primeiro guarde a Public Key (rode sem o 'ligar')."; exit 1; }
  sed -i '/^MP_INAPP=/d' .env; echo "MP_INAPP=1" >> .env
  docker compose up -d --force-recreate api >/dev/null
  echo "PRONTO: todos os clientes pagam com o cartão dentro do app."; exit 0
fi
if [ "${1:-}" = "desligar" ]; then
  sed -i '/^MP_INAPP=/d' .env; docker compose up -d --force-recreate api >/dev/null
  echo "PRONTO: clientes voltam a pagar na página do Mercado Pago."; exit 0
fi
read -rp "Cole a Public Key de PRODUÇÃO do Mercado Pago (começa com APP_USR-) e aperte Enter: " PK
PK="$(printf '%s' "$PK" | sed 's/\x1b\[20[01]~//g' | tr -cd 'A-Za-z0-9_-')"
[[ "$PK" == APP_USR-* ]] || { echo "Isso não parece a Public Key de produção (começa com APP_USR-). Nada foi alterado."; exit 1; }
sed -i '/^MP_PUBLIC_KEY=/d' .env
echo "MP_PUBLIC_KEY=$PK" >> .env
docker compose up -d --force-recreate api >/dev/null
echo "PRONTO: chave guardada. Por enquanto só você (admin) vê o pagamento dentro do app."
