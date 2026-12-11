package br.com.prisma.financas.ui.components

import android.content.Context
import android.content.SharedPreferences
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Visibility
import androidx.compose.material.icons.outlined.VisibilityOff
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue

/**
 * Valores em reais escondidos ou à mostra (o "olho" das telas), para todas as telas ao mesmo tempo.
 * A escolha fica guardada: o app abre como a pessoa deixou da última vez (na primeira vez, escondido).
 */
object ValuesVisibility {
    const val MASK = "R$ ••••"
    private const val PREFS = "preferencias_tela"
    private const val KEY = "valores_escondidos"

    private var prefs: SharedPreferences? = null
    var hidden by mutableStateOf(true)
        private set

    fun init(context: Context) {
        prefs = context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        hidden = prefs?.getBoolean(KEY, true) ?: true
    }

    fun toggle() {
        hidden = !hidden
        prefs?.edit()?.putBoolean(KEY, hidden)?.apply()
    }
}

@Composable
fun ValuesVisibilityButton() {
    val hidden = ValuesVisibility.hidden
    IconButton(onClick = ValuesVisibility::toggle) {
        Icon(
            if (hidden) Icons.Outlined.VisibilityOff else Icons.Outlined.Visibility,
            contentDescription = if (hidden) "Mostrar valores" else "Esconder valores",
        )
    }
}
