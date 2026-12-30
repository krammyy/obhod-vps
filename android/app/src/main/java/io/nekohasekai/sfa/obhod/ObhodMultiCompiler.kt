package io.nekohasekai.sfa.obhod

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.os.Build
import android.util.AtomicFile
import io.nekohasekai.libbox.Libbox
import io.nekohasekai.sfa.database.Profile
import io.nekohasekai.sfa.database.ProfileManager
import io.nekohasekai.sfa.database.Settings
import io.nekohasekai.sfa.database.TypedProfile
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.InetSocketAddress
import java.net.Socket
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SNIHostName
import javax.net.ssl.SSLPeerUnverifiedException
import javax.net.ssl.SSLSocket
import javax.net.ssl.SSLSocketFactory

/**
 * Compiles all enabled ObhodVpn items into a single validated sing-box JSON config
 * with multi-VPN priority routing (ONLY -> private -> EXCEPT -> ALL), per-app Android
 * package_name rules, and automatic failover via urltest groups when a backup VPN is set.
 */
object ObhodMultiCompiler {
    private const val MANAGED_FILE_NAME = "obhod-v3-active.json"
    private const val MANAGED_PROFILE_NAME = "OBHOD v3 Active"
    private const val NEUTRAL_USER_AGENT =
        "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"

    private val ipv4CidrRegex = Regex("""^\d{1,3}(\.\d{1,3}){3}(/\d{1,2})?$""")

    fun buildConfig(vpns: List<ObhodVpn>, settings: ObhodSettings): String {
        val enabledVpns = vpns.filter { it.enabled }
        val strictLockedVpns = vpns.filter { !it.enabled && it.killSwitch && it.killSwitchStrictWhenOff }
        require(enabledVpns.isNotEmpty() || strictLockedVpns.isNotEmpty()) { "Нет включённых VPN" }

        val byId = vpns.associateBy { it.id }
        val outbounds = JSONArray()
        val addedTags = mutableSetOf<String>()
        val vpnTagMap = mutableMapOf<String, String>() // vpn.id -> effective outbound tag (primary or failover group)

        fun ensureOutbound(vpn: ObhodVpn): String {
            val baseTag = "vpn_${vpn.id}"
            if (!addedTags.contains(baseTag)) {
                if (vpn.isAutoSelect && vpn.subUrl.isNotBlank()) {
                    val siblings = vpns.filter { !it.isAutoSelect && it.subUrl == vpn.subUrl }
                    val memberTags = mutableListOf<String>()
                    siblings.forEach { sib ->
                        runCatching {
                            val sibTag = ensureOutbound(sib)
                            memberTags.add(sibTag)
                        }
                    }
                    require(memberTags.isNotEmpty()) { "В группе подписки нет доступных серверов" }
                    if (addedTags.add(baseTag)) {
                        outbounds.put(
                            JSONObject().apply {
                                put("type", "urltest")
                                put("tag", baseTag)
                                put("outbounds", JSONArray(memberTags))
                                put("url", "https://www.gstatic.com/generate_204")
                                put("interval", "3m")
                                put("tolerance", 50)
                                put("idle_timeout", "10m")
                                put("interrupt_exist_connections", false)
                            },
                        )
                    }
                } else {
                    val (_, outs) = ObhodProtocolParser.buildOutboundsForVpn(vpn, baseTag)
                    outs.forEach { out ->
                        val t = out.optString("tag")
                        if (addedTags.add(t)) outbounds.put(out)
                    }
                }
            }
            return baseTag
        }

        // Build outbounds + failover urltest groups for each enabled VPN
        for (vpn in enabledVpns) {
            val primaryTag = ensureOutbound(vpn)
            val backup = vpn.backupId.takeIf { it.isNotBlank() && it != vpn.id }?.let { byId[it] }
            if (backup != null) {
                val backupTag = ensureOutbound(backup)
                val groupTag = "grp_${vpn.id}"
                if (addedTags.add(groupTag)) {
                    outbounds.put(
                        JSONObject().apply {
                            put("type", "urltest")
                            put("tag", groupTag)
                            put("outbounds", JSONArray(listOf(primaryTag, backupTag)))
                            put("url", "https://1.1.1.1/cdn-cgi/trace")
                            put("interval", if (settings.autoReturn) "1m" else "3m")
                            put("tolerance", if (settings.autoReturn) 50 else 250)
                            put("idle_timeout", "5m")
                            put("interrupt_exist_connections", false)
                        },
                    )
                }
                vpnTagMap[vpn.id] = groupTag
            } else {
                vpnTagMap[vpn.id] = primaryTag
            }
        }

        // Direct outbound
        outbounds.put(
            JSONObject().apply {
                put("type", "direct")
                put("tag", "direct")
            },
        )

        // Determine final outbound (ALL -> EXCEPT -> first enabled)
        val allVpn = enabledVpns.firstOrNull { it.routeMode == VpnRouteMode.ALL }
        val exceptVpns = enabledVpns.filter { it.routeMode == VpnRouteMode.EXCEPT }
        val onlyVpns = enabledVpns.filter { it.routeMode == VpnRouteMode.ONLY }

        val finalTag =
            when {
                allVpn != null -> vpnTagMap.getValue(allVpn.id)
                exceptVpns.isNotEmpty() -> vpnTagMap.getValue(exceptVpns.first().id)
                else -> "direct"
            }

        // DNS detour uses an active proxy outbound when available, else local
        val dnsDetour =
            when {
                finalTag != "direct" -> finalTag
                enabledVpns.isNotEmpty() -> vpnTagMap.getValue(enabledVpns.first().id)
                else -> "direct"
            }

        val dnsServerIp = settings.dnsServer.trim().ifBlank { "1.1.1.1" }
        val dnsRules = JSONArray().apply {
            for (vpn in onlyVpns) {
                appendDnsRules(this, vpn.rules, vpn.appPackages, serverTag = "doh")
            }
            for (vpn in exceptVpns) {
                appendDnsRules(this, vpn.rules, vpn.appPackages, serverTag = "dns-local")
            }
        }
        val dns = JSONObject().apply {
            put(
                "servers",
                JSONArray().apply {
                    put(
                        JSONObject().apply {
                            put("type", "https")
                            put("tag", "doh")
                            put("server", dnsServerIp)
                            put("path", "/dns-query")
                            if (dnsDetour != "direct") put("detour", dnsDetour)
                            if (!ipv4CidrRegex.matches(dnsServerIp)) put("domain_resolver", "dns-local")
                        },
                    )
                    put(
                        JSONObject().apply {
                            put("type", "local")
                            put("tag", "dns-local")
                        },
                    )
                },
            )
            if (dnsRules.length() > 0) {
                put("rules", dnsRules)
            }
            put("final", if (finalTag != "direct") "doh" else "dns-local")
            put("strategy", "ipv4_only")
            put("independent_cache", true)
        }

        // Collect all explicitly routed private CIDRs from ONLY rules (enabled + strict-locked)
        val explicitCidrs = mutableSetOf<String>()
        (onlyVpns + strictLockedVpns.filter { it.routeMode == VpnRouteMode.ONLY }).forEach { vpn ->
            vpn.rules.forEach { entry ->
                if (ipv4CidrRegex.matches(entry.trim())) {
                    explicitCidrs.add(if (entry.contains("/")) entry.trim() else "${entry.trim()}/32")
                }
            }
        }

        val defaultPrivateExcludes = mutableListOf("192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12")
        if (explicitCidrs.any { it.startsWith("10.") }) defaultPrivateExcludes.remove("10.0.0.0/8")
        if (explicitCidrs.any { it.startsWith("172.") }) defaultPrivateExcludes.remove("172.16.0.0/12")
        if (explicitCidrs.any { it.startsWith("192.168.") }) defaultPrivateExcludes.remove("192.168.0.0/16")

        val anyStrictAllKs =
            (enabledVpns + strictLockedVpns).any { it.killSwitch && it.killSwitchScope == VpnKillSwitchScope.ALL }

        val onlyPackages = onlyVpns
            .flatMap { it.appPackages }
            .map { it.trim() }
            .filter { it.isNotEmpty() }
            .toSet()
        val excludedPackages = exceptVpns
            .flatMap { it.appPackages }
            .map { it.trim() }
            .filter { it.isNotEmpty() && it !in onlyPackages }
            .distinct()

        val inbounds = JSONArray().apply {
            put(
                JSONObject().apply {
                    put("type", "tun")
                    put("tag", "tun-in")
                    put("address", JSONArray(listOf("198.18.0.1/30", "fdfe:dcba:9876::1/126")))
                    put("mtu", settings.mtu.coerceIn(1200, 1500))
                    put("auto_route", true)
                    put("strict_route", anyStrictAllKs)
                    put("stack", "system")
                    if (defaultPrivateExcludes.isNotEmpty()) {
                        put("route_exclude_address", JSONArray(defaultPrivateExcludes))
                    }
                    if (excludedPackages.isNotEmpty()) {
                        put("exclude_package", JSONArray(excludedPackages))
                    }
                },
            )
        }

        val rejectAllDefault = strictLockedVpns.any {
            it.killSwitchScope == VpnKillSwitchScope.ALL ||
                (it.killSwitchScope == VpnKillSwitchScope.VPN_RULES && it.routeMode != VpnRouteMode.ONLY)
        }

        val routeRules = JSONArray().apply {
            // 1. Hijack DNS before sniff (prevents DNS leaks)
            put(
                JSONObject().apply {
                    put("port", 53)
                    put("action", "hijack-dns")
                },
            )
            put(
                JSONObject().apply {
                    put("action", "sniff")
                    put("timeout", "300ms")
                },
            )
            put(
                JSONObject().apply {
                    put("protocol", "dns")
                    put("action", "hijack-dns")
                },
            )

            // 2. Priority 1: Enabled ONLY VPNs (domains, CIDRs, Android apps) BEFORE ip_is_private
            for (vpn in onlyVpns) {
                val targetTag = vpnTagMap.getValue(vpn.id)
                appendRules(this, vpn.rules, vpn.appPackages, outboundTag = targetTag)
            }

            // 2b. Per-VPN Kill Switch (strict when off): reject traffic of disabled ONLY VPNs
            for (vpn in strictLockedVpns) {
                if (vpn.killSwitchScope == VpnKillSwitchScope.VPN_RULES && vpn.routeMode == VpnRouteMode.ONLY) {
                    appendRules(this, vpn.rules, vpn.appPackages, rejectAction = true)
                }
            }

            // 3. Local private networks go direct
            put(
                JSONObject().apply {
                    put("ip_is_private", true)
                    put("outbound", "direct")
                },
            )

            // 4. Priority 2: EXCEPT VPNs (excluded items go direct; rest goes to final/except outbound)
            for (vpn in exceptVpns) {
                appendRules(this, vpn.rules, vpn.appPackages, outboundTag = "direct")
            }
            for (vpn in strictLockedVpns) {
                if (vpn.killSwitchScope == VpnKillSwitchScope.VPN_RULES && vpn.routeMode == VpnRouteMode.EXCEPT) {
                    appendRules(this, vpn.rules, vpn.appPackages, outboundTag = "direct")
                }
            }

            // 4b. Block IPv6 leaks when default route is a VPN (ALL or EXCEPT)
            if (finalTag != "direct") {
                put(
                    JSONObject().apply {
                        put("ip_version", 6)
                        put("action", "reject")
                    },
                )
            }

            // 5. Fallback reject when a strict-locked VPN blocks all non-LAN traffic
            if (rejectAllDefault && finalTag == "direct") {
                put(
                    JSONObject().apply {
                        put("action", "reject")
                    },
                )
            }
        }

        val root = JSONObject().apply {
            put(
                "log",
                JSONObject().apply {
                    put("level", if (settings.diagnosticMode) "debug" else "info")
                    put("timestamp", true)
                },
            )
            put("dns", dns)
            put("inbounds", inbounds)
            put("outbounds", outbounds)
            put(
                "route",
                JSONObject().apply {
                    put("auto_detect_interface", true)
                    put("default_domain_resolver", if (finalTag != "direct") "doh" else "dns-local")
                    put("rules", routeRules)
                    put("final", finalTag)
                },
            )
        }
        return root.toString(2)
    }

    private fun appendDnsRules(
        target: JSONArray,
        entries: List<String>,
        appPackages: List<String>,
        serverTag: String,
    ) {
        val domains = mutableListOf<String>()
        for (raw in entries) {
            val item = raw.trim().lowercase()
            if (item.isEmpty()) continue
            if (!ipv4CidrRegex.matches(item) && !item.contains(':')) {
                domains.add(item.removePrefix("*."))
            }
        }
        val distinctDomains = domains.distinct()
        if (distinctDomains.isNotEmpty()) {
            target.put(
                JSONObject().apply {
                    put("domain_suffix", JSONArray(distinctDomains))
                    put("server", serverTag)
                },
            )
        }
        val pkgs = appPackages.map { it.trim() }.filter { it.isNotEmpty() }.distinct()
        if (pkgs.isNotEmpty()) {
            target.put(
                JSONObject().apply {
                    put("package_name", JSONArray(pkgs))
                    put("server", serverTag)
                },
            )
        }
    }

    private fun appendRules(
        target: JSONArray,
        entries: List<String>,
        appPackages: List<String>,
        outboundTag: String? = null,
        rejectAction: Boolean = false,
    ) {
        val domains = mutableListOf<String>()
        val cidrs = mutableListOf<String>()
        for (raw in entries) {
            val item = raw.trim().lowercase()
            if (item.isEmpty()) continue
            if (ipv4CidrRegex.matches(item)) {
                cidrs.add(if (item.contains("/")) item else "$item/32")
            } else {
                domains.add(item.removePrefix("*."))
            }
        }
        fun attachAction(obj: JSONObject) {
            if (rejectAction) {
                obj.put("action", "reject")
            } else if (outboundTag != null) {
                obj.put("outbound", outboundTag)
            }
        }
        if (domains.isNotEmpty()) {
            target.put(
                JSONObject().apply {
                    put("domain_suffix", JSONArray(domains))
                    attachAction(this)
                },
            )
        }
        if (cidrs.isNotEmpty()) {
            target.put(
                JSONObject().apply {
                    put("ip_cidr", JSONArray(cidrs))
                    attachAction(this)
                },
            )
        }
        val pkgs = appPackages.map { it.trim() }.filter { it.isNotEmpty() }.distinct()
        if (pkgs.isNotEmpty()) {
            target.put(
                JSONObject().apply {
                    put("package_name", JSONArray(pkgs))
                    attachAction(this)
                },
            )
        }
    }

    /**
     * Compiles, validates with Libbox, writes to managed config file, and selects it in ProfileManager.
     */
    suspend fun compileAndActivate(context: Context, vpns: List<ObhodVpn>, settings: ObhodSettings): Profile =
        withContext(Dispatchers.IO) {
            val configJson = buildConfig(vpns, settings)
            Libbox.checkConfig(configJson)

            val configDir = File(context.filesDir, "configs").also { it.mkdirs() }
            val configFile = File(configDir, MANAGED_FILE_NAME)
            val atomic = AtomicFile(configFile)
            val stream = atomic.startWrite()
            try {
                stream.write(configJson.toByteArray(Charsets.UTF_8))
                atomic.finishWrite(stream)
            } catch (e: Exception) {
                atomic.failWrite(stream)
                throw e
            }

            val existing = ProfileManager.list().firstOrNull {
                it.typed.type == TypedProfile.Type.Local && File(it.typed.path).name == MANAGED_FILE_NAME
            }
            val profile =
                if (existing != null) {
                    existing.name = MANAGED_PROFILE_NAME
                    ProfileManager.update(existing)
                    existing
                } else {
                    ProfileManager.create(
                        Profile(
                            name = MANAGED_PROFILE_NAME,
                            typed = TypedProfile().apply {
                                type = TypedProfile.Type.Local
                                path = configFile.absolutePath
                            },
                        ),
                    )
                }
            Settings.selectedProfile = profile.id
            profile
        }

    private fun findPhysicalNetwork(context: Context?): Network? {
        if (context == null) return null
        return runCatching {
            val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
                ?: return@runCatching null
            @Suppress("DEPRECATION")
            cm.allNetworks.firstOrNull { net ->
                val caps = cm.getNetworkCapabilities(net) ?: return@firstOrNull false
                !caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN) &&
                    caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
            }
        }.getOrNull()
    }

    private val probeLock = Any()
    private var probeSocket: Socket? = null
    private var probeEndpointIdx = 0

    private val probeEndpoints = listOf(
        Triple("1.1.1.1", 443, "cp.cloudflare.com"),
        Triple("1.0.0.1", 443, "cp.cloudflare.com"),
    )

    fun resetTunnelProbe() {
        synchronized(probeLock) {
            runCatching { probeSocket?.close() }
            probeSocket = null
        }
    }

    private fun readHttpHeaders(sock: Socket): String? {
        val inp = sock.getInputStream()
        val buf = ByteArray(1024)
        val sb = StringBuilder(256)
        while (sb.length < 4096) {
            val n = inp.read(buf)
            if (n <= 0) return null
            sb.append(String(buf, 0, n, Charsets.US_ASCII))
            if (sb.contains("\r\n\r\n")) break
        }
        val text = sb.toString()
        return if (text.startsWith("HTTP/")) text else null
    }

    private fun sendKeepAliveHead(sock: Socket, hostHeader: String): Int? {
        val req = "HEAD /generate_204 HTTP/1.1\r\nHost: $hostHeader\r\nConnection: keep-alive\r\n\r\n"
            .toByteArray(Charsets.US_ASCII)
        val start = System.nanoTime()
        val out = sock.getOutputStream()
        out.write(req)
        out.flush()
        val resp = readHttpHeaders(sock) ?: return null
        val ms = ((System.nanoTime() - start) / 1_000_000L).toInt().coerceAtLeast(1)
        if (resp.contains("Connection: close", ignoreCase = true)) {
            runCatching { sock.close() }
            synchronized(probeLock) {
                if (probeSocket === sock) probeSocket = null
            }
        }
        return ms
    }

    /**
     * Objective 1-RTT end-to-end latency probe over a persistent HTTP/1.1 Keep-Alive
     * connection through the active VPN (or direct). Avoids both fake 10ms local TUN
     * SYN-ACK and inflated 3-RTT cold VLESS/TLS handshakes on every tick.
     */
    suspend fun measureTunnelLatency(timeoutMs: Int = 2500): Int? =
        withContext(Dispatchers.IO) {
            // Fast path: reuse already-open Keep-Alive socket (pure 1-RTT)
            val existing = synchronized(probeLock) { probeSocket }
            if (existing != null && !existing.isClosed && existing.isConnected) {
                val (_, _, hostHeader) = probeEndpoints[probeEndpointIdx % probeEndpoints.size]
                val ms = runCatching {
                    existing.soTimeout = timeoutMs
                    sendKeepAliveHead(existing, hostHeader)
                }.getOrNull()
                if (ms != null) return@withContext ms
                resetTunnelProbe()
            }

            // Cold connect: establish socket + 1 warmup HEAD so the timed sample is pure 1-RTT
            for (offset in probeEndpoints.indices) {
                val idx = (probeEndpointIdx + offset) % probeEndpoints.size
                val (ip, port, hostHeader) = probeEndpoints[idx]
                val ms = runCatching {
                    var rawSock: Socket? = null
                    var sslSock: SSLSocket? = null
                    var kept = false
                    try {
                        rawSock = Socket().apply {
                            tcpNoDelay = true
                            soTimeout = timeoutMs
                            connect(InetSocketAddress(ip, port), timeoutMs)
                        }
                        val sslFactory = SSLSocketFactory.getDefault() as SSLSocketFactory
                        val sock = sslFactory.createSocket(rawSock, hostHeader, port, true) as SSLSocket
                        sslSock = sock
                        sock.tcpNoDelay = true
                        sock.soTimeout = timeoutMs
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
                            val sslParams = sock.sslParameters
                            sslParams.serverNames = listOf(SNIHostName(hostHeader))
                            sslParams.endpointIdentificationAlgorithm = "HTTPS"
                            sock.sslParameters = sslParams
                        }
                        sock.startHandshake()
                        if (!HttpsURLConnection.getDefaultHostnameVerifier().verify(hostHeader, sock.session)) {
                            throw SSLPeerUnverifiedException("Hostname verification failed for $hostHeader")
                        }
                        // Warmup request absorbs TCP + TLS + VLESS Reality handshake
                        val warm = sendKeepAliveHead(sock, hostHeader)
                        if (warm == null || sock.isClosed) {
                            return@runCatching null
                        }
                        // Timed steady-state 1-RTT request over the open tunnel
                        val steady = sendKeepAliveHead(sock, hostHeader)
                        if (steady != null && !sock.isClosed) {
                            synchronized(probeLock) {
                                runCatching { probeSocket?.close() }
                                probeSocket = sock
                                probeEndpointIdx = idx
                                kept = true
                            }
                            steady
                        } else {
                            warm
                        }
                    } finally {
                        if (!kept) {
                            runCatching { sslSock?.close() }
                            runCatching { rawSock?.close() }
                        }
                    }
                }.getOrNull()
                if (ms != null) return@withContext ms
            }
            null
        }

    /**
     * True TCP RTT to a VPN server endpoint. Uses the underlying physical network
     * when available so active TUN doesn't fake a local 10ms SYN-ACK.
     */
    suspend fun measureTcpPing(
        host: String,
        port: Int,
        timeoutMs: Int = 2500,
        context: Context? = null,
    ): Int? =
        withContext(Dispatchers.IO) {
            if (host.isBlank() || port <= 0) return@withContext null
            val physNet = findPhysicalNetwork(context)
            runCatching {
                val start = System.nanoTime()
                val sock = physNet?.socketFactory?.createSocket() ?: Socket()
                sock.use { s ->
                    s.connect(InetSocketAddress(host, port), timeoutMs)
                }
                ((System.nanoTime() - start) / 1_000_000L).toInt().coerceAtLeast(1)
            }.getOrNull()
        }

    suspend fun pingAll(vpns: List<ObhodVpn>, context: Context? = null): Map<String, Int?> =
        coroutineScope {
            val direct = vpns.filterNot { it.isAutoSelect }.map { vpn ->
                async(Dispatchers.IO) {
                    vpn.id to measureTcpPing(vpn.host, vpn.port, context = context)
                }
            }.awaitAll().toMap().toMutableMap()
            vpns.filter { it.isAutoSelect && it.subUrl.isNotBlank() }.forEach { autoVpn ->
                val best = vpns
                    .filter { !it.isAutoSelect && it.subUrl == autoVpn.subUrl }
                    .mapNotNull { direct[it.id] }
                    .minOrNull()
                direct[autoVpn.id] = best
            }
            direct
        }

    suspend fun probeExitIp(timeoutMs: Int = 2500): Pair<String?, String?> =
        withContext(Dispatchers.IO) {
            val urls = listOf("https://1.1.1.1/cdn-cgi/trace", "https://1.0.0.1/cdn-cgi/trace")
            for (u in urls) {
                val res = runCatching {
                    val conn = (java.net.URL(u).openConnection() as java.net.HttpURLConnection).apply {
                        connectTimeout = timeoutMs
                        readTimeout = timeoutMs
                        requestMethod = "GET"
                        setRequestProperty("User-Agent", NEUTRAL_USER_AGENT)
                    }
                    try {
                        val body = conn.inputStream.bufferedReader().use { it.readText() }
                        var ip: String? = null
                        var loc: String? = null
                        body.lineSequence().forEach { line ->
                            when {
                                line.startsWith("ip=") -> ip = line.removePrefix("ip=").trim().ifBlank { null }
                                line.startsWith("loc=") -> loc = line.removePrefix("loc=").trim().uppercase().ifBlank { null }
                            }
                        }
                        if (ip != null) ip to loc else null
                    } finally {
                        conn.disconnect()
                    }
                }.getOrNull()
                if (res != null) return@withContext res
            }
            null to null
        }
}
