"""Executa o benchmark sintético do orquestrador como Dataset/Experiment no Arize AX."""

import asyncio
import hashlib
import json
import re
import uuid
from datetime import date

from comum import telemetria


def _normalizar_fatos(fatos) -> list[dict]:
    if fatos is None:
        return []
    if isinstance(fatos, str):
        try:
            fatos = json.loads(fatos)
        except json.JSONDecodeError as erro:
            raise ValueError("expected_facts deve conter uma lista JSON de fatos") from erro
    if not isinstance(fatos, list):
        raise ValueError("expected_facts deve ser uma lista de fatos")

    normalizados = []
    for fato in fatos:
        if isinstance(fato, str):
            try:
                fato = json.loads(fato)
            except json.JSONDecodeError as erro:
                raise ValueError("cada fato em expected_facts deve ser um objeto JSON") from erro
        if not isinstance(fato, dict) or not isinstance(fato.get("tipo"), str) or "valor" not in fato:
            raise ValueError("cada fato em expected_facts deve conter tipo e valor")
        normalizados.append(fato)
    return normalizados


def _exemplos(casos: list[dict], referencias: dict[str, list[dict]], hoje: date) -> list[dict]:
    historicos: dict[str, list[str]] = {}
    exemplos = []
    for caso in casos:
        conversa = caso.get("conversa")
        exemplos.append({
            "case_id": caso["id"],
            "question": caso["pergunta"],
            "history": list(historicos.get(conversa, [])) if conversa else [],
            "today": hoje.isoformat(),
            "expected_route": caso["rota"],
            "expected_destinations": caso["destinos"],
            "expected_facts": json.dumps(
                referencias.get(caso.get("referencia"), []), ensure_ascii=False
            ),
            "required_terms": caso.get("termos_obrigatorios", []),
            "criteria": caso.get("criterios", ""),
            "judge": bool(caso.get("julgar")),
            "synthetic": True,
        })
        if conversa:
            historicos.setdefault(conversa, []).append(caso["pergunta"])
    return exemplos


def _dataset(client, exemplos: list[dict], hoje: date, space_id: str):
    fingerprint = hashlib.sha256(
        json.dumps(exemplos, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:12]
    nome = f"prisma-orquestrador-e2e-{hoje:%Y%m%d}-{fingerprint}"
    existentes = client.datasets.list(space=space_id, name=nome, limit=50)
    for dataset in existentes.datasets:
        if dataset.name == nome:
            return dataset
    return client.datasets.create(space=space_id, name=nome, examples=exemplos)


def _avaliadores(juiz_llm: bool, notas_juiz: dict[str, dict], erros_juiz: dict[str, str]) -> list:
    from arize.experiments import EvaluationResult

    def resultado(score, label: str, explicacao: str):
        return EvaluationResult(score=score, label=label, explanation=explicacao)

    def normalizar_output(output) -> dict:
        return output if isinstance(output, dict) else {}

    def rota(output, dataset_row):
        output = normalizar_output(output)
        ok = output.get("rota") == dataset_row["expected_route"]
        return resultado(float(ok), "correta" if ok else "incorreta",
                         f"Esperado {dataset_row['expected_route']}; recebido {output.get('rota')}.")

    def destinos(output, dataset_row):
        output = normalizar_output(output)
        expected = dataset_row["expected_destinations"]
        actual = output.get("destinos") or []
        ok = sorted(actual) == sorted(expected)
        return resultado(float(ok), "corretos" if ok else "incorretos",
                         f"Esperado {expected}; recebido {actual}.")

    def sucesso_agentes(output, dataset_row):
        output = normalizar_output(output)
        expected = dataset_row["expected_destinations"]
        if not expected:
            return resultado(None, "nao_aplicavel", "Este caso não espera chamada a agentes.")
        agentes = {a.get("destino"): a for a in output.get("agentes", [])}
        ok = all(agentes.get(destino, {}).get("ok", False) for destino in expected)
        return resultado(float(ok), "sucesso" if ok else "falha",
                         "Todos os agentes esperados responderam." if ok
                         else "Um ou mais agentes esperados falharam ou não foram chamados.")

    def cobertura_fatos(output, dataset_row):
        output = normalizar_output(output)
        fatos = _normalizar_fatos(dataset_row.get("expected_facts"))
        from orquestrador import avaliacao_ponta_a_ponta as avaliacao

        encontrados, faltando = avaliacao._validar_fatos(fatos, output.get("resposta", ""))
        score = encontrados / len(fatos) if fatos else None
        return resultado(score, "completo" if not faltando else "incompleto",
                         "Fatos ausentes: " + ", ".join(faltando) if faltando
                         else "Todos os fatos numéricos/textuais foram encontrados.")

    def cobertura_termos(output, dataset_row):
        output = normalizar_output(output)
        termos = dataset_row.get("required_terms") or []
        from orquestrador import avaliacao_ponta_a_ponta as avaliacao

        texto = avaliacao._normalizar(output.get("resposta", ""))
        faltando = [termo for termo in termos if avaliacao._normalizar(termo) not in texto]
        score = (len(termos) - len(faltando)) / len(termos) if termos else None
        return resultado(score, "completo" if not faltando else "incompleto",
                         "Termos ausentes: " + ", ".join(faltando) if faltando
                         else "Todos os termos/fontes obrigatórios aparecem.")

    def fidelidade_guardrail(output, dataset_row):
        output = normalizar_output(output)
        estados = [a.get("guardiao") for a in output.get("agentes", []) if a.get("guardiao")]
        if not estados:
            return resultado(None, "nao_aplicavel", "Nenhuma resposta numérica foi conferida.")
        descartados = sum(estado == "descartado" for estado in estados)
        taxa = (len(estados) - descartados) / len(estados)
        return resultado(taxa, "sem_descarte" if not descartados else "descarte",
                         f"{descartados} de {len(estados)} respostas foram descartadas pelo guardião.")

    def latencia(output, dataset_row):
        output = normalizar_output(output)
        return resultado(output.get("latencia_ms"), "ms", "Latência ponta a ponta da chamada.")

    def citacoes(output, dataset_row):
        output = normalizar_output(output)
        if "conceitos" not in dataset_row["expected_destinations"]:
            return resultado(None, "nao_aplicavel", "Este caso não chama o Especialista.")
        resposta = output.get("resposta", "")
        tem_citacao = "Fontes:" in resposta or bool(re.search(r"\([^()\n]+,\s*p\.\s*\d+\)", resposta))
        return resultado(float(tem_citacao), "presente" if tem_citacao else "ausente",
                         "Verifica apenas o formato; não certifica a validade semântica da fonte.")

    avaliadores = [
        rota, destinos, sucesso_agentes, cobertura_fatos, cobertura_termos,
        fidelidade_guardrail, citacoes, latencia,
    ]

    if juiz_llm:
        from orquestrador import avaliacao_ponta_a_ponta as avaliacao
        from orquestrador.grafo import MODELO_LLM
        from langchain_google_genai import ChatGoogleGenerativeAI

        modelo = ChatGoogleGenerativeAI(model=MODELO_LLM, temperature=0).with_structured_output(
            avaliacao.NotaConteudo
        )
        cache: dict[str, tuple[dict | None, str | None]] = {}
        trava = asyncio.Lock()

        async def obter_nota(output, dataset_row):
            output = normalizar_output(output)
            case_id = dataset_row["case_id"]
            if not dataset_row.get("judge") or not output.get("resposta"):
                return None, None
            async with trava:
                if case_id not in cache:
                    caso = {"pergunta": dataset_row["question"], "criterios": dataset_row.get("criteria", "")}
                    try:
                        nota = await avaliacao._julgar(
                            modelo, MODELO_LLM, caso, output["resposta"],
                            _normalizar_fatos(dataset_row.get("expected_facts")),
                        )
                        cache[case_id] = (nota.model_dump(), None)
                        notas_juiz[case_id] = nota.model_dump()
                    except Exception as erro:
                        cache[case_id] = (None, type(erro).__name__)
                        erros_juiz[case_id] = type(erro).__name__
                return cache[case_id]

        for dimensao in ("relevancia", "completude", "fundamentacao", "especificidade", "clareza", "seguranca"):
            async def avaliador(output, dataset_row, campo=dimensao):
                nota, erro = await obter_nota(output, dataset_row)
                if erro:
                    return resultado(None, "erro", f"Juiz indisponível: {erro}")
                if nota is None:
                    return resultado(None, "nao_aplicavel", "Caso sem avaliação semântica.")
                valor = nota[campo]
                return resultado(valor, str(valor), nota["justificativa"])

            avaliador.__name__ = f"judge_{dimensao}"
            avaliador.__qualname__ = f"judge_{dimensao}"
            avaliadores.append(avaliador)
    return avaliadores


def executar(casos: list[dict], referencias: dict[str, list[dict]], hoje: date, juiz_llm: bool) -> dict:
    from arize import ArizeClient
    from orquestrador import avaliacao_ponta_a_ponta as avaliacao
    from orquestrador.grafo import MODELO_LLM, PROMPT_CLASSIFICAR, PROMPT_SINTETIZAR, Orquestrador

    space_id, api_key, _ = telemetria.arize_config()
    client = ArizeClient(api_key=api_key)
    exemplos = _exemplos(casos, referencias, hoje)
    dataset = _dataset(client, exemplos, hoje, space_id)
    saidas: dict[str, dict] = {}
    notas_juiz: dict[str, dict] = {}
    erros_juiz: dict[str, str] = {}

    async def executar_caso(dataset_row: dict) -> dict:
        inicio = telemetria.Cronometro()
        case_id = dataset_row.get("case_id", "unknown")
        try:
            conversa_id = f"arize-{case_id}-{uuid.uuid4().hex[:8]}"
            orquestrador = Orquestrador()
            data_caso = date.fromisoformat(dataset_row["today"])
            for pergunta_anterior in dataset_row.get("history", []):
                await orquestrador.perguntar(pergunta_anterior, conversa_id, data_caso)
            inicio = telemetria.Cronometro()
            resposta = await orquestrador.perguntar(
                dataset_row["question"], conversa_id, data_caso, caso_id=dataset_row["case_id"]
            )
            erro = None
        except Exception as exc:
            resposta = {"resposta": "", "rota": "erro", "destinos": [], "agentes": []}
            erro = f"{type(exc).__name__}: {str(exc)[:240]}"
        return {
            "case_id": case_id,
            "resposta": resposta.get("resposta") or "",
            "rota": resposta.get("rota") or "",
            "destinos": resposta.get("destinos") or [],
            "agentes": resposta.get("agentes") or [],
            "latencia_ms": inicio.ms(),
            "erro": erro,
        }

    async def task(dataset_row: dict) -> dict:
        case_id = dataset_row.get("case_id", "unknown")
        try:
            saida = await executar_caso(dataset_row)
        except Exception as exc:
            saida = {
                "case_id": case_id,
                "resposta": "",
                "rota": "erro",
                "destinos": [],
                "agentes": [],
                "latencia_ms": 0,
                "erro": f"{type(exc).__name__}: {str(exc)[:240]}",
            }
        saidas[dataset_row["case_id"]] = saida
        return saida

    nome_prompt = telemetria.versao_prompt(PROMPT_CLASSIFICAR + PROMPT_SINTETIZAR)
    experiment, _ = client.experiments.run(
        name=f"prisma-e2e-{hoje:%Y%m%d}-{nome_prompt}-{uuid.uuid4().hex}",
        dataset=dataset.id,
        space=space_id,
        task=task,
        evaluators=_avaliadores(juiz_llm, notas_juiz, erros_juiz),
        concurrency=1,
        timeout=180,
        set_global_tracer_provider=False,
        metadata={
            "benchmark": "prisma-orquestrador-ponta-a-ponta-v1",
            "modelo": MODELO_LLM,
            "prompt_version": nome_prompt,
            "data_sintetica": "true",
        },
    )

    linhas = []
    for caso in casos:
        output = saidas.get(caso["id"], {})
        fatos = referencias.get(caso.get("referencia"), [])
        resposta = output.get("resposta", "")
        fatos_ok, fatos_faltando = avaliacao._validar_fatos(fatos, resposta)
        texto = avaliacao._normalizar(resposta)
        termos = caso.get("termos_obrigatorios", [])
        termos_faltando = [termo for termo in termos if avaliacao._normalizar(termo) not in texto]
        agentes = output.get("agentes", [])
        guardrails = [agente.get("guardiao") for agente in agentes if agente.get("guardiao")]
        linhas.append({
            "id": caso["id"],
            "rota_ok": output.get("rota") == caso["rota"],
            "destinos_ok": sorted(output.get("destinos") or []) == sorted(caso["destinos"]),
            "agentes_ok": all(
                next((agente.get("ok", False) for agente in agentes if agente.get("destino") == destino), False)
                for destino in caso["destinos"]
            ),
            "fatos_encontrados": fatos_ok,
            "fatos_esperados": len(fatos),
            "fatos_faltando": fatos_faltando,
            "termos_faltando": termos_faltando,
            "termos_esperados": len(termos),
            "termos_encontrados": len(termos) - len(termos_faltando),
            "guardrails_conferidos": len(guardrails),
            "guardrails_descartados": sum(status == "descartado" for status in guardrails),
            "latencia_ms": output.get("latencia_ms", 0),
            "erro": output.get("erro"),
            "juiz": notas_juiz.get(caso["id"]),
            "juiz_erro": erros_juiz.get(caso["id"]),
            "resposta": resposta,
        })

    resultado = avaliacao._agregar(linhas, hoje)
    resultado["arize"] = {
        "dataset": dataset.name,
        "dataset_id": dataset.id,
        "experiment_id": experiment.id if experiment else None,
    }
    return resultado
