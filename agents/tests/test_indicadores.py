"""Agente de Indicadores sem internet: a API do Banco Central é simulada com respostas no formato real."""

import json

import pytest

from indicadores import bcb, consultas
from indicadores.series import SERIES

# formato real da API SGS: lista de {"data": "dd/mm/aaaa", "valor": "texto"}
FALSO = {
    432: [{"data": "13/11/2026", "valor": "15.00"}],
    433: [{"data": "01/10/2026", "valor": "0.36"}],
    13522: [{"data": "01/10/2026", "valor": "4.68"}],
    22022: [{"data": "01/05/2026", "valor": "439.90"}],
    25477: [{"data": "01/05/2026", "valor": "15.08"}],
    20741: [{"data": "01/05/2026", "valor": "138.30"}],
    25463: [{"data": "01/05/2026", "valor": "7.50"}],
    20748: [{"data": "01/05/2026", "valor": "60.10"}],
    20740: [{"data": "01/05/2026", "valor": "58.20"}],
}


@pytest.fixture
def api(monkeypatch, tmp_path):
    chamadas = []

    def baixar(codigo, n):
        chamadas.append(codigo)
        return FALSO[codigo] * n
    monkeypatch.setattr(bcb, "_baixar", baixar)
    monkeypatch.setattr(bcb, "CACHE", tmp_path / "cache.json")
    return chamadas


def test_codigos_das_series():
    assert {s["codigo"] for s in SERIES.values()} == set(FALSO)


def test_indicador_e_cache(api):
    r = consultas.indicador("rotativo")
    assert r["valor"] == 439.9 and r["referencia"] == "mai/2026" and "22022" in r["fonte"]
    assert r["origem"] == "api"
    assert consultas.indicador("rotativo")["origem"] == "cache"          # segunda vez não chama a API
    assert api.count(22022) == 1


def test_api_fora_do_ar_usa_cache_antigo(api, monkeypatch):
    consultas.indicador("selic")
    cache = json.loads(bcb.CACHE.read_text())
    for item in cache.values():
        item["ts"] = 0                                                   # cache vencido
    bcb.CACHE.write_text(json.dumps(cache))

    def fora(codigo, n):
        raise OSError("sem rede")
    monkeypatch.setattr(bcb, "_baixar", fora)
    r = consultas.indicador("selic")
    assert r["origem"] == "cache antigo" and "aviso" in r and r["valor"] == 15.0
    with pytest.raises(Exception, match="sem cache"):
        consultas.indicador("ipca_mes")                                  # nunca baixado: erro claro


def test_origem_cache_antigo_e_normalizada_no_trace(monkeypatch):
    class Span:
        def __init__(self):
            self.atributos = {}

        def set_attribute(self, chave, valor):
            self.atributos[chave] = valor

    span = Span()

    class Contexto:
        def __enter__(self):
            return span

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(consultas.telemetria, "span", lambda *args, **kwargs: Contexto())
    monkeypatch.setattr(consultas, "_indicador", lambda nome: {"origem": "cache antigo", "aviso": "desatualizado"})

    assert consultas.indicador("selic")["origem"] == "cache antigo"
    assert span.atributos["prisma.indicator.origin"] == "cache_antigo"
    assert span.atributos["prisma.indicator.stale"] is True


def test_juros_do_credito(api):
    r = consultas.juros_do_credito()
    rot = next(m for m in r["modalidades"] if m["modalidade"].startswith("cartão"))
    assert rot["ao_ano"] == 439.9 and rot["ao_mes"] == 15.08 and rot["vezes_a_selic"] == 29.3
    assert any("Selic: 15,00%" in linha for linha in r["resumo"])


def test_simulacao_com_teto_do_rotativo(api):
    r = consultas.simular(1000, "rotativo", 3)                          # 15,08% ao mês por 3 meses
    assert r["juros"] == round(1000 * (1.1508 ** 3 - 1), 2) and not r["teto_aplicado"]
    longo = consultas.simular(1000, "rotativo", 12)                     # passaria de 100%: para no teto
    assert longo["teto_aplicado"] and longo["juros"] == 1000.0 and longo["total"] == 2000.0
    pessoal = consultas.simular(1000, "credito_pessoal", 12)            # anual convertido em mensal
    assert pessoal["juros"] == pytest.approx(601.0, abs=0.5)


def test_simular_rendimento_e_aporte_mensal_com_selic(api):
    rendimento = consultas.simular_rendimento(1000, 12)
    assert rendimento["total_estimado"] == pytest.approx(1150.0)
    assert "selic" in rendimento["texto"].casefold()
    assert "não inclui impostos" in rendimento["texto"].casefold()

    aporte = consultas.simular_aporte_mensal(12000, 12, saldo_inicial=1000)
    taxa_mes = (1 + 0.15) ** (1 / 12) - 1
    valor_futuro = 1000 * (1 + taxa_mes) ** 12 + aporte["aporte_mensal"] * \
        ((1 + taxa_mes) ** 12 - 1) / taxa_mes
    assert valor_futuro == pytest.approx(12000, abs=0.06)


def test_simular_financiamento_price_e_amortizacao_extra(api):
    financiamento = consultas.simular_financiamento(10000, 12)
    taxa_mes = (1 + 0.601) ** (1 / 12) - 1
    parcela = 10000 * taxa_mes / (1 - (1 + taxa_mes) ** -12)
    assert financiamento["sistema"] == "Price"
    assert financiamento["parcela"] == pytest.approx(parcela, abs=0.01)
    assert financiamento["juros"] > 0 and "taxa média" in financiamento["texto"]

    amortizacao = consultas.simular_amortizacao(10000, 24, 200)
    assert amortizacao["meses_com_extra"] < 24
    assert amortizacao["meses_economizados"] > 0 and amortizacao["economia_juros"] > 0
    assert amortizacao["sistema"] == "Price"


def test_simulacoes_novas_validam_valores_e_prazos():
    with pytest.raises(ValueError, match="valor deve ser positivo"):
        consultas.simular_rendimento(0, 12)
    with pytest.raises(ValueError, match="entre 1 e 600"):
        consultas.simular_aporte_mensal(1000, 0)
    with pytest.raises(ValueError, match="valor deve ser positivo"):
        consultas.simular_financiamento(-1, 12)
    with pytest.raises(ValueError, match="saldo_devedor"):
        consultas.simular_amortizacao(0, 12, 100)


def test_api_responde_304_pede_um_ponto_a_mais(monkeypatch):
    """A API do BCB responde 304 para "ultimos/1" da série 13522 (IPCA 12 meses); com 2 pontos funciona."""
    import urllib.error
    pedidos = []

    def get(codigo, n):
        pedidos.append(n)
        if n == 1:
            raise urllib.error.HTTPError("https://api.bcb.gov.br", 304, "Not Modified", {}, None)
        return [{"data": "01/09/2026", "valor": "4.58"}, {"data": "01/10/2026", "valor": "4.63"}][-n:]
    monkeypatch.setattr(bcb, "_get", get)
    assert bcb._baixar(13522, 1) == [{"data": "01/10/2026", "valor": "4.63"}]
    assert pedidos == [1, 2]


def test_outros_erros_http_nao_sao_mascarados(monkeypatch):
    import urllib.error

    def get(codigo, n):
        raise urllib.error.HTTPError("https://api.bcb.gov.br", 500, "Erro", {}, None)
    monkeypatch.setattr(bcb, "_get", get)
    with pytest.raises(urllib.error.HTTPError):
        bcb._baixar(13522, 1)
