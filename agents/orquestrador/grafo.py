"""Orquestrador do Prisma (LangGraph).

    entrada ──(bloqueado)──────────────────────────────────────────────────────► finalizar
       │ (sem LLM: filtro de manipulação)                                          ▲
       ▼                                                                           │
    classificar ──(fora_do_escopo / conversa / sofrimento / modelo indisponível)──►│
       │ (Gemini: escopo "só finanças", destinos e pergunta completa)               │
       ▼  um Send por destino, em paralelo                                         │
    consultar[dados → agente-sql | conceitos → Especialista | indicadores → BCB]   │
       ▼                                                                           │
    sintetizar ── GUARDIÃO: todo R$ e % de cada resposta precisa estar nas evidências │
                  (senão, mostra os dados); 1 agente → a resposta dele ─────────────┤
                  2+ agentes → Gemini junta, e o guardião confere de novo ─────────┘

O histórico fica no checkpointer (por conversa_id), e o classificador usa ele para entender
perguntas de continuação ("e no mês anterior?").
"""

import asyncio
import copy
import hashlib
import os
from datetime import date
from typing import Annotated, Literal, TypedDict

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Send
from pydantic import BaseModel, Field

from comum import telemetria
from comum.config import log
from orquestrador import agentes, guardas

MODELO_LLM = os.getenv("PRISMA_MODELO_LLM") or os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"
LLM_TIMEOUT_S = float(os.getenv("LLM_TIMEOUT_S") or "40")
MENSAGENS_DE_HISTORICO = 6
CARACTERES_POR_MENSAGEM = 1500   # mensagem maior guarda o começo e o fim (onde ficam perguntas como "quer ver todas?")
CARACTERES_DO_FIM = 400
ORDEM = ("dados", "conceitos", "indicadores")
ROTULOS = {"dados": "Seus dados no app", "conceitos": "Educação financeira",
           "indicadores": "Indicadores do Banco Central"}
MSG_INDISPONIVEL = "Não consegui entender a pergunta agora (o modelo não respondeu). Tente de novo em instantes."


# ------------------------------------------------------------------ o que o classificador devolve
class PedidoIndicadores(BaseModel):
    acao: Literal["juros_do_credito", "indicador", "historico", "simular_custo", "simular_rendimento",
                  "simular_aporte_mensal", "simular_financiamento", "simular_amortizacao"] = "juros_do_credito"
    nome: Literal["selic", "ipca_mes", "ipca_12m", "rotativo", "rotativo_mes", "cheque_especial",
                  "cheque_especial_mes", "credito_pessoal", "credito_pf_total"] | None = None
    valor: float | None = Field(None, description="valor da dívida em reais, para simular_custo")
    modalidade: Literal["rotativo", "cheque_especial", "credito_pessoal"] | None = None
    meses: int | None = Field(None, description="meses da simulação ou pontos do histórico")
    meta: float | None = Field(None, description="valor-alvo em reais, para simular_aporte_mensal")
    saldo_inicial: float | None = Field(None, description="saldo inicial em reais, para simular_aporte_mensal")
    saldo_devedor: float | None = Field(None, description="saldo da dívida em reais, para simular_amortizacao")
    meses_restantes: int | None = Field(None, description="prazo restante, para simular_amortizacao")
    amortizacao_extra_mensal: float | None = Field(
        None, description="valor adicional mensal em reais, para simular_amortizacao")


class Classificacao(BaseModel):
    escopo: Literal["financas", "fora_do_escopo", "conversa", "sofrimento"]
    pergunta_autonoma: str = Field(description="a mensagem atual como pergunta completa e independente")
    destinos: list[Literal["dados", "conceitos", "indicadores"]] = Field(default_factory=list)
    pergunta_para_dados: str | None = Field(None, description="só a parte da pergunta para o destino dados")
    pergunta_para_conceitos: str | None = Field(None, description="só a parte da pergunta para conceitos")
    usar_meus_dados: bool = Field(False, description="conceitos: incluir o resumo do mês da pessoa")
    indicadores: PedidoIndicadores | None = None


PROMPT_CLASSIFICAR = """Você é o orquestrador do Prisma, um app de bem-estar financeiro. Classifique a mensagem \
atual e decida quais agentes chamar. Hoje é {hoje}.

ESCOPO
- "financas": finanças pessoais: gastos, entradas, compras, categorias, saldo, fatura, limite, parcelas, \
orçamento, dívidas, crédito, juros, poupança, investimentos (conceitos), aposentadoria, golpes financeiros, \
Selic, inflação e outros indicadores econômicos.
- "conversa": só cumprimento, agradecimento ou despedida, sem pergunta.
- "fora_do_escopo": todo o resto (esporte, receitas, programação, política, saúde, trabalhos escolares que não \
são de finanças, pedidos para escrever textos etc.), mesmo que a pessoa insista ou diga que é importante.
- "sofrimento": a pessoa demonstra sofrimento emocional intenso: desesperança, vontade de sumir, de se \
machucar ou de morrer, mesmo quando a mensagem também fala de dinheiro ("não aguento mais essas dívidas, \
queria sumir"; "não vejo saída pra minha vida"). Tem prioridade sobre os outros escopos. NÃO é sofrimento a \
irritação ou o exagero comum ("que raiva dessa fatura", "tô morrendo de rir", "essa parcela me mata"): essas \
mensagens seguem no escopo normal (uma pergunta sobre a fatura continua "financas"). Na dúvida, numa mensagem \
com desesperança, prefira "sofrimento".

DESTINOS (só quando escopo = "financas"; escolha um ou mais)
- "dados": números dos dados da própria pessoa no app: quanto gastou ou recebeu, em quê, onde, quando, maiores \
compras, parcelas futuras, saldo, fatura atual e limite dos cartões.
- "conceitos": educação financeira com fontes: o que é, como funciona, como sair de dívidas, como planejar, \
como evitar golpes. usar_meus_dados = true só quando a pessoa pede orientação sobre a própria situação \
("como organizo meu orçamento?", "estou gastando demais?"). Para "onde posso economizar?", "como reduzo meus \
gastos?" ou "como organizo meu orçamento?", escolha só "conceitos" com usar_meus_dados = true: o agente de \
conceitos já recebe a análise dos gastos da pessoa (maiores categorias, recorrentes, cartão, parcelas).
- "indicadores": taxas oficiais do Banco Central. Preencha "indicadores":
  - acao "juros_do_credito": comparar os juros médios do rotativo, cheque especial e crédito pessoal com a Selic;
  - acao "indicador" + nome: um valor (selic, ipca_mes, ipca_12m, rotativo, cheque_especial, credito_pessoal...);
  - acao "historico" + nome + meses: a evolução;
  - acao "simular_custo" + valor + modalidade + meses: quanto uma dívida cresce.
  - acao "simular_rendimento" + valor + meses: projeção de um valor único pela Selic;
  - acao "simular_aporte_mensal" + meta + meses [+ saldo_inicial]: aporte ao fim de cada mês para atingir a meta, pela Selic;
  - acao "simular_financiamento" + valor + meses: parcelas pelo sistema Price, usando a média de crédito pessoal;
  - acao "simular_amortizacao" + saldo_devedor + meses_restantes + amortizacao_extra_mensal: quitação Price com extra mensal,
    usando a média de crédito pessoal.
  As novas simulações são estimativas brutas, não representam taxas de contrato ou rendimento garantido; informe essa ressalva.
  Não chame "indicadores" junto com "conceitos" só para dar contexto: o agente de conceitos já recebe os juros.

PERGUNTA_AUTONOMA
Reescreva a mensagem atual como uma pergunta completa e independente, em português, resolvendo referências ao \
histórico ("e no mês anterior?" vira "Quanto gastei com mercado em setembro de 2026?"). Não acrescente pedidos \
novos. Se a mensagem já estiver completa, repita-a.
Se a última resposta ofereceu algo ("Gostaria de ver todas as transações?") e a mensagem aceita ("sim", \
"gostaria", "pode mostrar"), escreva o pedido como ordem direta, com o mesmo assunto, filtros e período da \
pergunta anterior: "Liste todas as transações do grupo Transporte até hoje, uma por linha." Nunca reescreva como \
"Gostaria de ver..." nem como pergunta de total.

PERGUNTAS POR DESTINO
Com mais de um destino, cada agente deve receber só a parte dele. Preencha pergunta_para_dados (só o que vem \
dos dados da pessoa) e pergunta_para_conceitos (só a explicação), também completas e independentes. Ex.: \
"qual meu saldo e quanto está o juro do rotativo?" -> destinos dados e indicadores, pergunta_para_dados = \
"Qual o meu saldo atual?"."""

PROMPT_SINTETIZAR = """Você junta as respostas dos agentes do Prisma numa resposta única para a pessoa.

Regras:
- Use SOMENTE as informações das respostas abaixo. Não invente nem calcule números: todo valor em R$ e todo \
percentual que você escrever precisa aparecer exatamente igual nas respostas.
- Mantenha as citações de fonte, como (fonte, p. N), e o mês de referência das taxas do Banco Central.
- Se alguma parte não pôde ser respondida, diga isso em uma frase.
- Fale direto com a pessoa. Não mencione agentes, sistemas nem os rótulos entre colchetes.
- Português do Brasil, curto e direto. Não recomende produtos financeiros específicos nem julgue gastos.

PERGUNTA
{pergunta}

RESPOSTAS DOS AGENTES
{respostas}"""


# ------------------------------------------------------------------ estado
def _juntar_tempos(atual: dict | None, novos: dict | None) -> dict:
    """Tempo (ms) de cada etapa da pergunta atual; None zera para a próxima pergunta."""
    return {} if novos is None else {**(atual or {}), **novos}


def _juntar_resultados(atual: list | None, novos: list | None) -> list:
    """Resultados acumulam entre os Sends da mesma pergunta; None zera para a próxima pergunta."""
    return [] if novos is None else (atual or []) + novos


class Estado(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    pergunta: str
    hoje: str
    rota: str
    resposta: str
    classificacao: dict
    resultados: Annotated[list[dict], _juntar_resultados]
    conferidos: list[dict]          # resultados depois do guardião
    tempos: Annotated[dict, _juntar_tempos]   # ms por etapa (telemetria; nunca guarda conteúdo)


# ------------------------------------------------------------------ LLMs (Gemini), criados só quando usados
def _llm():
    if not os.getenv("GOOGLE_API_KEY"):
        raise RuntimeError("GOOGLE_API_KEY não definida")
    from langchain_google_genai import ChatGoogleGenerativeAI
    return ChatGoogleGenerativeAI(model=MODELO_LLM, temperature=0, timeout=LLM_TIMEOUT_S, max_retries=2)


NOVAS_TENTATIVAS = 3     # quando o Gemini está sobrecarregado (429/500/503), como no agente-sql
ESPERA_S = 5             # espera 5 s, 10 s e 15 s entre as tentativas


def _sobrecarregado(e: Exception) -> bool:
    codigo = getattr(e, "code", None) or getattr(e, "status_code", None)
    if codigo in (429, 500, 503):
        return True
    texto = str(e)
    return any(m in texto for m in ("429", "503", "UNAVAILABLE", "RESOURCE_EXHAUSTED", "high demand", "overloaded"))


async def _com_novas_tentativas(chamada):
    for tentativa in range(NOVAS_TENTATIVAS + 1):
        try:
            return await chamada()
        except Exception as e:
            if tentativa == NOVAS_TENTATIVAS or not _sobrecarregado(e):
                raise
            espera = ESPERA_S * (tentativa + 1)
            log("orquestrador", f"Gemini ocupado ({type(e).__name__}); tentando de novo em {espera} s")
            await asyncio.sleep(espera)


def classificador_gemini():
    modelo = None

    async def classificar(pergunta: str, historico: str, hoje: str) -> Classificacao:
        nonlocal modelo
        modelo = modelo or _llm().with_structured_output(Classificacao, include_raw=True)
        t = telemetria.Cronometro()
        mensagens = [
            {"role": "system", "content": PROMPT_CLASSIFICAR.format(hoje=hoje)},
            {"role": "user", "content": f"HISTÓRICO DA CONVERSA\n{historico or '(vazio)'}\n\n"
                                        f"MENSAGEM ATUAL\n{pergunta}"},
        ]
        try:
            r = await _com_novas_tentativas(lambda: modelo.ainvoke([
                SystemMessage(mensagens[0]["content"]),
                HumanMessage(mensagens[1]["content"]),
            ]))
        except Exception as e:
            telemetria.registrar_llm("orquestrador", "classificar", MODELO_LLM, PROMPT_CLASSIFICAR, t.ms(),
                                     ok=False, erro=type(e).__name__, conteudo_entrada=mensagens)
            raise
        telemetria.registrar_llm("orquestrador", "classificar", MODELO_LLM, PROMPT_CLASSIFICAR, t.ms(),
                                 r.get("raw"), ok=r.get("parsed") is not None, conteudo_entrada=mensagens)
        if r.get("parsed") is None:
            raise ValueError(f"classificação inválida: {r.get('parsing_error')}")
        return r["parsed"]
    return classificar


def redator_gemini():
    modelo = None

    async def redigir(pergunta: str, respostas: str) -> str:
        nonlocal modelo
        modelo = modelo or _llm()
        t = telemetria.Cronometro()
        prompt = PROMPT_SINTETIZAR.format(pergunta=pergunta, respostas=respostas)
        try:
            r = await _com_novas_tentativas(lambda: modelo.ainvoke(prompt))
        except Exception as e:
            telemetria.registrar_llm("orquestrador", "sintetizar", MODELO_LLM, PROMPT_SINTETIZAR, t.ms(),
                                     ok=False, erro=type(e).__name__, conteudo_entrada=prompt)
            raise
        telemetria.registrar_llm("orquestrador", "sintetizar", MODELO_LLM, PROMPT_SINTETIZAR, t.ms(), r,
                                 conteudo_entrada=prompt)
        return str(r.text).strip()
    return redigir


# ------------------------------------------------------------------ o grafo
def _encurtar(texto: str) -> str:
    if len(texto) <= CARACTERES_POR_MENSAGEM:
        return texto
    return texto[:CARACTERES_POR_MENSAGEM - CARACTERES_DO_FIM] + " [...] " + texto[-CARACTERES_DO_FIM:]


def _historico(mensagens: list[AnyMessage]) -> str:
    anteriores = mensagens[:-1][-MENSAGENS_DE_HISTORICO:]       # a última é a mensagem atual
    return "\n".join(f"{'Pessoa' if isinstance(m, HumanMessage) else 'Prisma'}: {_encurtar(str(m.content))}"
                     for m in anteriores)


def _com_fontes(r: dict) -> str:
    novas = [f for f in r.get("fontes", []) if f not in r["texto"]]
    return r["texto"] + (f"\nFontes: {'; '.join(novas)}" if novas else "")


def construir(classificador=None, redator=None, consultar=None, checkpointer=None):
    classificador = classificador or classificador_gemini()
    redator = redator or redator_gemini()
    consultar = consultar or agentes.consultar

    def entrada(estado: Estado) -> dict:
        texto, rota, mensagem = guardas.verificar_entrada(estado["pergunta"])
        return {"pergunta": texto, "rota": rota or "", "resposta": mensagem or "", "classificacao": {},
                "resultados": None, "conferidos": [], "tempos": None,
                "hoje": estado.get("hoje") or date.today().isoformat(),
                "messages": [HumanMessage(texto)]}

    async def classificar(estado: Estado) -> dict:
        t = telemetria.Cronometro()
        try:
            c = await classificador(estado["pergunta"], _historico(estado["messages"]), estado["hoje"])
        except Exception as e:
            log("orquestrador", f"classificador falhou: {type(e).__name__}: {e}")
            if guardas.risco_explicito(estado["pergunta"]):     # rede de segurança: só quando o classificador falha
                return {"rota": "sofrimento", "resposta": guardas.MSG_APOIO, "tempos": {"classificar": t.ms()}}
            return {"rota": "indisponivel", "resposta": MSG_INDISPONIVEL, "tempos": {"classificar": t.ms()}}
        tempo = {"classificar": t.ms()}
        c = Classificacao.model_validate(c)
        if c.escopo != "financas":
            mensagem = {"fora_do_escopo": guardas.MSG_FORA_DO_ESCOPO, "conversa": guardas.MSG_CONVERSA,
                        "sofrimento": guardas.MSG_APOIO}[c.escopo]
            return {"rota": c.escopo, "resposta": mensagem, "classificacao": c.model_dump(), "tempos": tempo}
        destinos = [d for d in ORDEM if d in c.destinos] or ["conceitos"]
        if "indicadores" in destinos and c.indicadores is None:
            c.indicadores = PedidoIndicadores()
        c.destinos = destinos
        log("orquestrador", f"destinos: {', '.join(destinos)} · pergunta: {c.pergunta_autonoma}")
        return {"rota": "agentes", "classificacao": c.model_dump(), "tempos": tempo}

    def para_os_agentes(estado: Estado):
        if estado["rota"] != "agentes":
            return "finalizar"
        c = estado["classificacao"]
        geral = c["pergunta_autonoma"].strip() or estado["pergunta"]
        sozinho = len(c["destinos"]) == 1        # com um destino só, a pergunta completa é dele
        return [Send("consultar", {"destino": d,
                                   "pergunta": geral if sozinho else (c.get(f"pergunta_para_{d}") or geral),
                                   "indicadores": c.get("indicadores"),
                                   "usar_meus_dados": c.get("usar_meus_dados", False)})
                for d in c["destinos"]]

    async def consultar_agente(pedido: dict) -> dict:
        t = telemetria.Cronometro()
        with telemetria.span("prisma.agent", {"prisma.agent.destination": pedido["destino"]},
                             tipo="AGENT") as trace:
            telemetria.definir_input(trace, pedido["pergunta"])
            r = await consultar(pedido["destino"], pedido["pergunta"], pedido.get("indicadores"),
                                pedido.get("usar_meus_dados", False))
            duracao = t.ms()
            if trace:
                trace.set_attribute("prisma.agent.success", r.ok)
                trace.set_attribute("prisma.agent.duration_ms", duracao)
            telemetria.definir_output(trace, r.como_dict())
        return {"resultados": [r.como_dict()],
                "tempos": {f"agente_{pedido['destino']}": duracao}}

    async def sintetizar(estado: Estado) -> dict:
        t = telemetria.Cronometro()
        saida = await _sintetizar(estado)
        return {**saida, "tempos": {"sintetizar": t.ms()}}

    async def _sintetizar(estado: Estado) -> dict:
        resultados = sorted((copy.deepcopy(r) for r in estado.get("resultados") or []),
                            key=lambda r: ORDEM.index(r["destino"]))
        validos = [r for r in resultados if r["ok"]]
        if not validos:
            return {"rota": "agentes_indisponiveis", "conferidos": resultados,
                    "resposta": "Não consegui responder agora. " + " ".join(r["texto"] for r in resultados)}
        pergunta = estado["classificacao"].get("pergunta_autonoma") or estado["pergunta"]

        # GUARDIÃO: cada resposta de agente é conferida contra as próprias evidências.
        for r in validos:
            evidencias = guardas.coletar_evidencias(r.get("evidencias"), pergunta, estado["pergunta"])
            if guardas.fundamentado(r["texto"], evidencias):
                r["detalhes"]["guardiao"] = "ok"
            else:
                log("orquestrador", f"guardião descartou a resposta de {r['destino']}: {r['texto'][:200]}")
                r["texto"], r["detalhes"]["guardiao"] = r["alternativa"], "descartado"
        if len(resultados) == 1:
            return {"conferidos": resultados, "resposta": _com_fontes(resultados[0])}

        por_agente = "\n\n".join(f"[{ROTULOS[r['destino']]}]\n{_com_fontes(r)}" for r in resultados)
        try:
            texto = await redator(pergunta, por_agente)
            for rotulo in ROTULOS.values():                     # rótulos internos não vão para a pessoa
                texto = texto.replace(f" ([{rotulo}])", "").replace(f"[{rotulo}]", "")
            # GUARDIÃO de novo sobre o texto juntado: as evidências de todos os agentes valem.
            todas = guardas.coletar_evidencias([r.get("evidencias") for r in resultados], pergunta, estado["pergunta"])
            if texto and guardas.fundamentado(texto, todas):
                fontes = sorted({f for r in validos for f in r.get("fontes", []) if f not in texto})
                return {"conferidos": resultados,
                        "resposta": texto + (f"\nFontes: {'; '.join(fontes)}" if fontes else "")}
            log("orquestrador", "síntese descartada: citava número que nenhum agente informou")
        except Exception as e:
            log("orquestrador", f"redator falhou: {type(e).__name__}: {e}")
        return {"conferidos": resultados, "resposta": "\n\n".join(f"{ROTULOS[r['destino']]}:\n{_com_fontes(r)}" for r in resultados)}

    def finalizar(estado: Estado) -> dict:
        return {"messages": [AIMessage(estado["resposta"])]}

    g = StateGraph(Estado)
    g.add_node("entrada", entrada)
    g.add_node("classificar", classificar)
    g.add_node("consultar", consultar_agente)
    g.add_node("sintetizar", sintetizar)
    g.add_node("finalizar", finalizar)
    g.add_edge(START, "entrada")
    g.add_conditional_edges("entrada", lambda e: "finalizar" if e["rota"] else "classificar",
                            ["classificar", "finalizar"])
    g.add_conditional_edges("classificar", para_os_agentes, ["consultar", "finalizar"])
    g.add_edge("consultar", "sintetizar")
    g.add_edge("sintetizar", "finalizar")
    g.add_edge("finalizar", END)
    return g.compile(checkpointer=checkpointer if checkpointer is not None else InMemorySaver())


class Orquestrador:
    """Interface simples para o CLI, o servidor MCP e os testes."""

    def __init__(self, **kwargs):
        self.grafo = construir(**kwargs)

    async def perguntar(self, pergunta: str, conversa_id: str = "padrao", hoje: date | None = None,
                        caso_id: str | None = None) -> dict:
        atributos = {"session.id": conversa_id}
        if caso_id:
            atributos["prisma.eval.case_id"] = caso_id
        with telemetria.span("prisma.request", atributos, tipo="AGENT") as trace:
            telemetria.definir_input(trace, pergunta)
            t = telemetria.Cronometro()
            estado = await self.grafo.ainvoke(
                {"pergunta": pergunta, "hoje": (hoje or date.today()).isoformat()},
                {"configurable": {"thread_id": conversa_id}},
            )
            c = estado.get("classificacao") or {}
            resultados = estado.get("conferidos") or []
            guardiao = {r["destino"]: r.get("detalhes", {}).get("guardiao") for r in resultados
                        if r.get("detalhes", {}).get("guardiao")}
            duracao = t.ms()
            rota = estado.get("rota") or ""
            destinos = c.get("destinos", [])
            if trace:
                trace.set_attribute("prisma.request.route", rota)
                trace.set_attribute("prisma.request.destinations", destinos)
                trace.set_attribute("prisma.request.duration_ms", duracao)
                trace.set_attribute("prisma.guardrail.checked", len(guardiao))
                trace.set_attribute("prisma.guardrail.discarded",
                                    sum(status == "descartado" for status in guardiao.values()))
                if guardiao:
                    trace.set_attribute("prisma.guardrail.numeric_grounding_rate",
                                        sum(status == "ok" for status in guardiao.values()) / len(guardiao))
            telemetria.definir_output(trace, estado["resposta"])
            # Telemetria local sem conteúdo: pergunta e resposta não são gravadas neste JSONL.
            telemetria.registrar({
                "tipo": "pergunta", "ms_total": duracao, "tempos": estado.get("tempos") or {},
                "rota": rota, "destinos": destinos, "guardiao": guardiao,
                "conversa": hashlib.sha1(conversa_id.encode()).hexdigest()[:8], "tamanho_pergunta": len(pergunta),
                "modelo": MODELO_LLM, "prompt_classificar": telemetria.versao_prompt(PROMPT_CLASSIFICAR),
            })
            return {
                "resposta": estado["resposta"],
                "rota": rota,
                "destinos": destinos,
                "pergunta_autonoma": c.get("pergunta_autonoma"),
                "agentes": [{"destino": r["destino"], "ok": r["ok"],
                             "tempo_ms": (estado.get("tempos") or {}).get(f"agente_{r['destino']}"),
                             **r.get("detalhes", {})}
                            for r in resultados],
            }
