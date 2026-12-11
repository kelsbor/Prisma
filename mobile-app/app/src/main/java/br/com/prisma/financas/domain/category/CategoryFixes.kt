package br.com.prisma.financas.domain.category

/**
 * Correções pontuais da categoria da Pluggy, aplicadas ao gravar a transação (vale para as telas, o assistente e
 * os agentes, que leem o mesmo banco). A mesma regra existe no agente-sql (gerar_banco.py).
 *
 * Posto de combustível pago por PIX: a Pluggy às vezes categoriza pelo CNAE de "comércio" e o gasto cai em
 * Supermercado. Ex.: "PIX ENVIADO COLUMBUS COMERCIO DE COMB" vinha como Groceries.
 */
object CategoryFixes {
    const val GAS_STATION_ID = "19050001"
    const val GAS_STATION_NAME = "Gas stations"

    private val FUEL = Regex("""\bCOMB(USTIVE(IS|L))?\b|\bAUTO\s*POSTO\b|\bPOSTO\s+DE\s+(GASOLINA|COMBUST)""", RegexOption.IGNORE_CASE)

    /** (id, nome) da categoria corrigida, ou os mesmos valores se nenhuma regra se aplica. */
    fun fix(categoryId: String?, categoryName: String?, type: String, vararg texts: String?): Pair<String?, String?> {
        if (!type.equals("DEBIT", ignoreCase = true)) return categoryId to categoryName
        if (categoryId?.startsWith("1905") == true) return categoryId to categoryName
        if (texts.none { it != null && FUEL.containsMatchIn(it) }) return categoryId to categoryName
        return GAS_STATION_ID to GAS_STATION_NAME
    }
}
