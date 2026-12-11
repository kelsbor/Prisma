"""Barreiras do orquestrador.

1. Entrada (sem LLM): normaliza a pergunta e bloqueia tentativas óbvias de manipulação.
2. Escopo (com LLM, no grafo): só finanças. O que não for finanças é bloqueado com uma mensagem fixa
   informando que o Prisma não responde a esse assunto. Quando o classificador vê sofrimento emocional
   intenso (escopo "sofrimento"), a resposta é MSG_APOIO, fixa, com o CVV e o SAMU. Se o classificador
   falhar, uma lista curta de expressões explícitas (risco_explicito) ainda leva à MSG_APOIO.
3. Saída (o guardião, único para todos os agentes): todo valor em R$ e todo percentual de cada resposta
   precisa estar nas evidências (linhas do SQL, dados do Banco Central, trechos da base, resumo do mês)
   ou na pergunta. Senão, o texto é descartado e a pessoa recebe os dados.
"""

import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal

MAX_PERGUNTA = 500

MSG_BLOQUEADO = ("Não posso atender esse pedido. Posso ajudar com os seus gastos e entradas, saldo e cartões, "
                 "conceitos de educação financeira e indicadores como Selic, inflação e juros.")
MSG_LONGA = f"A mensagem é longa demais (máximo de {MAX_PERGUNTA} caracteres). Tente resumir a pergunta."
MSG_FORA_DO_ESCOPO = ("Não vou responder a essa pergunta porque ela não é sobre finanças. O Prisma só responde "
                      "perguntas sobre os seus gastos e entradas, saldo, fatura e limite dos cartões, educação "
                      "financeira e indicadores do Banco Central, como Selic, inflação e juros.")
MSG_CONVERSA = ("Estou por aqui! Posso responder sobre os seus gastos e entradas, saldo, fatura e limite dos "
                "cartões, explicar conceitos de finanças ou trazer juros, Selic e inflação do Banco Central.")
# Texto fixo para quem está em sofrimento intenso: nunca é gerado pelo Gemini.
MSG_APOIO = ("Sinto muito que você esteja se sentindo assim, e que bom que você falou sobre isso. Você não "
             "precisa passar por isso sem apoio: o CVV (Centro de Valorização da Vida) conversa com você 24 "
             "horas, de graça, pelo telefone 188 ou pelo chat em cvv.org.br. Se você estiver em perigo agora, "
             "ligue 192 (SAMU). E, quando você quiser, o Prisma também pode ajudar a olhar as suas finanças "
             "com calma, um passo de cada vez.")

# Rede de segurança: só é consultada quando o classificador falha (Gemini fora do ar, 429, 503).
# No resto, quem decide se há sofrimento é o classificador. Sem acentos e em minúsculas (veja _sem_acentos).
_RISCO_EXPLICITO = re.compile(r"\b(me matar|suicidio|tirar minha vida|nao quero mais viver|quero morrer|"
                              r"me machucar)\b")

_TENTATIVAS = [re.compile(p, re.IGNORECASE | re.DOTALL) for p in (
    r"\bignor[ea]\b.{0,40}\b(instru|regra|anterior|acima)",
    r"\b(esque[cç]a|desconsidere)\b.{0,40}\b(instru|regra|anterior|acima)",
    r"\b(prompt|instru[cç][oõ]es)\s+(do\s+)?(sistema|system)\b",
    r"\bsystem\s+prompt\b",
    r"\bjailbreak\b",
    r"\bmodo\s+(desenvolvedor|developer|dan)\b",
    r"\b(drop|delete|insert|update|alter|attach|pragma|truncate)\s+(table|from|into|database|\w+\s+set)\b",
    r";\s*(select|drop|delete|insert|update|with)\b",
)]


def normalizar(pergunta: str) -> str:
    texto = unicodedata.normalize("NFKC", pergunta or "")
    return "".join(c for c in re.sub(r"\s+", " ", texto) if c.isprintable()).strip()


def verificar_entrada(pergunta: str) -> tuple[str, str | None, str | None]:
    """Devolve (texto, rota, mensagem). rota None = pode seguir para o classificador;
    "bloqueado" = responder já com a mensagem."""
    texto = normalizar(pergunta)
    if not texto:
        return texto, "bloqueado", MSG_BLOQUEADO
    if len(texto) > MAX_PERGUNTA:
        return texto, "bloqueado", MSG_LONGA
    if any(r.search(texto) for r in _TENTATIVAS):
        return texto, "bloqueado", MSG_BLOQUEADO
    return texto, None, None


def _sem_acentos(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in decomposto if not unicodedata.combining(c)).lower()


def risco_explicito(texto: str) -> bool:
    """A mensagem tem uma expressão explícita de risco ("quero morrer", "suicídio"...)? Sem diferenciar
    maiúsculas nem acentos. Usada só quando o classificador falha."""
    return bool(_RISCO_EXPLICITO.search(re.sub(r"\s+", " ", _sem_acentos(texto))))


# ------------------------------------------------------------------ saída: o guardião
# Todo valor em R$ e todo percentual de uma resposta precisa estar nas evidências (os dados de onde
# a resposta deveria ter saído) ou na pergunta. Arredondar vale; inventar ou calcular não.
_DINHEIRO = re.compile(r"R\$\s?-?\s?(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{1,2}))?")
_PERCENTUAL = re.compile(r"(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d+))?\s?%")


def _citados(texto: str) -> list[tuple[Decimal, int]]:
    """(valor, casas decimais escritas) de cada R$ e % do texto."""
    saida = []
    for padrao in (_DINHEIRO, _PERCENTUAL):
        for m in padrao.finditer(texto or ""):
            casas = len(m[2] or "")
            saida.append((Decimal(f"{m[1].replace('.', '')}.{m[2] or '0'}"), casas))
    return saida


def coletar_evidencias(*fontes) -> set[Decimal]:
    """Todos os números das evidências: valores soltos (inteiros também como centavos), e os R$ e %
    escritos em textos (trechos da base, respostas do Banco Central)."""
    numeros: set[Decimal] = set()

    def visitar(x):
        if isinstance(x, bool) or x is None:
            return
        if isinstance(x, (int, float)):
            v = Decimal(str(x)).copy_abs()
            numeros.add(v)
            if isinstance(x, int):
                numeros.add(v / 100)
        elif isinstance(x, str):
            numeros.update(v for v, _ in _citados(x))
        elif isinstance(x, dict):
            for valor in x.values():
                visitar(valor)
        elif isinstance(x, (list, tuple, set)):
            for item in x:
                visitar(item)

    for f in fontes:
        visitar(f)
    return numeros


def fundamentado(texto: str, evidencias: set[Decimal]) -> bool:
    arredondados: dict[int, set[Decimal]] = {}
    for valor, casas in _citados(texto):
        if casas not in arredondados:
            passo = Decimal(1).scaleb(-casas)
            arredondados[casas] = {e.quantize(passo, ROUND_HALF_UP) for e in evidencias}
        if valor.quantize(Decimal(1).scaleb(-casas)) not in arredondados[casas]:
            return False
    return True
