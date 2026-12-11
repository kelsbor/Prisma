import argparse
import asyncio
import json
import os
import sys
import uuid

from comum import telemetria

ap = argparse.ArgumentParser(prog="python -m orquestrador",
                             description="Prisma · Orquestrador (LangGraph): um ponto de entrada para todos os agentes")
sub = ap.add_subparsers(dest="comando")
sv = sub.add_parser("servidor", help="servidor MCP (stdio; com --http, serviço local)")
sv.add_argument("--http", action="store_true")
sv.add_argument("--port", type=int, default=8008)
p = sub.add_parser("perguntar", help="uma pergunta só")
p.add_argument("pergunta")
p.add_argument("--json", action="store_true", help="mostra rota, destinos e status dos agentes")
sub.add_parser("chat", help="conversa no terminal, com histórico (ENTER vazio para sair)")
av = sub.add_parser("avaliar", help="mede o roteamento (escopo e agentes) com os casos de teste; usa o Gemini")
av.add_argument("--json", action="store_true")
av.add_argument("--saida", help="grava o resultado em JSON limpo neste arquivo (sem ruído de log)")
av.add_argument("--pausa", type=float, default=4.0,
                help="segundos de espera entre um caso e outro, para não estourar o limite por minuto do Gemini "
                     "(padrão 4)")
avp = sub.add_parser("avaliar-ponta-a-ponta", help="avalia respostas do orquestrador usando dados fictícios")
avp.add_argument("--sem-juiz", action="store_true", help="omite o juiz LLM (avaliações ficam mais rápidas e baratas)")
avp.add_argument("--banco-mock", action="store_true",
                 help="adiciona 16 casos com gabaritos calculados no snapshot de agente_sql/prisma.db")
avp.add_argument("--json", action="store_true")
avp.add_argument("--saida", help="grava o resultado em JSON limpo neste arquivo (sem ruído de log)")
cu = sub.add_parser("custos", help="latência, tokens e custo do Gemini registrados pela telemetria")
cu.add_argument("--dias", type=int, help="só os últimos N dias")
cu.add_argument("--json", action="store_true")
args = ap.parse_args()

if args.comando == "avaliar-ponta-a-ponta":
    os.environ["PRISMA_ARIZE_CONTEUDO"] = "1"
else:
    os.environ.pop("PRISMA_ARIZE_CONTEUDO", None)
telemetria.iniciar_arize()


def _gravar_saida(resultado: dict, caminho: str | None) -> None:
    """--saida: JSON limpo num arquivo (o --json no terminal pode misturar logs)."""
    if caminho:
        from pathlib import Path
        Path(caminho).parent.mkdir(parents=True, exist_ok=True)
        Path(caminho).write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")


def mostrar(r: dict, completo: bool) -> None:
    if completo:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return
    print(f"\n{r['resposta']}")
    if r.get("destinos"):
        print(f"\n[{r['rota']}: {', '.join(r['destinos'])}]", file=sys.stderr)
    elif r.get("rota"):
        print(f"\n[{r['rota']}]", file=sys.stderr)


async def chat() -> None:
    from orquestrador.grafo import Orquestrador
    o, conversa = Orquestrador(), uuid.uuid4().hex
    print("Prisma · pergunte sobre as suas finanças (ENTER vazio para sair).")
    while True:
        try:
            pergunta = input("\nVocê: ").strip()
        except EOFError:
            break
        if not pergunta:
            break
        mostrar(await o.perguntar(pergunta, conversa), False)


try:
    if args.comando is None or (args.comando == "servidor" and not args.http):
        from orquestrador.app import mcp
        mcp.run(transport="stdio")
    elif args.comando == "servidor":
        from comum.servidor_http import app_com_token, rodar
        from orquestrador.app import mcp
        rodar(app_com_token(mcp, "agente-orquestrador"), "agente-orquestrador", args.port)
    elif args.comando == "perguntar":
        from orquestrador.grafo import Orquestrador
        mostrar(asyncio.run(Orquestrador().perguntar(args.pergunta)), args.json)
    elif args.comando == "chat":
        asyncio.run(chat())
    elif args.comando == "avaliar":
        import os
        from orquestrador import avaliacao
        if not os.getenv("GOOGLE_API_KEY"):
            raise SystemExit("A avaliação usa o Gemini: coloque a GOOGLE_API_KEY no .env.")
        r = asyncio.run(avaliacao.avaliar(pausa=args.pausa))
        _gravar_saida(r, args.saida)
        print(json.dumps(r, ensure_ascii=False, indent=2)) if args.json else avaliacao.imprimir(r)
    elif args.comando == "avaliar-ponta-a-ponta":
        import os
        from orquestrador import avaliacao_ponta_a_ponta
        if not os.getenv("GOOGLE_API_KEY"):
            raise SystemExit("A avaliação usa o Gemini: coloque a GOOGLE_API_KEY no .env.")
        r = avaliacao_ponta_a_ponta.avaliar(
            juiz_llm=not args.sem_juiz, banco_mock=args.banco_mock
        )
        _gravar_saida(r, args.saida)
        print(json.dumps(r, ensure_ascii=False, indent=2)) if args.json else avaliacao_ponta_a_ponta.imprimir(r)
        if not r["aceito"]:
            raise SystemExit(1)
    elif args.comando == "custos":
        from comum import telemetria
        r = telemetria.resumo(args.dias)
        print(json.dumps(r, ensure_ascii=False, indent=2)) if args.json else telemetria.imprimir(r)
except KeyboardInterrupt:
    pass
except Exception as e:
    raise SystemExit(f"Erro: {e}")
