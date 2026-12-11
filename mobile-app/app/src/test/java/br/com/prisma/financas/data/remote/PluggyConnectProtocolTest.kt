package br.com.prisma.financas.data.remote

import br.com.prisma.financas.data.remote.PluggyConnectProtocol.Event
import br.com.prisma.financas.data.remote.PluggyConnectProtocol.Message
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PluggyConnectProtocolTest {
    private val itemId = "11111111-2222-3333-4444-555555555555"

    @Test fun `url do widget leva o token codificado`() {
        val url = PluggyConnectProtocol.buildUrl("abc+/=")
        assertTrue(url.startsWith("https://connect.pluggy.ai/?connect_token=abc%2B%2F%3D&lang=pt&sdkVersion="))
    }

    @Test fun `mensagens da pagina`() {
        assertEquals(Message.Location("events=OPEN"), PluggyConnectProtocol.parseMessage("""{"type":"LOCATION","message":"events=OPEN"}"""))
        assertEquals(
            Message.OauthOpen("https://meu.pluggy.ai/oauth"),
            PluggyConnectProtocol.parseMessage("""{"type":"OAUTH_OPEN","message":"https://meu.pluggy.ai/oauth"}"""),
        )
        assertEquals(
            Message.OpenLink("https://pluggy.ai/termos"),
            PluggyConnectProtocol.parseMessage("""{"type":"LINK_OPEN","message":"https://pluggy.ai/termos"}"""),
        )
        // só https vai para o navegador; lixo é ignorado
        assertNull(PluggyConnectProtocol.parseMessage("""{"type":"LINK_OPEN","message":"javascript:alert(1)"}"""))
        assertNull(PluggyConnectProtocol.parseMessage("nao e json"))
        assertNull(PluggyConnectProtocol.parseMessage("""{"type":"OUTRO","message":"x"}"""))
    }

    @Test fun `sucesso devolve o itemId`() {
        val q = "?events=OPEN%2CSUBMITTED_LOGIN%2CSUCCESS&timestamp=10&item_id=$itemId&item_status=UPDATED&execution_status=SUCCESS"
        val (event, ts) = PluggyConnectProtocol.parseLocation(q, null)!!
        assertEquals(Event.Success(itemId), event)
        assertEquals("10", ts)
    }

    @Test fun `mesmo timestamp nao repete o evento`() {
        val q = "events=OPEN,SUCCESS&timestamp=10&item_id=$itemId"
        assertNull(PluggyConnectProtocol.parseLocation(q, "10"))
    }

    @Test fun `erro, fechar e eventos intermediarios`() {
        assertEquals(Event.Error("Senha inválida"), PluggyConnectProtocol.parseLocation("events=ERROR&error=Senha+inv%C3%A1lida", null)!!.first)
        assertEquals(Event.Close, PluggyConnectProtocol.parseLocation("events=OPEN,CLOSE&timestamp=2", null)!!.first)
        assertEquals(
            Event.Other("ITEM_RESPONSE", "UPDATING", "ACCOUNTS_IN_PROGRESS"),
            PluggyConnectProtocol.parseLocation("events=ITEM_RESPONSE&item_status=UPDATING&execution_status=ACCOUNTS_IN_PROGRESS", null)!!.first,
        )
        assertNull(PluggyConnectProtocol.parseLocation("timestamp=1", null))
        assertTrue(PluggyConnectProtocol.parseLocation("events=SUCCESS", null)!!.first is Event.Error)
    }

    @Test fun `oauth dentro do app`() {
        val result = PluggyConnectProtocol.oauthCallbackResult("""{"type":"OAUTH_CALLBACK","message":{"code":"x1"}}""")
        assertEquals("""{"code":"x1"}""", result)
        assertNull(PluggyConnectProtocol.oauthCallbackResult("""{"type":"LOCATION","message":"events=OPEN"}"""))
        assertTrue(PluggyConnectProtocol.isOauthCallbackUrl("https://api.pluggy.ai/connectors/200/oauth/callback?code=1"))
        assertTrue(!PluggyConnectProtocol.isOauthCallbackUrl("https://meu.pluggy.ai/login"))
        // fecha a tela de OAuth só depois do passo de login
        assertTrue(!PluggyConnectProtocol.isAfterLoginStep("UPDATING", "LOGIN_IN_PROGRESS"))
        assertTrue(!PluggyConnectProtocol.isAfterLoginStep("WAITING_USER_INPUT", null))
        assertTrue(PluggyConnectProtocol.isAfterLoginStep("UPDATING", "ACCOUNTS_IN_PROGRESS"))
        assertTrue(PluggyConnectProtocol.isAfterLoginStep("UPDATED", "SUCCESS"))
        val js = PluggyConnectProtocol.deliverOauthResultScript("""{"code":"x1"}""")
        assertTrue(js.contains("connector-oauth-login") && js.contains("""{"code":"x1"}"""))
    }

    @Test fun `aceita a URL inteira`() {
        val q = "https://connect.pluggy.ai/?events=SUCCESS&item_id=$itemId#x"
        assertEquals(Event.Success(itemId), PluggyConnectProtocol.parseLocation(q, null)!!.first)
    }
}
