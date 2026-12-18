package io.nekohasekai.sfa.obhod

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.net.URLEncoder

class ObhodV31Test {
    private fun findSingBoxBinary(): File? {
        val candidates = listOf(
            File("../desktop/vendor/linux/sing-box"),
            File("../../desktop/vendor/linux/sing-box"),
            File("/home/qvoste/Projects/hermes/Obhod/obhod-vps/desktop/vendor/linux/sing-box"),
        )
        return candidates.firstOrNull { it.isFile && it.canExecute() }
    }

    private fun assertSingBoxAccepts(configJson: String) {
        val bin = findSingBoxBinary() ?: return
        val tmp = File.createTempFile("obhod-android-test-", ".json")
        try {
            tmp.writeText(configJson, Charsets.UTF_8)
            val proc = ProcessBuilder(bin.absolutePath, "check", "-c", tmp.absolutePath)
                .redirectErrorStream(true)
                .start()
            val output = proc.inputStream.bufferedReader().readText()
            val rc = proc.waitFor()
            assertEquals("sing-box-lx rejected Android config:\n$output\nConfig:\n$configJson", 0, rc)
        } finally {
            tmp.delete()
        }
    }

    @Test
    fun parseClassicVlessTcpRealityAndCompile() {
        val raw = "vless://11111111-1111-1111-1111-111111111111@198.51.100.10:443" +
            "?encryption=none&flow=xtls-rprx-vision&security=reality&sni=www.microsoft.com" +
            "&fp=chrome&pbk=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA&sid=abcdef01&type=tcp#Hostkey-VLESS"
        val parsed = ObhodProtocolParser.parseInput(raw = raw, routeMode = VpnRouteMode.EXCEPT, rules = listOf("192.168.10.0/24"))
        assertEquals(1, parsed.size)
        val vpn = parsed.first().copy(enabled = true)
        assertEquals("VLESS", vpn.protocol)
        assertEquals("Hostkey-VLESS", vpn.name)

        val (_, outs) = ObhodProtocolParser.buildOutboundsForVpn(vpn, "vpn_main")
        assertEquals(1, outs.size)
        assertEquals("xtls-rprx-vision", outs[0].optString("flow"))
        assertFalse(outs[0].has("transport"))
        assertEquals("classical", outs[0].getJSONObject("tls").getJSONObject("reality").optString("key_share"))

        val cfg = ObhodMultiCompiler.buildConfig(listOf(vpn), ObhodSettings())
        val root = JSONObject(cfg)
        assertEquals("doh", root.getJSONObject("dns").getString("final"))
        assertSingBoxAccepts(cfg)
    }

    @Test
    fun parseVlessXhttpWithXmuxAndFm() {
        val extra = URLEncoder.encode(
            """{"xmux":{"cMaxReuseTimes":0,"maxConcurrency":"16-32","maxConnections":0,"hKeepAlivePeriod":0,"hMaxRequestTimes":"600-900","hMaxReusableSecs":"1800-3000"},"noGRPCHeader":true}""",
            "UTF-8",
        )
        val fm = URLEncoder.encode("""{"tcp":[{"type":"fragment"}]}""", "UTF-8")
        val raw = "vless://11111111-1111-1111-1111-111111111111@nl.example.com:443" +
            "?encryption=none&type=xhttp&path=%2Fxhttp&mode=auto&extra=$extra&security=reality" +
            "&sni=example.com&fp=firefox&pbk=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA" +
            "&sid=12345678&flow=xtls-rprx-vision&fm=$fm#NL-XHTTP"
        val parsed = ObhodProtocolParser.parseInput(raw = raw)
        assertEquals(1, parsed.size)
        val vpn = parsed.first()
        assertEquals("VLESS XHTTP", vpn.protocol)

        val (_, outs) = ObhodProtocolParser.buildOutboundsForVpn(vpn, "vpn_nl")
        val ob = outs.first()
        assertFalse("Vision flow must be omitted for XHTTP", ob.has("flow"))
        val tr = ob.getJSONObject("transport")
        assertEquals("xhttp", tr.getString("type"))
        assertEquals("auto", tr.getString("mode"))
        assertEquals("/xhttp", tr.getString("path"))
        assertTrue(tr.getBoolean("no_grpc_header"))
        val xmux = tr.getJSONObject("xmux")
        assertEquals("16-32", xmux.getString("max_concurrency"))
        assertEquals("600-900", xmux.getString("h_max_request_times"))
        assertFalse(xmux.has("max_connections"))
    }

    @Test
    fun compileMultiVpnWithSubscriptionAutoSelectAndKillSwitch() {
        val subUrl = "https://sub.example.test/abc"
        val classic = ObhodVpn(
            id = "main1",
            name = "Main-VPS",
            protocol = "VLESS",
            host = "198.51.100.10",
            port = 443,
            rawConfig = "vless://11111111-1111-1111-1111-111111111111@198.51.100.10:443?encryption=none&flow=xtls-rprx-vision&security=reality&sni=www.microsoft.com&fp=chrome&pbk=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA&sid=abcdef01&type=tcp#Main-VPS",
            enabled = true,
            routeMode = VpnRouteMode.EXCEPT,
            rules = listOf("192.168.10.0/24"),
        )
        val nodeXhttp = ObhodVpn(
            id = "sub1",
            name = "NL XHTTP",
            protocol = "VLESS XHTTP",
            host = "198.51.100.11",
            port = 443,
            rawConfig = "vless://11111111-1111-1111-1111-111111111111@198.51.100.11:443?type=xhttp&mode=auto&path=%2Fx&security=reality&sni=example.com&fp=firefox&pbk=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA&sid=1234#NL",
            subUrl = subUrl,
            groupName = "TestSub",
        )
        val nodeTcp = ObhodVpn(
            id = "sub2",
            name = "US TCP",
            protocol = "VLESS",
            host = "198.51.100.12",
            port = 443,
            rawConfig = "vless://11111111-1111-1111-1111-111111111111@198.51.100.12:443?type=tcp&flow=xtls-rprx-vision&security=reality&sni=example.com&fp=chrome&pbk=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA&sid=1234#US",
            subUrl = subUrl,
            groupName = "TestSub",
        )
        val autoNode = ObhodVpn(
            id = "auto1",
            name = "Авто выбор",
            protocol = "AUTO",
            host = "auto",
            port = 0,
            rawConfig = subUrl,
            enabled = true,
            routeMode = VpnRouteMode.ONLY,
            rules = listOf("claude.ai"),
            killSwitch = true,
            killSwitchScope = VpnKillSwitchScope.VPN_RULES,
            subUrl = subUrl,
            groupName = "TestSub",
            isAutoSelect = true,
        )

        val cfg = ObhodMultiCompiler.buildConfig(listOf(classic, autoNode, nodeXhttp, nodeTcp), ObhodSettings())
        val root = JSONObject(cfg)
        val outs = root.getJSONArray("outbounds")
        val types = (0 until outs.length()).map { outs.getJSONObject(it).getString("type") }
        assertTrue("Expected urltest outbound for Auto-Select", "urltest" in types)
        assertTrue("Expected vless outbounds", types.count { it == "vless" } == 3)
        assertSingBoxAccepts(cfg)
    }

    @Test
    fun subscriptionAndVpnJsonRoundTrip() {
        val sub = ObhodSubscription(
            url = "https://sub.example.test/t",
            name = "MySub",
            upload = 100L,
            download = 5000L,
            total = 100000L,
            expire = 1999999999L,
            updateIntervalHours = 3,
            supportUrl = "https://t.me/help",
            announceUrl = "https://cab.example.test/",
        )
        val restoredSub = ObhodSubscription.fromJson(sub.toJson())
        assertEquals(sub, restoredSub)

        val vpn = ObhodVpn(
            id = "auto_x",
            name = "Авто выбор",
            protocol = "AUTO",
            host = "auto",
            port = 0,
            rawConfig = sub.url,
            subUrl = sub.url,
            groupName = sub.name,
            isAutoSelect = true,
            killSwitch = true,
            killSwitchStrictWhenOff = true,
        )
        val restoredVpn = ObhodVpn.fromJson(vpn.toJson())
        assertEquals(vpn, restoredVpn)

        val grp = ObhodCustomGroup(
            id = "group:abc1234567",
            name = "Рабочие",
            autoSelect = true,
            updatedAt = 1797500000L,
        )
        assertEquals(grp, ObhodCustomGroup.fromJson(grp.toJson()))
    }

    @Test
    fun `custom group auto select compiles valid urltest config`() {
        val gid = "group:work123456"
        val n1 = ObhodProtocolParser.parseInput(
            "vless://11111111-1111-1111-1111-111111111111@198.51.100.31:443" +
                "?type=tcp&security=reality&sni=example.com&fp=chrome" +
                "&pbk=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA&sid=1234#Office-1",
        ).first().copy(subUrl = gid, groupName = "Офис")
        val n2 = ObhodProtocolParser.parseInput(
            "vless://11111111-1111-1111-1111-111111111111@198.51.100.32:443" +
                "?type=tcp&security=reality&sni=example.com&fp=chrome" +
                "&pbk=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA&sid=1234#Office-2",
        ).first().copy(subUrl = gid, groupName = "Офис")
        val auto = ObhodVpn(
            id = "auto_work",
            name = "Авто выбор",
            protocol = "AUTO",
            host = "auto",
            port = 0,
            rawConfig = gid,
            enabled = true,
            subUrl = gid,
            groupName = "Офис",
            isAutoSelect = true,
        )
        val json = ObhodMultiCompiler.buildConfig(listOf(auto, n1, n2), ObhodSettings())
        val obj = JSONObject(json)
        val outbounds = obj.getJSONArray("outbounds")
        var hasUrlTest = false
        for (i in 0 until outbounds.length()) {
            val o = outbounds.getJSONObject(i)
            if (o.optString("type") == "urltest") {
                hasUrlTest = true
                assertEquals(2, o.getJSONArray("outbounds").length())
            }
        }
        assertTrue("Expected urltest outbound for custom group", hasUrlTest)
        assertSingBoxAccepts(json)
    }
}
