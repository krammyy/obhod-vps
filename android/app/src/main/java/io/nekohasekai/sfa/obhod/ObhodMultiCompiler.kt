package io.nekohasekai.sfa.obhod

import android.content.Context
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

/**
 * Compiles all enabled ObhodVpn items into a single validated sing-box JSON config
 * with multi-VPN priority routing (ONLY -> private -> EXCEPT -> ALL), per-app Android
 * package_name rules, and automatic failover via urltest groups when a backup VPN is set.
 */
object ObhodMultiCompiler {
    private const val MANAGED_FILE_NAME = "obhod-v3-active.json"
    private const val MANAGED_PROFILE_NAME = "OBHOD v3 Active"

    private val ipv4CidrRegex = Regex("""^\d{1,3}(\.\d{1,3}){3}(/\d{1,2})?$""")

    fun buildConfig(vpns: List<ObhodVpn>, settings: ObhodSettings): String {
        val enabledVpns = vpns.filter { it.enabled }
        require(enabledVpns.isNotEmpty()) { "Нет включённых VPN" }

        val byId = vpns.associateBy { it.id }
        val outbounds = JSONArray()
        val addedTags = mutableSetOf<String>()
        val vpnTagMap = mutableMapOf<String, String>() // vpn.id -> effective outbound tag (primary or failover group)

        fun ensureOutbound(vpn: ObhodVpn): String {
            val baseTag = "vpn_${vpn.id}"
            if (!addedTags.contains(baseTag)) {
                val (_, outs) = ObhodProtocolParser.buildOutboundsForVpn(vpn, baseTag)
                outs.forEach { out ->
                    val t = out.optString("tag")
                    if (addedTags.add(t)) outbounds.put(out)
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

        // DNS detour uses an active proxy outbound so DoH works behind censorship
        val dnsDetour =
            if (finalTag != "direct") {
                finalTag
            } else {
                vpnTagMap.getValue(enabledVpns.first().id)
            }

        val dnsServerIp = settings.dnsServer.trim().ifBlank { "1.1.1.1" }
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
                            put("detour", dnsDetour)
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
            put("final", "doh")
            put("strategy", "ipv4_only")
            put("independent_cache", true)
        }

        // Collect all explicitly routed private CIDRs from ONLY rules so TUN doesn't exclude them
        val explicitCidrs = mutableSetOf<String>()
        onlyVpns.forEach { vpn ->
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

        val inbounds = JSONArray().apply {
            put(
                JSONObject().apply {
                    put("type", "tun")
                    put("tag", "tun-in")
                    put("address", JSONArray(listOf("198.18.0.1/30")))
                    put("mtu", settings.mtu.coerceIn(1200, 1500))
                    put("auto_route", true)
                    put("strict_route", false)
                    put("stack", "system")
                    if (defaultPrivateExcludes.isNotEmpty()) {
                        put("route_exclude_address", JSONArray(defaultPrivateExcludes))
                    }
                },
            )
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

            // 2. Priority 1: ONLY VPNs (domains, CIDRs, Android apps) BEFORE ip_is_private
            for (vpn in onlyVpns) {
                val targetTag = vpnTagMap.getValue(vpn.id)
                appendRules(this, vpn.rules, vpn.appPackages, targetTag)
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
                appendRules(this, vpn.rules, vpn.appPackages, "direct")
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
                    put("default_domain_resolver", "dns-local")
                    put("rules", routeRules)
                    put("final", finalTag)
                },
            )
        }
        return root.toString(2)
    }

    private fun appendRules(
        target: JSONArray,
        entries: List<String>,
        appPackages: List<String>,
        outboundTag: String,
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
        if (domains.isNotEmpty()) {
            target.put(
                JSONObject().apply {
                    put("domain_suffix", JSONArray(domains))
                    put("outbound", outboundTag)
                },
            )
        }
        if (cidrs.isNotEmpty()) {
            target.put(
                JSONObject().apply {
                    put("ip_cidr", JSONArray(cidrs))
                    put("outbound", outboundTag)
                },
            )
        }
        val pkgs = appPackages.map { it.trim() }.filter { it.isNotEmpty() }.distinct()
        if (pkgs.isNotEmpty()) {
            target.put(
                JSONObject().apply {
                    put("package_name", JSONArray(pkgs))
                    put("outbound", outboundTag)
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

    suspend fun measureTcpPing(host: String, port: Int, timeoutMs: Int = 2500): Int? =
        withContext(Dispatchers.IO) {
            if (host.isBlank() || port <= 0) return@withContext null
            runCatching {
                val start = System.nanoTime()
                Socket().use { sock ->
                    sock.connect(InetSocketAddress(host, port), timeoutMs)
                }
                ((System.nanoTime() - start) / 1_000_000L).toInt().coerceAtLeast(1)
            }.getOrNull()
        }

    suspend fun pingAll(vpns: List<ObhodVpn>): Map<String, Int?> =
        coroutineScope {
            vpns.map { vpn ->
                async(Dispatchers.IO) {
                    vpn.id to measureTcpPing(vpn.host, vpn.port)
                }
            }.awaitAll().toMap()
        }
}
