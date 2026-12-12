"""Processo das tarefas de fundo (automações, campanhas, lembretes, cobranças...).

Roda separado da API: no servidor é o serviço "worker" do docker compose, com a mesma imagem.
A API sobe com AUTOMATIONS_OFF=1 e só atende as telas, então um ciclo pesado aqui não deixa ninguém esperando.
"""
import asyncio, logging, os
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')


async def main():
    import main as app_main  # registra tudo o que a API registra (rotas não sobem: só os módulos)
    import automations
    log = logging.getLogger('worker')
    log.info('worker das tarefas de fundo pronto')
    await automations.loop()


if __name__ == '__main__':
    asyncio.run(main())
