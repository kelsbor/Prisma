package br.com.prisma.financas.data.remote

import br.com.prisma.financas.BuildConfig

/**
 * Aplicação Pluggy que vem dentro do app (pluggy.clientId / pluggy.clientSecret no local.properties).
 * Quando preenchida, a pessoa não digita credenciais: só faz login no widget do Meu Pluggy.
 * Atenção: o segredo fica dentro do APK (dá para extrair). Serve para demonstração e uso pessoal.
 */
data class EmbeddedPluggyApp(val clientId: String, val clientSecret: String) {
    val isConfigured: Boolean get() = clientId.isNotBlank() && clientSecret.isNotBlank()

    override fun toString(): String = "EmbeddedPluggyApp(configurada=$isConfigured, ***)"

    companion object {
        val fromBuildConfig: EmbeddedPluggyApp
            get() = EmbeddedPluggyApp(BuildConfig.PLUGGY_CLIENT_ID.trim(), BuildConfig.PLUGGY_CLIENT_SECRET.trim())
    }
}
