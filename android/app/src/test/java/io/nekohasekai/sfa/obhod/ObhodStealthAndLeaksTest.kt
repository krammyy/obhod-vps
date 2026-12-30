package io.nekohasekai.sfa.obhod

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class ObhodStealthAndLeaksTest {
    private fun findSingBoxBinary(): File? {
        val candidates = listOf(
            File("../desktop/vendor/linux/sing-box"),
            File("../../desktop/vendor/linux/sing-box"),
        )
        return candidates.firstOrNull { it.isFile && it.canExecute() }
    }

    private fun assertSingBoxAccepts(configJson: String) {
        val bin = findSingBoxBinary() ?: return
        val tmp = File.createTempFile("obhod-android-stealth-", ".json")
        try {
            tmp.writeText(configJson, Charsets.UTF_8)
            val proc = ProcessBuilder(bin.absolutePath, "check", "-c", tmp.absolutePath)
                .redirectErrorStream(true)
                .start()
            val output = proc.inputStream.bufferedReader().readText()
            val rc = proc.waitFor()
            assertEquals("sing-box rejected Android config:\n$output\nConfig:\n$configJson", 0, rc)
        } finally {
            tmp.delete()
        }
    }

    private fun findAndroidSource(relativePath: String): File {
        val candidates = listOf(
            File("src/main/java/io/nekohasekai/sfa/$relativePath"),
            File("app/src/main/java/io/nekohasekai/sfa/$relativePath"),
        )
        return candidates.firstOrNull { it.isFile }
            ?: error("Source file not found: $relativePath")
    }

    private fun makeVlessVpn(
        id: String,
        host: String = "198.51.100.10",
        routeMode: VpnRouteMode = VpnRouteMode.ALL,
        rules: List<String> = emptyList(),
        appPackages: List<String> = emptyList(),
    ): ObhodVpn = ObhodVpn(
        id = id,
        name = "VPN-$id",
        protocol = "VLESS",
        host = host,
        port = 443,
        rawConfig = "vless://11111111-1111-1111-1111-111111111111@$host:443" +
            "?encryption=none&flow=xtls-rprx-vision&security=reality&sni=www.microsoft.com" +
            "&fp=chrome&pbk=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA&sid=abcdef01&type=tcp#VPN-$id",
        enabled = true,
        routeMode = routeMode,
        rules = rules,
        appPackages = appPackages,
    )

    private fun JSONArray.toList(): List<JSONObject> =
        (0 until length()).map { getJSONObject(it) }

    private fun JSONArray.toStringList(): List<String> =
        (0 until length()).map { getString(it) }

    // ------------------------------------------------------------------
    // 1. IPv6 address in TUN + IPv6 reject rule (ALL & EXCEPT)
    // ------------------------------------------------------------------
    @Test
    fun tunHasIpv6AndBlocksIpv6LeaksInAllMode() {
        val vpn = makeVlessVpn("all1", routeMode = VpnRouteMode.ALL)
        val cfg = ObhodMultiCompiler.buildConfig(listOf(vpn), ObhodSettings())
        val root = JSONObject(cfg)

        val addrs = root.getJSONArray("inbounds").getJSONObject(0).getJSONArray("address").toStringList()
        assertTrue("TUN address must contain 198.18.0.1/30", addrs.contains("198.18.0.1/30"))
        assertTrue("TUN address must contain fdfe:dcba:9876::1/126", addrs.contains("fdfe:dcba:9876::1/126"))

        val rules = root.getJSONObject("route").getJSONArray("rules").toList()
        val privIdx = rules.indexOfFirst { it.optBoolean("ip_is_private", false) }
        val v6Idx = rules.indexOfFirst { it.optInt("ip_version", -1) == 6 && it.optString("action") == "reject" }
        assertTrue("route.rules must contain {'ip_version': 6, 'action': 'reject'}", v6Idx >= 0)
        assertTrue("IPv6 reject rule must come after ip_is_private", v6Idx > privIdx)

        assertSingBoxAccepts(cfg)
    }

    @Test
    fun tunHasIpv6AndBlocksIpv6LeaksAfterExceptRules() {
        val vpn = makeVlessVpn(
            "exc1",
            routeMode = VpnRouteMode.EXCEPT,
            rules = listOf("sberbank.ru"),
            appPackages = listOf("ru.sberbankmobile"),
        )
        val cfg = ObhodMultiCompiler.buildConfig(listOf(vpn), ObhodSettings())
        val root = JSONObject(cfg)

        val addrs = root.getJSONArray("inbounds").getJSONObject(0).getJSONArray("address").toStringList()
        assertTrue(addrs.contains("198.18.0.1/30"))
        assertTrue(addrs.contains("fdfe:dcba:9876::1/126"))

        val rules = root.getJSONObject("route").getJSONArray("rules").toList()
        val directIdx = rules.indexOfLast {
            it.optString("outbound") == "direct" && (it.has("domain_suffix") || it.has("package_name"))
        }
        val v6Idx = rules.indexOfFirst { it.optInt("ip_version", -1) == 6 && it.optString("action") == "reject" }
        assertTrue("route.rules must contain {'ip_version': 6, 'action': 'reject'}", v6Idx >= 0)
        assertTrue("IPv6 reject rule must come after EXCEPT direct rules", v6Idx > directIdx)

        assertSingBoxAccepts(cfg)
    }

    // ------------------------------------------------------------------
    // 2. Full DNS routing for EXCEPT, ONLY, and domain_resolver on domain outbounds
    // ------------------------------------------------------------------
    @Test
    fun dnsRoutingInExceptModeAndDomainResolverOnServer() {
        val vpn = makeVlessVpn(
            "exc_dns",
            host = "nl.example.com",
            routeMode = VpnRouteMode.EXCEPT,
            rules = listOf("sberbank.ru"),
            appPackages = listOf("ru.sberbankmobile"),
        )
        val cfg = ObhodMultiCompiler.buildConfig(listOf(vpn), ObhodSettings())
        val root = JSONObject(cfg)

        val dns = root.getJSONObject("dns")
        assertEquals("doh", dns.getString("final"))
        assertEquals("doh", root.getJSONObject("route").getString("default_domain_resolver"))

        val dnsRules = dns.getJSONArray("rules").toList()
        assertTrue(
            "EXCEPT domain_suffix must use dns-local",
            dnsRules.any {
                it.optString("server") == "dns-local" &&
                    it.optJSONArray("domain_suffix")?.toStringList()?.contains("sberbank.ru") == true
            },
        )
        assertTrue(
            "EXCEPT package_name must use dns-local",
            dnsRules.any {
                it.optString("server") == "dns-local" &&
                    it.optJSONArray("package_name")?.toStringList()?.contains("ru.sberbankmobile") == true
            },
        )

        val outbounds = root.getJSONArray("outbounds").toList()
        val vpnOb = outbounds.first { it.optString("tag") == "vpn_exc_dns" }
        assertEquals("dns-local", vpnOb.optString("domain_resolver"))

        assertSingBoxAccepts(cfg)
    }

    @Test
    fun dnsRoutingInOnlyMode() {
        val vpn = makeVlessVpn(
            "only_dns",
            host = "nl.example.com",
            routeMode = VpnRouteMode.ONLY,
            rules = listOf("claude.ai"),
            appPackages = listOf("com.discord"),
        )
        val cfg = ObhodMultiCompiler.buildConfig(listOf(vpn), ObhodSettings())
        val root = JSONObject(cfg)

        val dns = root.getJSONObject("dns")
        assertEquals("dns-local", dns.getString("final"))
        assertEquals("dns-local", root.getJSONObject("route").getString("default_domain_resolver"))

        val dnsRules = dns.getJSONArray("rules").toList()
        assertTrue(
            "ONLY domain_suffix must use doh",
            dnsRules.any {
                it.optString("server") == "doh" &&
                    it.optJSONArray("domain_suffix")?.toStringList()?.contains("claude.ai") == true
            },
        )
        assertTrue(
            "ONLY package_name must use doh",
            dnsRules.any {
                it.optString("server") == "doh" &&
                    it.optJSONArray("package_name")?.toStringList()?.contains("com.discord") == true
            },
        )

        val outbounds = root.getJSONArray("outbounds").toList()
        val vpnOb = outbounds.first { it.optString("tag") == "vpn_only_dns" }
        assertEquals("dns-local", vpnOb.optString("domain_resolver"))

        assertSingBoxAccepts(cfg)
    }

    // ------------------------------------------------------------------
    // 3. Honest tun.exclude_package with ONLY priority
    // ------------------------------------------------------------------
    @Test
    fun tunExcludePackageHonorsExceptAndGivesPriorityToOnly() {
        val excVpn = makeVlessVpn(
            "exc_pkg",
            routeMode = VpnRouteMode.EXCEPT,
            appPackages = listOf("ru.sberbankmobile", "ru.rostel", "com.shared.app"),
        )
        val onlyVpn = makeVlessVpn(
            "only_pkg",
            routeMode = VpnRouteMode.ONLY,
            appPackages = listOf("com.discord", "com.shared.app"),
        )
        val cfg = ObhodMultiCompiler.buildConfig(listOf(excVpn, onlyVpn), ObhodSettings())
        val root = JSONObject(cfg)

        val tun = root.getJSONArray("inbounds").getJSONObject(0)
        val excluded = tun.getJSONArray("exclude_package").toStringList()
        assertTrue("ru.sberbankmobile must be excluded", excluded.contains("ru.sberbankmobile"))
        assertTrue("ru.rostel must be excluded", excluded.contains("ru.rostel"))
        assertFalse("com.discord (ONLY) must not be excluded", excluded.contains("com.discord"))
        assertFalse("com.shared.app (both EXCEPT and ONLY) must not be excluded", excluded.contains("com.shared.app"))

        assertSingBoxAccepts(cfg)
    }

    // ------------------------------------------------------------------
    // 4. No plaintext HTTP:80, neutral User-Agent, neutral VPN session name
    // ------------------------------------------------------------------
    @Test
    fun noPlaintextHttp80OrObhodUserAgentsOrSessionName() {
        val compilerSrc = findAndroidSource("obhod/ObhodMultiCompiler.kt").readText(Charsets.UTF_8)
        assertFalse("ObhodMultiCompiler.kt must not contain http://1.1.1.1", compilerSrc.contains("http://1.1.1.1"))
        assertFalse("ObhodMultiCompiler.kt must not use OBHOD/ User-Agent", compilerSrc.contains("OBHOD/"))
        assertFalse("ObhodMultiCompiler.kt must not probe port 80", Regex("""to\s+80\b|,\s*80\s*\)""").containsMatchIn(compilerSrc))

        val parserSrc = findAndroidSource("obhod/ObhodProtocolParser.kt").readText(Charsets.UTF_8)
        assertFalse("ObhodProtocolParser.kt must not use OBHOD/ User-Agent", parserSrc.contains("OBHOD/"))
        assertFalse("ObhodProtocolParser.kt must not use sing-box/ User-Agent", parserSrc.contains("sing-box/"))

        val updaterSrc = findAndroidSource("obhod/ObhodUpdater.kt").readText(Charsets.UTF_8)
        assertFalse("ObhodUpdater.kt must not use OBHOD-Android User-Agent", updaterSrc.contains("OBHOD-Android"))

        val vpnServiceSrc = findAndroidSource("bg/VPNService.kt").readText(Charsets.UTF_8)
        assertFalse("VPNService.kt must not call .setSession(\"OBHOD\")", vpnServiceSrc.contains(".setSession(\"OBHOD\")"))

        val rootAppSrc = findAndroidSource("compose/obhod/ObhodRootApp.kt").readText(Charsets.UTF_8)
        val guardPresent = rootAppSrc.contains("serviceStatus == Status.Started") ||
            rootAppSrc.contains("serviceStatus != Status.Started")
        assertTrue(
            "ObhodRootApp.kt must guard measureTunnelLatency/probeExitIp on Status.Started",
            guardPresent,
        )
    }

    @Test
    fun androidTelemetryVerifiesTlsHostnameClosesSocketsAndGuardsBothEffects() {
        val compilerSrc = findAndroidSource("obhod/ObhodMultiCompiler.kt").readText(Charsets.UTF_8)
        assertTrue(
            "ObhodMultiCompiler.kt must set endpointIdentificationAlgorithm",
            compilerSrc.contains("endpointIdentificationAlgorithm"),
        )
        assertTrue(
            "ObhodMultiCompiler.kt must verify hostname with getDefaultHostnameVerifier",
            compilerSrc.contains("getDefaultHostnameVerifier"),
        )
        assertTrue(
            "ObhodMultiCompiler.kt must close sslSock/rawSock in finally",
            compilerSrc.contains("finally") && compilerSrc.contains("sslSock") && compilerSrc.contains("rawSock"),
        )

        val rootAppSrc = findAndroidSource("compose/obhod/ObhodRootApp.kt").readText(Charsets.UTF_8)
        val probeEffectMatches = Regex("""LaunchedEffect[\s\S]{0,600}probeExitIp""").findAll(rootAppSrc).toList()
        val latencyEffectMatches = Regex("""LaunchedEffect[\s\S]{0,600}measureTunnelLatency""").findAll(rootAppSrc).toList()
        assertTrue("Expected LaunchedEffect calling probeExitIp", probeEffectMatches.isNotEmpty())
        assertTrue("Expected LaunchedEffect calling measureTunnelLatency", latencyEffectMatches.isNotEmpty())
        assertTrue(
            "probeExitIp LaunchedEffect must guard on Status.Started",
            probeEffectMatches.all { it.value.contains("Status.Started") },
        )
        assertTrue(
            "measureTunnelLatency LaunchedEffect must guard on Status.Started",
            latencyEffectMatches.all { it.value.contains("Status.Started") },
        )
        assertTrue(
            "ObhodRootApp.kt must clear exitIp and exitLoc when Status.Stopped",
            rootAppSrc.contains("Status.Stopped") &&
                (rootAppSrc.contains("exitIp = \"\"") || rootAppSrc.contains("exitIp = null")) &&
                (rootAppSrc.contains("exitLoc = \"\"") || rootAppSrc.contains("exitLoc = null")),
        )
    }
}
