"""O que o Agente de Indicadores responde. Todas as contas são feitas aqui, em Python."""

from datetime import date

from indicadores import bcb
from indicadores.series import SERIES, url_da_serie
from comum import telemetria

MESES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
TETO_ROTATIVO = 1.0      # Lei 14.690/2023: juros e encargos do rotativo limitados a 100% do valor original
MAX_MESES_SIMULACAO = 600


def _pct(v: float) -> str:
    return f"{v:,.2f}%".replace(",", "X").replace(".", ",").replace("X", ".")


def _brl(v: float) -> str:
    return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _validar_meses(meses: int) -> None:
    if not 1 <= meses <= MAX_MESES_SIMULACAO:
        raise ValueError(f"meses deve estar entre 1 e {MAX_MESES_SIMULACAO}")


def _taxa_mensal_efetiva(nome: str) -> tuple[float, dict]:
    base = indicador(nome)
    taxa_anual = base["valor"] / 100
    if taxa_anual <= -1:
        raise ValueError("a taxa anual precisa ser maior que -100%")
    return (1 + taxa_anual) ** (1 / 12) - 1, base


def _prestacao_price(principal: float, taxa_mensal: float, meses: int) -> float:
    if taxa_mensal == 0:
        return principal / meses
    return principal * taxa_mensal / (1 - (1 + taxa_mensal) ** -meses)


def _referencia(nome: str, data_iso: str) -> str:
    d = date.fromisoformat(data_iso)
    return d.strftime("%d/%m/%Y") if nome == "selic" else f"{MESES[d.month - 1]}/{d.year}"


def indicador(nome: str) -> dict:
    with telemetria.span("prisma.indicators.lookup", {"prisma.indicator.name": nome}, tipo="TOOL") as trace:
        telemetria.definir_input(trace, {"nome": nome})
        resultado = _indicador(nome)
        if trace:
            trace.set_attribute("prisma.indicator.origin", resultado["origem"].replace(" ", "_"))
            trace.set_attribute("prisma.indicator.stale", "aviso" in resultado)
        telemetria.definir_output(trace, resultado)
        return resultado


def _indicador(nome: str) -> dict:
    if nome not in SERIES:
        raise ValueError(f"Indicador desconhecido: {nome}. Opções: {', '.join(SERIES)}")
    s = SERIES[nome]
    r = bcb.ultimos(s["codigo"], 1)
    p = r["pontos"][-1]
    saida = {"indicador": nome, "nome": s["nome"], "valor": p["valor"], "unidade": s["unidade"],
             "texto": f"{s['nome']}: {_pct(p['valor'])} {s['unidade'].removeprefix('% ')}",
             "referencia": _referencia(nome, p["data"]), "explicacao": s["explicacao"],
             "fonte": f"Banco Central do Brasil, série SGS {s['codigo']}", "url": url_da_serie(s["codigo"]),
             "origem": r["origem"], "consultado_em": r["consultado_em"]}
    if "aviso" in r:
        saida["aviso"] = r["aviso"]
    return saida


def _seguro(nome):
    try:
        return indicador(nome)
    except Exception as e:
        return {"indicador": nome, "erro": str(e)}


def juros_do_credito() -> dict:
    """Juros médios das modalidades de crédito para pessoas físicas, comparados com a Selic."""
    selic = _seguro("selic")
    modalidades = []
    for nome, s in SERIES.items():
        if s["grupo"] != "credito":
            continue
        a = _seguro(nome)
        if "erro" in a:
            modalidades.append(a)
            continue
        item = {"modalidade": s["nome"].removeprefix("Juros do ").removeprefix("Juros médios do "),
                "ao_ano": a["valor"], "referencia": a["referencia"], "fonte": a["fonte"]}
        if s.get("par_mensal"):
            m = _seguro(s["par_mensal"])
            if "erro" not in m:
                item["ao_mes"] = m["valor"]
        if "erro" not in selic and selic["valor"] > 0:
            item["vezes_a_selic"] = round(a["valor"] / selic["valor"], 1)
        modalidades.append(item)
    linhas = [f"{m['modalidade']}: {_pct(m['ao_ano'])} ao ano" + (f" ({_pct(m['ao_mes'])} ao mês)" if "ao_mes" in m else "")
              + f", {m['referencia']}" for m in modalidades if "ao_ano" in m]
    if "erro" not in selic:
        linhas.append(f"Selic: {_pct(selic['valor'])} ao ano, {selic['referencia']}")
    return {"modalidades": modalidades, "selic": selic, "resumo": linhas,
            "fonte": "Banco Central do Brasil (estatísticas de crédito, taxas médias de novas operações)"}


def simular(valor: float, modalidade: str, meses: int) -> dict:
    """Quanto custaria deixar `valor` numa modalidade por `meses`, com a taxa média do mercado."""
    with telemetria.span("prisma.indicators.simulation", {"prisma.indicator.modality": modalidade,
                                                           "prisma.indicator.months": meses},
                         tipo="TOOL") as trace:
        telemetria.definir_input(trace, {"valor": valor, "modalidade": modalidade, "meses": meses})
        resultado = _simular(valor, modalidade, meses)
        if trace:
            trace.set_attribute("prisma.indicator.rotativo_cap_applied", resultado["teto_aplicado"])
        telemetria.definir_output(trace, resultado)
        return resultado


def _simular(valor: float, modalidade: str, meses: int) -> dict:
    if modalidade not in ("rotativo", "cheque_especial", "credito_pessoal"):
        raise ValueError("modalidade deve ser rotativo, cheque_especial ou credito_pessoal")
    if valor <= 0 or not 1 <= meses <= 60:
        raise ValueError("valor deve ser positivo e meses entre 1 e 60")
    s = SERIES[modalidade]
    if s.get("par_mensal"):
        base = indicador(s["par_mensal"])
        taxa_mes = base["valor"] / 100
    else:
        base = indicador(modalidade)
        taxa_mes = (1 + base["valor"] / 100) ** (1 / 12) - 1
    juros = valor * ((1 + taxa_mes) ** meses - 1)
    teto_aplicado = False
    if modalidade == "rotativo" and juros > valor * TETO_ROTATIVO:
        juros, teto_aplicado = valor * TETO_ROTATIVO, True
    total = valor + juros
    texto = (f"{_brl(valor)} no {s['nome'].removeprefix('Juros do ').lower()} por {meses} "
             f"{'mês' if meses == 1 else 'meses'} viram cerca de {_brl(total)} ({_brl(juros)} de juros), "
             f"com a taxa média de {_pct(taxa_mes * 100)} ao mês ({base['referencia']}).")
    if teto_aplicado:
        texto += " Os juros pararam em 100% do valor original por causa do teto legal do rotativo."
    return {"valor": valor, "modalidade": modalidade, "meses": meses, "taxa_mensal": round(taxa_mes * 100, 2),
            "juros": round(juros, 2), "total": round(total, 2), "teto_aplicado": teto_aplicado, "texto": texto,
            "fonte": base["fonte"], "referencia": base["referencia"],
            "observacao": "Estimativa com a taxa média do mercado; a taxa real está no contrato ou na fatura e "
                          "pode ser diferente. Não inclui IOF nem tarifas."}


def simular_rendimento(valor: float, meses: int) -> dict:
    """Projeta um valor único com a taxa Selic anual convertida em taxa mensal efetiva."""
    if valor <= 0:
        raise ValueError("valor deve ser positivo")
    _validar_meses(meses)
    taxa_mes, base = _taxa_mensal_efetiva("selic")
    total = valor * (1 + taxa_mes) ** meses
    rendimento = total - valor
    texto = (f"{_brl(valor)} projetados por {meses} meses pela Selic de {_pct(base['valor'])} ao ano "
             f"({base['referencia']}) resultariam em cerca de {_brl(total)}. "
             f"Rendimento bruto estimado: {_brl(rendimento)}. Não inclui impostos, inflação ou taxas.")
    return {"valor_inicial": valor, "meses": meses, "taxa_mensal": round(taxa_mes * 100, 4),
            "rendimento_bruto": round(rendimento, 2), "total_estimado": round(total, 2),
            "texto": texto, "fonte": base["fonte"], "referencia": base["referencia"],
            "observacao": "Projeção ilustrativa pela Selic; não representa rendimento garantido de produto financeiro."}


def simular_aporte_mensal(meta: float, meses: int, saldo_inicial: float = 0) -> dict:
    """Calcula o aporte no fim de cada mês para atingir uma meta, usando a Selic como referência."""
    if meta <= 0 or saldo_inicial < 0:
        raise ValueError("meta deve ser positiva e saldo_inicial não pode ser negativo")
    _validar_meses(meses)
    taxa_mes, base = _taxa_mensal_efetiva("selic")
    saldo_futuro = saldo_inicial * (1 + taxa_mes) ** meses
    falta = max(0, meta - saldo_futuro)
    fator_aportes = ((1 + taxa_mes) ** meses - 1) / taxa_mes if taxa_mes else meses
    aporte = falta / fator_aportes
    texto = (f"Para alcançar {_brl(meta)} em {meses} meses, partindo de {_brl(saldo_inicial)}, "
             f"o aporte mensal estimado é {_brl(aporte)}. Considera aportes no fim de cada mês e a Selic "
             f"de {_pct(base['valor'])} ao ano ({base['referencia']}); é uma projeção bruta, sem impostos, "
             "inflação ou taxas.")
    return {"meta": meta, "meses": meses, "saldo_inicial": saldo_inicial, "aporte_mensal": round(aporte, 2),
            "taxa_mensal": round(taxa_mes * 100, 4), "fonte": base["fonte"],
            "referencia": base["referencia"], "texto": texto,
            "observacao": "A Selic é uma referência; o rendimento real depende das condições do produto financeiro."}


def simular_financiamento(valor: float, meses: int) -> dict:
    """Estima parcelas Price usando a taxa média anual de crédito pessoal do Banco Central."""
    if valor <= 0:
        raise ValueError("valor deve ser positivo")
    _validar_meses(meses)
    taxa_mes, base = _taxa_mensal_efetiva("credito_pessoal")
    parcela = _prestacao_price(valor, taxa_mes, meses)
    total = parcela * meses
    juros = total - valor
    texto = (f"Financiando {_brl(valor)} em {meses} meses pelo sistema Price, a parcela estimada é "
             f"{_brl(parcela)}, o total {_brl(total)} e os juros {_brl(juros)}. Usa a taxa média do crédito "
             f"pessoal de {_pct(base['valor'])} ao ano ({base['referencia']}); não inclui IOF, tarifas ou "
             "condições específicas de contrato.")
    return {"valor_financiado": valor, "meses": meses, "sistema": "Price", "taxa_mensal": round(taxa_mes * 100, 4),
            "parcela": round(parcela, 2), "total": round(total, 2), "juros": round(juros, 2),
            "fonte": base["fonte"], "referencia": base["referencia"], "texto": texto,
            "observacao": "Estimativa baseada na média do crédito pessoal; a taxa do financiamento real pode diferir."}


def simular_amortizacao(saldo_devedor: float, meses_restantes: int, amortizacao_extra_mensal: float) -> dict:
    """Projeta quitação Price com amortização extra mensal, usando a média de crédito pessoal do BCB."""
    if saldo_devedor <= 0 or amortizacao_extra_mensal <= 0:
        raise ValueError("saldo_devedor e amortizacao_extra_mensal devem ser positivos")
    _validar_meses(meses_restantes)
    taxa_mes, base = _taxa_mensal_efetiva("credito_pessoal")
    parcela_base = _prestacao_price(saldo_devedor, taxa_mes, meses_restantes)
    juros_sem_extra = max(0, parcela_base * meses_restantes - saldo_devedor)

    saldo = saldo_devedor
    juros_com_extra = 0.0
    meses_com_extra = 0
    while saldo > 0.005 and meses_com_extra < meses_restantes:
        juros_mes = saldo * taxa_mes
        pagamento = min(saldo + juros_mes, parcela_base + amortizacao_extra_mensal)
        principal_pago = pagamento - juros_mes
        if principal_pago <= 0:
            raise ValueError("a parcela não cobre os juros do período")
        saldo = max(0, saldo - principal_pago)
        juros_com_extra += juros_mes
        meses_com_extra += 1

    economia = max(0, juros_sem_extra - juros_com_extra)
    meses_economizados = meses_restantes - meses_com_extra
    texto = (f"Com saldo devedor de {_brl(saldo_devedor)} e {meses_restantes} meses restantes, a parcela "
             f"Price de referência seria {_brl(parcela_base)}. Acrescentando {_brl(amortizacao_extra_mensal)} "
             f"por mês, a quitação estimada ocorreria em {meses_com_extra} meses, com economia de juros de "
             f"{_brl(economia)} e {meses_economizados} meses a menos. Usa a taxa média do crédito pessoal de "
             f"{_pct(base['valor'])} ao ano ({base['referencia']}); não inclui tarifas ou condições específicas "
             "do contrato.")
    return {"saldo_devedor": saldo_devedor, "meses_restantes": meses_restantes,
            "amortizacao_extra_mensal": amortizacao_extra_mensal, "sistema": "Price",
            "parcela_price_estimada": round(parcela_base, 2), "meses_com_extra": meses_com_extra,
            "juros_sem_extra": round(juros_sem_extra, 2), "juros_com_extra": round(juros_com_extra, 2),
            "economia_juros": round(economia, 2), "meses_economizados": meses_economizados,
            "taxa_mensal": round(taxa_mes * 100, 4), "fonte": base["fonte"],
            "referencia": base["referencia"], "texto": texto,
            "observacao": "Simulação Price aproximada com média de mercado; use a taxa e saldo do contrato para um cálculo contratual."}


def historico(nome: str, n: int = 12) -> dict:
    with telemetria.span("prisma.indicators.history", {"prisma.indicator.name": nome,
                                                       "prisma.indicator.months": n}, tipo="TOOL") as trace:
        telemetria.definir_input(trace, {"nome": nome, "meses": n})
        resultado = _historico(nome, n)
        if trace:
            trace.set_attribute("prisma.indicator.origin", resultado["origem"].replace(" ", "_"))
            trace.set_attribute("prisma.indicator.points", len(resultado["pontos"]))
        telemetria.definir_output(trace, resultado)
        return resultado


def _historico(nome: str, n: int = 12) -> dict:
    if nome not in SERIES:
        raise ValueError(f"Indicador desconhecido: {nome}. Opções: {', '.join(SERIES)}")
    s = SERIES[nome]
    r = bcb.ultimos(s["codigo"], max(1, min(n, 60)))
    return {"indicador": nome, "nome": s["nome"], "unidade": s["unidade"], "fonte": f"Banco Central do Brasil, série SGS {s['codigo']}",
            "pontos": [{"referencia": _referencia(nome, p["data"]), "valor": p["valor"]} for p in r["pontos"]],
            "origem": r["origem"]}

