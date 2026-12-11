package br.com.prisma.financas.assistant

import android.content.Context
import android.util.Log
import br.com.prisma.financas.BuildConfig
import br.com.prisma.financas.data.local.AppDatabase
import br.com.prisma.financas.data.prefs.SecureSettingsStore
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.toRequestBody
import javax.inject.Inject
import javax.inject.Singleton
import kotlin.coroutines.cancellation.CancellationException

/** Modo agentes: leva os dados do aparelho para os agentes do PC antes de perguntar. */
fun interface AgentDataSync {
    suspend fun syncIfNeeded()

    companion object {
        val NONE = AgentDataSync { }
    }
}

/**
 * Envia uma cópia do banco do app para a ponte (POST /v1/dados), que a converte para o formato do agente-sql.
 * Só envia quando os dados mudaram desde o último envio (sincronização nova ou categoria trocada à mão).
 * Os dados vão só para o servidor configurado no app (o PC), com o token do assistente.
 */
@Singleton
class AppDatabaseUploader @Inject constructor(
    @ApplicationContext private val context: Context,
    private val db: AppDatabase,
    private val api: AssistantApi,
    private val settings: SecureSettingsStore,
    private val config: AssistantConfig,
) : AgentDataSync {
    private val mutex = Mutex()
    private var sentVersion: String? = null

    override suspend fun syncIfNeeded() {
        if (!config.usesAgents || !config.isConfigured) return
        mutex.withLock {
            try {
                val version = dataVersion() ?: return // ainda sem dados sincronizados
                if (version == sentVersion) return
                api.enviarDados(snapshot().toRequestBody(SQLITE))
                sentVersion = version
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                // Sem envio, os agentes respondem com os dados que já têm; a pergunta segue.
                if (BuildConfig.DEBUG) Log.w("AgentDataSync", "não enviou os dados: ${e.javaClass.simpleName}")
            }
        }
    }

    private suspend fun dataVersion(): String? = withContext(Dispatchers.IO) {
        val lastSync = settings.lastSyncAt.first() ?: return@withContext null
        db.openHelper.readableDatabase
            .query("SELECT COUNT(*), COALESCE(MAX(updatedAtMillis), 0) FROM category_override")
            .use { c -> c.moveToFirst(); "$lastSync:${c.getLong(0)}:${c.getLong(1)}" }
    }

    /** Junta o WAL no arquivo principal e lê o banco inteiro (é pequeno: centenas de KB). */
    private suspend fun snapshot(): ByteArray = withContext(Dispatchers.IO) {
        db.openHelper.writableDatabase.query("PRAGMA wal_checkpoint(FULL)").use { it.moveToFirst() }
        context.getDatabasePath(AppDatabase.NAME).readBytes()
    }

    private companion object {
        val SQLITE = "application/x-sqlite3".toMediaType()
    }
}
