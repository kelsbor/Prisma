package br.com.prisma.financas.ui.credentials

import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.view.ViewGroup
import android.webkit.ConsoleMessage
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import br.com.prisma.financas.BuildConfig
import br.com.prisma.financas.data.remote.PluggyConnectProtocol
import br.com.prisma.financas.data.remote.PluggyConnectProtocol.Event
import br.com.prisma.financas.data.remote.PluggyConnectProtocol.Message

/**
 * Pluggy Connect em tela cheia: a pessoa escolhe o Meu Pluggy, faz login e autoriza, tudo dentro do app.
 * O login acontece nas páginas da Pluggy: o app nunca vê a senha.
 *
 * A autorização (OAuth) abre numa segunda WebView por cima do Connect, como o OauthInAppWebView do SDK
 * React Native: o resultado que a página manda ao `window.opener` volta para o Connect, que segue sozinho.
 * Ao terminar, [onSuccess] recebe o itemId da conexão criada.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun PluggyConnectDialog(
    connectToken: String,
    onSuccess: (itemId: String) -> Unit,
    onClose: (error: String?) -> Unit,
) {
    val currentOnSuccess by rememberUpdatedState(onSuccess)
    val currentOnClose by rememberUpdatedState(onClose)
    var loading by remember { mutableStateOf(true) }
    // Último erro mostrado pelo widget (ex.: senha errada): a pessoa pode tentar de novo dentro dele.
    var lastError by remember { mutableStateOf<String?>(null) }
    var lastTimestamp by remember { mutableStateOf<String?>(null) }
    var finished by remember { mutableStateOf(false) }
    // Tela de autorização por cima do Connect; "waiting" = a página voltou para a Pluggy e o Connect assume.
    var oauthUrl by remember { mutableStateOf<String?>(null) }
    var waitingPluggy by remember { mutableStateOf(false) }
    var connectView by remember { mutableStateOf<WebView?>(null) }

    fun closeOauth() {
        oauthUrl = null
        waitingPluggy = false
    }

    fun deliverToConnect(resultJson: String) {
        connectView?.evaluateJavascript(PluggyConnectProtocol.deliverOauthResultScript(resultJson), null)
    }

    /** A pessoa saiu da autorização sem concluir: avisa o Connect, como o SDK faz. */
    fun cancelOauth() {
        deliverToConnect("""{"error":"User navigated back from Oauth WebView"}""")
        closeOauth()
    }

    fun close() {
        if (!finished) {
            finished = true
            currentOnClose(null)
        }
    }

    fun handleConnect(raw: String, context: Context) {
        debugLog("connect: ${raw.take(300)}")
        if (finished) return
        when (val msg = PluggyConnectProtocol.parseMessage(raw)) {
            is Message.OauthOpen -> { waitingPluggy = false; oauthUrl = msg.url }
            is Message.OpenLink -> openExternal(context, msg.url)
            is Message.Location -> {
                val (event, ts) = PluggyConnectProtocol.parseLocation(msg.query, lastTimestamp) ?: return
                lastTimestamp = ts
                when (event) {
                    is Event.Success -> { closeOauth(); finished = true; currentOnSuccess(event.itemId) }
                    is Event.Error -> { closeOauth(); lastError = event.message.ifBlank { null } }
                    Event.Close -> { finished = true; currentOnClose(lastError) }
                    is Event.Other ->
                        if (oauthUrl != null && PluggyConnectProtocol.isAfterLoginStep(event.itemStatus, event.executionStatus)) {
                            closeOauth()
                        }
                }
            }
            null -> Unit
        }
    }

    fun handleOauth(raw: String) {
        debugLog("oauth: ${raw.take(300)}")
        val result = PluggyConnectProtocol.oauthCallbackResult(raw) ?: return
        deliverToConnect(result)
        closeOauth()
    }

    Dialog(
        onDismissRequest = { if (oauthUrl != null) cancelOauth() else close() },
        properties = DialogProperties(usePlatformDefaultWidth = false, dismissOnClickOutside = false),
    ) {
        val showOauth = oauthUrl != null && !waitingPluggy
        BackHandler(enabled = showOauth) { cancelOauth() }
        Surface(Modifier.fillMaxSize()) {
            Column(Modifier.fillMaxSize()) {
                TopAppBar(
                    title = { Text(if (showOauth) "Autorizar no Meu Pluggy" else "Conectar banco") },
                    navigationIcon = {
                        if (showOauth) {
                            IconButton(onClick = { cancelOauth() }) {
                                Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "Voltar ao Pluggy Connect")
                            }
                        } else {
                            IconButton(onClick = { close() }) { Icon(Icons.Outlined.Close, contentDescription = "Fechar") }
                        }
                    },
                )
                Box(Modifier.fillMaxSize()) {
                    // O Connect fica sempre montado (guarda o estado) e a autorização aparece por cima.
                    AndroidView(
                        modifier = Modifier.fillMaxSize(),
                        factory = { ctx ->
                            createConnectWebView(
                                context = ctx,
                                url = PluggyConnectProtocol.buildUrl(connectToken),
                                onMessage = { handleConnect(it, ctx) },
                                onLoaded = { loading = false },
                            ).also { connectView = it }
                        },
                        onRelease = { connectView = null; it.stopLoading(); it.destroy() },
                    )
                    val url = oauthUrl
                    if (url != null) {
                        // Fica montada também enquanto espera a Pluggy (escondida), para a página terminar o retorno.
                        Surface(if (showOauth) Modifier.fillMaxSize() else Modifier.size(1.dp)) {
                            AndroidView(
                                modifier = Modifier.fillMaxSize(),
                                factory = { ctx ->
                                    createOauthWebView(
                                        context = ctx,
                                        url = url,
                                        onMessage = ::handleOauth,
                                        onNavigate = { navigated ->
                                            waitingPluggy = PluggyConnectProtocol.isOauthCallbackUrl(navigated)
                                        },
                                    )
                                },
                                onRelease = { it.stopLoading(); it.destroy() },
                            )
                        }
                    }
                    if (loading || waitingPluggy) CircularProgressIndicator(Modifier.align(Alignment.Center))
                }
            }
        }
    }
}

/** Ponte JS → app: a página chama window.ReactNativeWebView.postMessage(json) numa thread do WebView. */
private class Bridge(private val onMessage: (String) -> Unit) {
    private val main = Handler(Looper.getMainLooper())

    @JavascriptInterface
    fun postMessage(data: String?) {
        if (data == null || data.length > MAX_MESSAGE_CHARS) return
        main.post { onMessage(data) }
    }

    companion object {
        const val MAX_MESSAGE_CHARS = 20_000
    }
}

@SuppressLint("SetJavaScriptEnabled", "JavascriptInterface")
private fun WebView.configure(onMessage: (String) -> Unit) {
    // MATCH_PARENT é obrigatório: com WRAP_CONTENT (padrão do AndroidView) o Chromium mede a página pelo conteúdo,
    // e o "html, body { height: 100% }" da Pluggy vira 0 px: a tela fica branca.
    layoutParams = ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
    settings.javaScriptEnabled = true
    settings.domStorageEnabled = true
    settings.allowFileAccess = false
    settings.allowContentAccess = false
    settings.setSupportMultipleWindows(false) // window.open vira navegação e cai no shouldOverrideUrlLoading
    addJavascriptInterface(Bridge(onMessage), PluggyConnectProtocol.BRIDGE_NAME)
    if (BuildConfig.DEBUG) {
        WebView.setWebContentsDebuggingEnabled(true) // chrome://inspect no PC
        webChromeClient = object : WebChromeClient() {
            override fun onConsoleMessage(m: ConsoleMessage): Boolean {
                debugLog("${m.messageLevel()} ${m.message().take(500)} (${m.sourceId().substringBefore('?')}:${m.lineNumber()})")
                return true
            }
        }
    }
}

private fun createConnectWebView(
    context: Context,
    url: String,
    onMessage: (String) -> Unit,
    onLoaded: () -> Unit,
): WebView = WebView(context).apply {
    configure(onMessage)
    webViewClient = object : WebViewClient() {
        // Só a página do Connect roda aqui (é ela que tem acesso à ponte). O OAuth vem por OAUTH_OPEN;
        // qualquer outra navegação vai para o navegador.
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            val target = request.url
            if (!request.isForMainFrame) return false
            if (target.scheme == "https" && target.host == CONNECT_HOST) return false
            openExternal(view.context, target.toString())
            return true
        }

        override fun onPageFinished(view: WebView, url: String?) = onLoaded()
    }
    loadUrl(url)
}

/**
 * Página de autorização (Meu Pluggy) dentro do app. Antes de qualquer script da página, `window.opener`
 * passa a mandar o resultado para o app. Mesmo sem esse retorno, o Connect consulta o status do item e
 * segue quando a autorização termina.
 */
private fun createOauthWebView(
    context: Context,
    url: String,
    onMessage: (String) -> Unit,
    onNavigate: (String) -> Unit,
): WebView = WebView(context).apply {
    configure(onMessage)
    val documentStart = WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)
    if (documentStart) {
        WebViewCompat.addDocumentStartJavaScript(this, PluggyConnectProtocol.OAUTH_OPENER_SCRIPT, setOf("*"))
    }
    webViewClient = object : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            val target = request.url
            return when (target.scheme) {
                "https", "http" -> false // o fluxo de autorização segue aqui dentro
                else -> { openExternal(view.context, target.toString(), anyScheme = true); true } // ex.: app do banco
            }
        }

        override fun onPageStarted(view: WebView, url: String?, favicon: Bitmap?) {
            onNavigate(url.orEmpty())
            if (!documentStart) view.evaluateJavascript(PluggyConnectProtocol.OAUTH_OPENER_SCRIPT, null)
        }

        override fun onPageFinished(view: WebView, url: String?) {
            if (!documentStart) view.evaluateJavascript(PluggyConnectProtocol.OAUTH_OPENER_SCRIPT, null)
        }
    }
    loadUrl(url)
}

private const val CONNECT_HOST = "connect.pluggy.ai"

private fun debugLog(message: String) {
    if (BuildConfig.DEBUG) Log.i("PluggyConnect", message.replace(Regex("""(connect_token|code|token)=[^&"\s]+"""), "$1=***"))
}

private fun openExternal(context: Context, url: String, anyScheme: Boolean = false) {
    val uri = Uri.parse(url)
    if (!anyScheme && uri.scheme != "https") return
    if (uri.scheme == "javascript" || uri.scheme == "file" || uri.scheme == "content") return
    try {
        context.startActivity(Intent(Intent.ACTION_VIEW, uri).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    } catch (_: ActivityNotFoundException) {
        // sem app para abrir: nada a fazer; o widget continua aberto
    }
}
