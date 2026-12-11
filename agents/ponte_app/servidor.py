"""Ponte HTTP entre o chat do PrismaAPP e o orquestrador (sem mudar o orquestrador).

O app manda a mensagem e um id de conversa; a ponte chama Orquestrador.perguntar e devolve a resposta.
O histórico fica no orquestrador (memória do processo, por conversa_id), igual ao chat do terminal.

Dados: depois de sincronizar, o app manda o banco dele (POST /v1/dados). A ponte converte para o formato do
agente-sql (banco_do_app.py) e passa a apontar o PRISMA_APP_DB para ele: os agentes respondem com os mesmos
dados do aplicativo. Enquanto o app não mandar nada, vale o banco do PC (o do `prisma.ps1 pluggy`).

Segurança: só escuta em 127.0.0.1 (o celular chega por `adb reverse` ou `tailscale serve`), exige
o token do APP_TOKENS (o mesmo do assistant.token no local.properties) e limita o tamanho da mensagem.
"""

import asyncio
import hmac
import os
import re
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from comum.config import BANCO_APP, DATA_DIR, log
from ponte_app import banco_do_app as banco_do_app_mod

NOME = "ponte-app"
PORTA_PADRAO = 8012
MAX_CARACTERES = 500
MAX_CORPO_BYTES = 8_000
TEMPO_MAXIMO_S = 170          # o app desiste em 180 s
CONVERSA_VALIDA = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_BANCO_BYTES = 200 * 1024 * 1024
PASTA_DO_APP = DATA_DIR / "app"
BANCO_RECEBIDO = PASTA_DO_APP / "recebido_do_app.db"
BANCO_DO_APP = PASTA_DO_APP / "prisma_do_app.db"      # o banco que os agentes leem depois do envio
MSG_INDISPONIVEL = "Não consegui responder agora. Tente de novo em instantes."


def tokens_do_ambiente() -> list[str]:
    return [t.strip() for t in os.getenv("APP_TOKENS", "").split(",") if len(t.strip()) >= 24]


def usar_banco(caminho: Path) -> None:
    """Os agentes (o agente-sql roda como subprocesso a cada pergunta) leem o banco do PRISMA_APP_DB."""
    os.environ["PRISMA_APP_DB"] = str(caminho)


def criar_app(perguntar=None, tokens: list[str] | None = None, banco_do_app: Path = BANCO_DO_APP,
              banco_pc: Path = BANCO_APP) -> Starlette:
    """`perguntar(mensagem, conversa_id) -> dict` é o Orquestrador().perguntar; os testes passam um falso."""
    tokens = tokens if tokens is not None else tokens_do_ambiente()
    banco_do_app, banco_pc = Path(banco_do_app), Path(banco_pc)
    if banco_do_app.exists():           # a ponte reiniciou: continua com os dados que o app mandou da última vez
        usar_banco(banco_do_app)
    if not tokens:
        raise RuntimeError("Defina APP_TOKENS no .env (24+ caracteres): o mesmo valor vai no assistant.token do app.")
    esperados = [f"Bearer {t}".encode() for t in tokens]
    fila = asyncio.Lock()          # uma pergunta por vez: é um app de uma pessoa só e o Gemini tem limite por minuto
    estado = {"perguntar": perguntar}

    def _perguntar():
        if estado["perguntar"] is None:
            from orquestrador.grafo import Orquestrador
            estado["perguntar"] = Orquestrador().perguntar
        return estado["perguntar"]

    def autorizado(request: Request) -> bool:
        recebido = request.headers.get("authorization", "").encode()
        return any(hmac.compare_digest(recebido, e) for e in esperados)

    async def health(_: Request):
        return JSONResponse({"status": "ok", "servico": NOME})

    async def conversar(request: Request):
        if not autorizado(request):
            return JSONResponse({"detail": "não autorizado"}, status_code=401)
        corpo = await request.body()
        if len(corpo) > MAX_CORPO_BYTES:
            return JSONResponse({"detail": "mensagem grande demais"}, status_code=413)
        try:
            dados = await request.json()
        except ValueError:
            return JSONResponse({"detail": "JSON inválido"}, status_code=400)
        if not isinstance(dados, dict):
            return JSONResponse({"detail": "JSON inválido"}, status_code=400)
        mensagem = str(dados.get("mensagem") or "").strip()
        conversa = str(dados.get("conversa_id") or "")
        if not mensagem or len(mensagem) > MAX_CARACTERES:
            return JSONResponse({"detail": f"a mensagem deve ter de 1 a {MAX_CARACTERES} caracteres"}, status_code=422)
        if not CONVERSA_VALIDA.match(conversa):
            return JSONResponse({"detail": "conversa_id inválido"}, status_code=422)

        async with fila:
            try:
                r = await asyncio.wait_for(_perguntar()(mensagem, f"app-{conversa}"), TEMPO_MAXIMO_S)
            except asyncio.TimeoutError:
                log(NOME, "o orquestrador demorou demais")
                return JSONResponse({"rota": "indisponivel", "resposta": MSG_INDISPONIVEL, "destinos": []})
            except Exception as e:   # o app só vê uma mensagem genérica; o detalhe fica no log do PC
                log(NOME, f"falha: {type(e).__name__}: {e}")
                return JSONResponse({"rota": "indisponivel", "resposta": MSG_INDISPONIVEL, "destinos": []})
        return JSONResponse({
            "resposta": r.get("resposta") or MSG_INDISPONIVEL,
            "rota": r.get("rota") or "",
            "destinos": r.get("destinos") or [],
        })

    async def dados(request: Request):
        if not autorizado(request):
            return JSONResponse({"detail": "não autorizado"}, status_code=401)
        tamanho = int(request.headers.get("content-length") or 0)
        if tamanho > MAX_BANCO_BYTES:
            return JSONResponse({"detail": "banco grande demais"}, status_code=413)
        recebido = banco_do_app.with_name("recebido_do_app.db")
        recebido.parent.mkdir(parents=True, exist_ok=True)
        total = 0
        with open(recebido, "wb") as f:
            async for pedaco in request.stream():
                total += len(pedaco)
                if total > MAX_BANCO_BYTES:
                    break
                f.write(pedaco)
        if total > MAX_BANCO_BYTES:
            recebido.unlink(missing_ok=True)
            return JSONResponse({"detail": "banco grande demais"}, status_code=413)
        async with fila:                # não troca o banco no meio de uma pergunta
            try:
                resumo = await asyncio.to_thread(banco_do_app_mod.converter, recebido, banco_do_app, banco_pc)
            except banco_do_app_mod.BancoInvalido as e:
                return JSONResponse({"detail": str(e)}, status_code=422)
            except Exception as e:
                log(NOME, f"falha ao converter o banco do app: {type(e).__name__}: {e}")
                return JSONResponse({"detail": "não consegui ler o banco do app"}, status_code=500)
            finally:
                recebido.unlink(missing_ok=True)   # o original do celular não fica guardado
            usar_banco(banco_do_app)
        log(NOME, f"dados do app recebidos: {resumo}")
        return JSONResponse({"ok": True, **resumo})

    return Starlette(routes=[
        Route("/health", health, methods=["GET"]),
        Route("/v1/conversar", conversar, methods=["POST"]),
        Route("/v1/dados", dados, methods=["POST"]),
    ])


def rodar(porta: int = PORTA_PADRAO) -> None:
    import uvicorn

    app = criar_app()
    log(NOME, f"Chat do app -> orquestrador em http://127.0.0.1:{porta}/v1/conversar (só nesta máquina, com token)")
    uvicorn.run(app, host="127.0.0.1", port=porta, access_log=False, log_level="warning")
