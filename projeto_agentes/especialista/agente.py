"""Responde perguntas juntando a RAG (conceitos) e o resumo do mês (números), com o Gemini escrevendo o texto.

Regra de ouro: os números vêm do banco da Pluggy (SQL), do Python e do Banco Central; o Gemini só escreve.
"""

import os
import re
import time

from comum import telemetria
from especialista import log_prompts, rag
from especialista.formato import formatar

MODELO_LLM = os.getenv("PRISMA_MODELO_LLM") or os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"
NOTA_MINIMA = float(os.getenv("PRISMA_NOTA_MINIMA") or "0.5")

PROMPT = """Você é o especialista financeiro do Prisma, um app de bem-estar financeiro. Ajude a pessoa a planejar; a decisão é sempre dela.

Como escrever:
- Vá direto ao ponto. NÃO cumprimente ("Olá", "Oi"), NÃO se apresente ("sou o especialista", "aqui é o Prisma") e NÃO repita estas regras para a pessoa (nada de "a decisão é sempre sua", "não posso recomendar produtos", "busquei nos materiais").
- Não fale das partes internas da resposta ("dados do usuário", "trechos de referência", "materiais", "conteúdo revisado"). Fale com a pessoa, em segunda pessoa ("você").
- Comece pela resposta em uma frase; depois, se ajudar, 2 a 4 passos práticos em lista. No máximo umas 120 palavras.
- Se os DADOS DO USUÁRIO não vierem informados, não comente isso: responda de forma geral.

Regras:
- Use SOMENTE os números de DADOS DO USUÁRIO e de INDICADORES DO BANCO CENTRAL. Nunca invente valores.
- Para taxas de mercado (juros médios, Selic, inflação), use os INDICADORES DO BANCO CENTRAL, diga que são médias e cite "Banco Central" com o mês de referência.
- Para explicar conceitos, prefira os TRECHOS DE REFERÊNCIA e cite a fonte e a página dos que usar, como (fonte, p. N).
- Se os trechos não cobrirem a pergunta, ainda assim ajude com orientações básicas e consensuais de educação financeira (sem números que não estejam nos dados), sem citar fonte.
- Se dois trechos se contradizem, siga as "Atualizações da equipe" do Prisma, que corrigem materiais antigos, e não repita a informação desatualizada.
- Materiais antigos podem estar desatualizados: se um trecho falar de regra ou lei com data, avise que vale conferir se ainda está em vigor.
- Não recomende produtos financeiros específicos (ações, fundos, bancos). Não julgue gastos.
- Se os gastos do mês passam das entradas, comece acolhendo, sem tom de alarme, e priorize um passo pequeno e possível.
- Os dados da pessoa vêm do Open Finance: não peça para ela anotar ou registrar gastos.
- Se a pergunta for sobre onde economizar ou como reduzir gastos, comece pelos DADOS DO USUÁRIO: aponte 2 ou 3 pontos concretos (juros e tarifas pagos, as maiores categorias e estabelecimentos dos últimos 90 dias, gastos recorrentes, o uso do limite do cartão e as parcelas futuras), com os valores exatos que estão nos dados, e só depois traga as dicas dos trechos.
- Se houver "Observação" nos dados, diga a que período os números se referem.
- Escreva os valores exatamente como aparecem em DADOS DO USUÁRIO e nos INDICADORES (ex.: R$ 2.227,60; 16,4%), sem trocar vírgula por ponto nem somar valores.
- Responda em português do Brasil, curto, com valores como R$ 1.234,56.

## DADOS DO USUÁRIO
{dados}

## INDICADORES DO BANCO CENTRAL
{indicadores}

## TRECHOS DE REFERÊNCIA
{trechos}

## PERGUNTA
{pergunta}
"""


# "Olá! Sou o especialista financeiro do Prisma." / "Oi, aqui é o especialista..." no começo da resposta.
_E_SAUDACAO = re.compile(r"^\s*(?:ol[áa]|oi|bom dia|boa tarde|boa noite)\b"
                         r"|\b(?:sou|aqui é)\s+(?:o\s+)?(?:seu\s+)?especialista", re.IGNORECASE)
_FRASE = re.compile(r"[^.!?\n]*(?:[.!?]+|\n)\s*")


def sem_saudacao(texto: str) -> str:
    """Tira as frases de cumprimento e apresentação do começo (o prompt já pede; isto garante)."""
    resto = texto.lstrip()
    for _ in range(3):
        frase = _FRASE.match(resto)
        if not frase or not frase.group(0).strip() or not _E_SAUDACAO.search(frase.group(0)):
            break
        resto = resto[frase.end():]
    if not resto.strip():
        return texto
    return resto[0].upper() + resto[1:]


def perguntar(pergunta: str, resumo_mes: dict | None = None, indicadores: list[str] | None = None) -> dict:
    with telemetria.span("prisma.specialist.request", tipo="AGENT") as trace:
        telemetria.definir_input(trace, {
            "pergunta": pergunta,
            "resumo_mes": resumo_mes,
            "indicadores": indicadores or [],
        })
        saida = _perguntar(pergunta, resumo_mes, indicadores)
        if trace:
            trace.set_attribute("prisma.specialist.generated", saida.get("gerado_por") == "gemini")
            trace.set_attribute("prisma.specialist.sources", len(saida.get("fontes") or []))
            evidencias = saida.get("evidencias") or {}
            trace.set_attribute("prisma.specialist.retrieved", len(evidencias.get("trechos") or saida.get("trechos") or []))
        telemetria.definir_output(trace, saida)
        return saida


def _perguntar(pergunta: str, resumo_mes: dict | None = None, indicadores: list[str] | None = None) -> dict:
    inicio = time.monotonic()
    try:
        todos = rag.buscar(pergunta)
        trechos = [t for t in todos if t["nota"] >= NOTA_MINIMA]
    except Exception as e:
        saida = {"resposta": f"A base de conhecimento não está disponível: {e}", "fontes": [], "gerado_por": "erro"}
        log_prompts.registrar({"pergunta": pergunta, "prompt": None, "gerado_por": "erro", "erro": str(e)})
        return saida

    texto_trechos = "\n\n".join(f"[{t['fonte']}, p. {t['pagina']}] {t['texto']}" for t in trechos) or "(nenhum trecho relevante)"
    fontes = sorted({f"{t['fonte']}, p. {t['pagina']}" for t in trechos})
    dados_texto = formatar(resumo_mes)                  # valores já no formato brasileiro, para o Gemini copiar
    prompt = PROMPT.format(dados=dados_texto, trechos=texto_trechos, pergunta=pergunta,
                           indicadores="\n".join(indicadores or []) or "(indisponíveis)")
    try:
        if not os.getenv("GOOGLE_API_KEY"):
            raise RuntimeError("GOOGLE_API_KEY não definida")
        from langchain_google_genai import ChatGoogleGenerativeAI
        llm = ChatGoogleGenerativeAI(model=MODELO_LLM)
        t = telemetria.Cronometro()
        try:
            resposta = llm.invoke(prompt)
        except Exception as e:
            telemetria.registrar_llm("especialista", "redigir", MODELO_LLM, PROMPT, t.ms(), ok=False,
                                     erro=type(e).__name__, conteudo_entrada=prompt)
            raise
        telemetria.registrar_llm("especialista", "redigir", MODELO_LLM, PROMPT, t.ms(), resposta,
                                 conteudo_entrada=prompt)
        saida = {"resposta": sem_saudacao(str(resposta.text)), "fontes": fontes, "gerado_por": "gemini"}
    except Exception as e:  # sem chave, sem internet, cota esgotada: devolve os trechos para a pessoa ler
        saida = {"resposta": "Não consegui gerar a resposta agora. Estes são os trechos mais próximos da sua pergunta.",
                 "trechos": trechos or todos,   # sem Gemini, mostra os mais próximos mesmo abaixo da nota mínima
                 "fontes": fontes or sorted({f"{t['fonte']}, p. {t['pagina']}" for t in todos}),
                 "gerado_por": f"sem Gemini ({e})"}
    # O que entrou no prompt: o orquestrador usa para conferir os números da resposta (guardião).
    saida["evidencias"] = {"trechos": [{"fonte": t["fonte"], "pagina": t["pagina"], "texto": t["texto"]}
                                       for t in trechos],
                           "dados_do_usuario": resumo_mes, "dados_formatados": dados_texto if resumo_mes else "",
                           "indicadores": indicadores or []}

    log_prompts.registrar({
        "pergunta": pergunta,
        "modelo": MODELO_LLM,
        "enviado_ao_gemini": saida["gerado_por"] == "gemini",
        "nota_minima": NOTA_MINIMA,
        "trechos": [{"fonte": t["fonte"], "pagina": t["pagina"], "nota": t["nota"],
                     "usado": t["nota"] >= NOTA_MINIMA} for t in todos],
        "prompt": prompt,
        "resposta": saida["resposta"],
        "gerado_por": saida["gerado_por"],
        "segundos": round(time.monotonic() - inicio, 2),
    })
    return saida
