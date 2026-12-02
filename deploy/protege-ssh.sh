#!/usr/bin/env bash
# Protege a porta de entrada (SSH) dos robôs que tentam senha o dia inteiro, sem trancar o dono:
# - fail2ban: quem errar a senha 8 vezes em 10 minutos fica bloqueado por 15 minutos (só aquele endereço);
# - aceita mais tentativas simultâneas antes de recusar (é isso que dava "Connection closed").
# A senha continua funcionando. Desligar senha (só chave) é um passo separado, depois de configurar a chave no seu computador.
set -e
if ! command -v fail2ban-client >/dev/null 2>&1; then
  apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq fail2ban >/dev/null
fi
cat > /etc/fail2ban/jail.d/oinanda-ssh.local <<'J'
[sshd]
enabled = true
backend = systemd
maxretry = 8
findtime = 10m
bantime = 15m
J
mkdir -p /etc/ssh/sshd_config.d
cat > /etc/ssh/sshd_config.d/oinanda.conf <<'S'
# robôs abrem muitas conexões e não terminam o login: limita quanto tempo cada uma pode ficar pendurada
LoginGraceTime 30
MaxStartups 30:50:100
MaxAuthTries 4
S
if sshd -t 2>/dev/null; then
  systemctl reload ssh 2>/dev/null || systemctl reload sshd 2>/dev/null || true
else
  rm -f /etc/ssh/sshd_config.d/oinanda.conf; echo "    (ajuste do SSH não aplicado: configuração recusada)"
fi
systemctl enable --now fail2ban >/dev/null 2>&1 || true
systemctl restart fail2ban >/dev/null 2>&1 || true
echo "    SSH protegido: $(fail2ban-client status sshd 2>/dev/null | grep -Eo 'Currently banned:.*' || echo 'fail2ban ativo')"
