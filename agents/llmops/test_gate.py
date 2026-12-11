import json

from llmops import gate

LIM = {
    "tolerancia": {"min": 0.05, "max_relativa": 0.5},
    "x": {
        "min": {"cobertura": 0.8},
        "max": {"latencia": 100},
        "inconclusivo_se_maior_que": {"falhas": 0},
    },
}
BOM = {"cobertura": 0.9, "latencia": 90, "falhas": 0}


def situacoes(resultado, baseline=None, lim=LIM):
    return {li["metrica"]: li["situacao"] for li in gate.verificar("x", resultado, lim, baseline)}


def test_passa_quando_dentro_dos_limiares():
    assert set(situacoes(BOM).values()) == {"ok"}
    assert gate.codigo_de_saida(gate.verificar("x", BOM, LIM)) == 0


def test_falha_abaixo_do_minimo_ou_acima_do_maximo():
    s = situacoes({**BOM, "cobertura": 0.5, "latencia": 500})
    assert s == {"cobertura": "FALHOU", "latencia": "FALHOU"}


def test_metrica_ausente_ou_nula_reprova():
    assert situacoes({"latencia": 90})["cobertura"] == "AUSENTE"
    assert situacoes({"cobertura": None, "latencia": 90})["cobertura"] == "AUSENTE"
    assert gate.codigo_de_saida(gate.verificar("x", {}, LIM)) == 1


def test_booleano_nao_vale_como_numero():
    assert situacoes({"cobertura": True, "latencia": 90})["cobertura"] == "AUSENTE"


def test_regressao_contra_o_baseline():
    base = {"x": {"cobertura": 0.95, "latencia": 50}}
    assert situacoes({"cobertura": 0.85, "latencia": 60}, base)["cobertura"] == "REGREDIU"
    assert situacoes({"cobertura": 0.91, "latencia": 60}, base)["cobertura"] == "ok"
    assert situacoes({"cobertura": 0.9, "latencia": 90}, base)["latencia"] == "REGREDIU"


def test_baseline_ausente_nao_regride():
    assert set(situacoes(BOM, baseline={}).values()) == {"ok"}


def test_inconclusivo_so_avisa():
    linhas = gate.verificar("x", {**BOM, "falhas": 2}, LIM)
    assert {li["metrica"]: li["situacao"] for li in linhas}["falhas"] == "INCONCLUSIVO"
    assert gate.codigo_de_saida(linhas) == 3


def test_reprovacao_vence_inconclusivo():
    linhas = gate.verificar("x", {"cobertura": 0.1, "latencia": 1, "falhas": 3}, LIM)
    assert gate.codigo_de_saida(linhas) == 1


def test_main_devolve_codigos_de_saida(tmp_path):
    lim = tmp_path / "l.json"
    lim.write_text(json.dumps(LIM))
    base = tmp_path / "sem_baseline.json"

    def roda(resultado, tipo="x"):
        arq = tmp_path / "r.json"
        arq.write_text(json.dumps(resultado))
        return gate.main([tipo, str(arq), "--limiares", str(lim), "--baseline", str(base)])

    assert roda(BOM) == 0
    assert roda({**BOM, "cobertura": 0.1}) == 1
    assert roda({**BOM, "falhas": 1}) == 3
    assert roda(BOM, tipo="inexistente") == 2
    assert gate.main(["x"]) == 2
    assert gate.main(["x", str(tmp_path / "nao_existe.json"), "--limiares", str(lim)]) == 2


def test_json_vazio_reprova_com_os_limiares_reais(tmp_path):
    arq = tmp_path / "vazio.json"
    arq.write_text("{}")
    for tipo in ("roteamento", "ponta_a_ponta", "rag"):
        assert gate.main([tipo, str(arq)]) == 1


def test_limiares_e_baseline_do_repositorio_sao_coerentes():
    lim = json.loads(gate.LIMIARES.read_text(encoding="utf-8"))
    base = json.loads(gate.BASELINE.read_text(encoding="utf-8"))
    assert set(lim) >= {"roteamento", "ponta_a_ponta", "rag"}
    for tipo, metricas in base.items():
        if tipo.startswith("_"):
            continue
        conhecidas = set(lim[tipo].get("min", {})) | set(lim[tipo].get("max", {}))
        assert set(metricas) <= conhecidas, f"baseline de {tipo} com métrica sem limiar"
        assert all(isinstance(v, (int, float)) for v in metricas.values())
