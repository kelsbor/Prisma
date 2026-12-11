package br.com.prisma.financas.assistant

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import okhttp3.RequestBody
import retrofit2.http.Body
import retrofit2.http.POST

/** Servidor do assistente (pasta agent/). Só recebe a pergunta, o contexto e o resultado da consulta. */
interface AssistantApi {
    @POST("v1/gerar-sql")
    suspend fun gerarSql(@Body body: GerarSqlRequest): GerarSqlResponse

    @POST("v1/responder")
    suspend fun responder(@Body body: ResponderRequest): ResponderResponse

    /** Modo "agentes": a ponte do PC (projeto_agentes/ponte_app) repassa a mensagem ao orquestrador. */
    @POST("v1/conversar")
    suspend fun conversar(@Body body: ConversarRequest): ConversarResponse

    /** Modo "agentes": cópia do banco do app, para os agentes responderem com os mesmos dados. */
    @POST("v1/dados")
    suspend fun enviarDados(@Body banco: RequestBody): EnviarDadosResponse
}

@Serializable
data class EnviarDadosResponse(val ok: Boolean = false, val transacoes: Int = 0)

@Serializable
data class ConversarRequest(
    val mensagem: String,
    @SerialName("conversa_id") val conversaId: String,
)

@Serializable
data class ConversarResponse(
    val resposta: String,
    val rota: String = "",
    val destinos: List<String> = emptyList(),
)

@Serializable
data class Turno(val pergunta: String, val sql: String? = null)

@Serializable
data class ErroAnterior(val sql: String, val erro: String)

@Serializable
data class Contexto(
    val categorias: List<String> = emptyList(),
    val contas: List<String> = emptyList(),
    val bancos: List<String> = emptyList(),
)

@Serializable
data class GerarSqlRequest(
    val pergunta: String,
    val hoje: String,
    val historico: List<Turno> = emptyList(),
    val contexto: Contexto = Contexto(),
    @SerialName("erro_anterior") val erroAnterior: ErroAnterior? = null,
)

@Serializable
data class GerarSqlResponse(val status: String, val sql: String? = null, val mensagem: String? = null)

@Serializable
data class ResponderRequest(
    val pergunta: String,
    val hoje: String,
    val sql: String,
    val colunas: List<String>,
    val linhas: List<List<JsonElement>>,
    @SerialName("total_linhas") val totalLinhas: Int,
)

@Serializable
data class ResponderResponse(val status: String, val resposta: String)
