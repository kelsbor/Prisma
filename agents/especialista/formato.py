"""Texto dos dados da pessoa para o prompt do Especialista, já no formato brasileiro.

O Gemini copia os valores como estão escritos aqui (R$ 2.227,60; 16,4%). Isso evita que ele reescreva
números em outro formato (R$ 2,227.60), que o guardião do orquestrador não reconhece e descarta.
"""


def brl(valor) -> str:
    if valor is None:
        return "não informado"
    s = f"{abs(float(valor)):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {'-' if float(valor) < 0 else ''}{s}"


def pct(valor) -> str:
    return f"{float(valor):.1f}".replace(".", ",") + "%"


def _data(iso: str) -> str:
    a, m, d = iso.split("-")
    return f"{d}/{m}/{a}"


def formatar(r: dict | None) -> str:
    """Resumo (de especialista.dados.resumo) em linhas legíveis, com os valores prontos para citar."""
    if not r:
        return "(não informados)"
    if "erro" in r:
        return f"(indisponíveis: {r['erro']})"
    if "periodo" not in r:                       # outro formato de dados: vai como veio
        return str(r)
    linhas = [f"Mês de referência: {r['periodo']}"]
    if r.get("observacao"):
        linhas.append(f"Observação: {r['observacao']}")
    linhas.append(f"No mês: entradas {brl(r['entradas'])}; gastos {brl(r['gastos'])}; saldo do mês {brl(r['saldo_do_mes'])}")
    if r.get("maiores_gastos_por_categoria"):
        linhas.append("Maiores gastos do mês: " + "; ".join(
            f"{c['categoria']} {brl(c['total'])}" for c in r["maiores_gastos_por_categoria"]))
    u = r.get("ultimos_90_dias")
    if u:
        linhas.append(f"Últimos 90 dias ({_data(u['de'])} a {_data(u['ate'])}): gasto total {brl(u['gasto_total'])}, "
                      f"média de {brl(u['media_por_mes'])} por mês")
        if u.get("onde_mais_gasta"):
            linhas.append("Onde mais gasta (90 dias): " + "; ".join(
                f"{c['categoria']} {brl(c['total'])} (média de {brl(c['media_por_mes'])} por mês, {c['compras']} compras)"
                for c in u["onde_mais_gasta"]))
        if u.get("estabelecimentos"):
            linhas.append("Estabelecimentos (90 dias): " + "; ".join(
                f"{e['onde']} {brl(e['total'])} em {e['compras']} compras" for e in u["estabelecimentos"]))
    if r.get("gastos_recorrentes"):
        linhas.append("Gastos que se repetem todo mês: " + "; ".join(
            f"{g['onde']} ({g['categoria']}), média de {brl(g['media_por_mes'])} por mês, em {g['meses']} meses"
            + (f" ({g['compras']} compras)" if g.get("compras", 0) > g["meses"] else "")
            for g in r["gastos_recorrentes"]))
    j = r.get("juros_e_tarifas_90_dias")
    if j and j.get("total"):
        linhas.append(f"Juros e tarifas pagos (90 dias): {brl(j['total'])} — " + "; ".join(
            f"{i['o_que']} {brl(i['total'])} ({i['vezes']} vez(es))" for i in j["itens"]))
    p = r.get("parcelas_futuras")
    if p and p.get("quantidade"):
        linhas.append(f"Parcelas futuras: {brl(p['total'])} em {p['quantidade']} parcela(s)")
    for c in r.get("contas") or []:
        if c["tipo"] == "cartão":
            t = f"Cartão {c['conta']}: fatura atual {brl(c['saldo_ou_fatura'])}"
            if c.get("limite_total"):
                t += f", limite {brl(c['limite_total'])}, disponível {brl(c.get('limite_disponivel'))}"
            if c.get("uso_do_limite_pct") is not None:
                t += f", uso do limite {pct(c['uso_do_limite_pct'])}"
        else:
            t = f"Conta {c['conta']}: saldo {brl(c['saldo_ou_fatura'])}"
        linhas.append(t)
    return "\n".join(linhas)
