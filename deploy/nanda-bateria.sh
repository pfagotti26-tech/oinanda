#!/usr/bin/env bash
# Bateria de conversas para testar a Nanda com a IA de verdade.
# Roda isolada: banco de mentira, empresas de exemplo, nada vai para o WhatsApp e nada toca nos dados dos clientes.
# Custo: algumas centavos de dólar por conversa (60 conversas + correção ≈ US$ 1 a 3).
# Uso: bash nanda-bateria.sh            (todos os ramos)
#      bash nanda-bateria.sh clinica    (só um ramo: clinica, salao, loja, imobiliaria)
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p bateria
echo "Preparando (1 a 2 minutos na primeira vez)..."
docker build -q --target test -t oinanda-test -f api.Dockerfile .. >/dev/null
echo "Conversando com a Nanda..."
docker run --rm --env-file .env -e MONGO_URL=mock -v "$(pwd)/bateria:/out" oinanda-test python -u nanda_bateria.py /out "$@"
F=$(ls -t bateria/*.html | head -1)
echo
echo "Para trazer o relatório para o seu computador, rode no PowerShell (fora do servidor):"
echo "  scp root@78.47.138.72:/opt/oinanda/deploy/$F ."
echo "e mande o arquivo aqui no chat."
