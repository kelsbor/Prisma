package br.com.prisma.financas.data.remote

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.net.URLDecoder
import java.net.URLEncoder

/**
 * Como o app conversa com o Pluggy Connect (https://connect.pluggy.ai) dentro de uma WebView.
 *
 * Não há SDK Android oficial; este é o mesmo protocolo do SDK React Native da Pluggy
 * (react-native-pluggy-connect 1.8.0): a página chama `window.ReactNativeWebView.postMessage(json)`
 * com `{type, message}`:
 * - LOCATION: `message` traz parâmetros de URL com os eventos (`events=OPEN,...,SUCCESS`, `item_id`, `error`...);
 * - OAUTH_OPEN: `message` é a URL de autorização (Meu Pluggy). O app abre numa segunda WebView, dentro do app,
 *   com `window.opener.postMessage` ligado de volta ao Connect (como o OauthInAppWebView do SDK);
 * - LINK_OPEN: links comuns (termos, privacidade), abertos no navegador.
 */
object PluggyConnectProtocol {
    const val CONNECT_URL = "https://connect.pluggy.ai"
    const val BRIDGE_NAME = "ReactNativeWebView"
    private const val SDK_VERSION = "react-native-pluggy-connect@1.8.0"

    fun buildUrl(connectToken: String, language: String = "pt"): String {
        val params = linkedMapOf(
            "connect_token" to connectToken,
            "lang" to language,
            "sdkVersion" to SDK_VERSION,
        )
        return "$CONNECT_URL/?" + params.entries.joinToString("&") { (k, v) -> "$k=${encode(v)}" }
    }

    sealed interface Message {
        data class Location(val query: String) : Message
        data class OauthOpen(val url: String) : Message
        data class OpenLink(val url: String) : Message
    }

    /** Script da página de OAuth: o resultado que ela manda ao "opener" vem para o app como OAUTH_CALLBACK. */
    const val OAUTH_OPENER_SCRIPT = """
        window.opener = {
          postMessage: function (message) {
            window.$BRIDGE_NAME.postMessage(JSON.stringify({ type: 'OAUTH_CALLBACK', message: message }));
          }
        };
        true;
    """

    /** JS que entrega ao Connect o resultado do OAuth, como o SDK faz (fonte 'connector-oauth-login'). */
    fun deliverOauthResultScript(resultJson: String): String =
        """(function(){var m=$resultJson;var d=(m&&typeof m==='object')?Object.assign({},m):{result:m};""" +
            """d.source='connector-oauth-login';document.dispatchEvent(new MessageEvent('message',{data:d}));})();"""

    /** Resultado do OAuth (o objeto `message` de um OAUTH_CALLBACK), como JSON; nulo se não for um. */
    fun oauthCallbackResult(raw: String): String? = runCatching {
        val obj = Json.parseToJsonElement(raw).jsonObject
        if (obj["type"]?.jsonPrimitive?.content != "OAUTH_CALLBACK") return null
        obj["message"]?.toString()
    }.getOrNull()

    /** A página de OAuth voltou para a Pluggy: a autorização terminou e o Connect assume. */
    fun isOauthCallbackUrl(url: String): Boolean =
        Regex("""/connectors/\d+/oauth/callback\?""").containsMatchIn(url) || url.contains("/oauthCallback.html")

    /** Mesma regra do SDK: o item já passou do passo de login (pode fechar a tela de OAuth). */
    fun isAfterLoginStep(status: String?, executionStatus: String?): Boolean {
        val exec = executionStatus.orEmpty()
        val collecting = !exec.contains("LOGIN") && exec.endsWith("_IN_PROGRESS")
        return (status == "UPDATING" && collecting) || status in setOf("LOGIN_ERROR", "MERGING", "UPDATED", "OUTDATED")
    }

    /** Mensagem da página; nulo se não for JSON no formato esperado. */
    fun parseMessage(raw: String): Message? = runCatching {
        val obj = Json.parseToJsonElement(raw).jsonObject
        val type = obj["type"]?.jsonPrimitive?.content
        val message = obj["message"]?.jsonPrimitive?.content ?: return null
        when (type) {
            "LOCATION" -> Message.Location(message)
            "OAUTH_OPEN" -> message.takeIf { it.startsWith("https://") }?.let { Message.OauthOpen(it) }
            "LINK_OPEN" -> message.takeIf { it.startsWith("https://") }?.let { Message.OpenLink(it) }
            else -> null
        }
    }.getOrNull()

    sealed interface Event {
        /** Conexão criada (ou atualizada): o [itemId] é o que o app guarda. */
        data class Success(val itemId: String) : Event
        data class Error(val message: String) : Event
        data object Close : Event
        /** Eventos intermediários (OPEN, SUBMITTED_LOGIN, ITEM_RESPONSE...), com o status do item se houver. */
        data class Other(val name: String, val itemStatus: String? = null, val executionStatus: String? = null) : Event
    }

    /** Lê o último evento de um LOCATION. Devolve nulo se não houver evento novo (mesmo timestamp). */
    fun parseLocation(query: String, lastTimestamp: String?): Pair<Event, String?>? {
        val params = queryParams(query)
        val last = params["events"]?.split(',')?.lastOrNull { it.isNotBlank() }?.trim() ?: return null
        val timestamp = params["timestamp"]
        if (timestamp != null && timestamp == lastTimestamp) return null
        val event = when (last) {
            "SUCCESS" -> params["item_id"]?.takeIf { it.isNotBlank() }?.let { Event.Success(it) }
                ?: Event.Error("A Pluggy não devolveu o identificador da conexão.")
            "ERROR" -> Event.Error(params["error"].orEmpty())
            "CLOSE", "IN_BACKGROUND" -> Event.Close
            else -> Event.Other(last, params["item_status"], params["execution_status"])
        }
        return event to timestamp
    }

    internal fun queryParams(raw: String): Map<String, String> {
        val query = raw.substringAfter('?', raw).substringBefore('#')
        return query.split('&').mapNotNull { part ->
            if (part.isBlank()) return@mapNotNull null
            val key = decode(part.substringBefore('='))
            val value = decode(part.substringAfter('=', ""))
            key to value
        }.toMap()
    }

    private fun encode(v: String) = URLEncoder.encode(v, "UTF-8")
    private fun decode(v: String) = runCatching { URLDecoder.decode(v, "UTF-8") }.getOrDefault(v)
}
