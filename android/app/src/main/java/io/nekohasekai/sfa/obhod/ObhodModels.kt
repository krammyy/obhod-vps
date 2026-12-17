package io.nekohasekai.sfa.obhod

import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

enum class VpnRouteMode(val wire: String, val labelRu: String) {
    ALL("all", "Весь трафик"),
    EXCEPT("except", "Всё кроме…"),
    ONLY("only", "Только…"),
    ;

    companion object {
        fun fromWire(value: String?): VpnRouteMode =
            entries.firstOrNull { it.wire == value } ?: ALL
    }
}

enum class ObhodThemeMode(val wire: String, val labelRu: String) {
    DARK("dark", "Тёмная"),
    LIGHT("light", "Светлая"),
    GRAPHITE("graphite", "Графит"),
    ;

    companion object {
        fun fromWire(value: String?): ObhodThemeMode =
            entries.firstOrNull { it.wire == value } ?: DARK
    }
}

enum class VpnKillSwitchScope(val wire: String, val labelRu: String) {
    ALL("all", "Весь трафик"),
    VPN_RULES("vpn_rules", "Трафик VPN"),
    ;

    companion object {
        fun fromWire(value: String?): VpnKillSwitchScope =
            entries.firstOrNull { it.wire == value } ?: VPN_RULES
    }
}

data class ObhodVpn(
    val id: String = UUID.randomUUID().toString().replace("-", "").take(12),
    val name: String,
    val protocol: String, // VLESS, HY2, TROJAN, WG, SS, VMESS, TUIC, OBHOD
    val host: String,
    val port: Int,
    val rawConfig: String,
    val enabled: Boolean = false,
    val backupId: String = "",
    val routeMode: VpnRouteMode = VpnRouteMode.ALL,
    val rules: List<String> = emptyList(), // domains, IP/CIDR
    val appPackages: List<String> = emptyList(), // Android package names
    val pingMs: Int? = null,
    val subscriptionInfo: String = "",
    val killSwitch: Boolean = false,
    val killSwitchScope: VpnKillSwitchScope = VpnKillSwitchScope.VPN_RULES,
    val killSwitchStrictWhenOff: Boolean = false,
) {
    fun toJson(): JSONObject =
        JSONObject().apply {
            put("id", id)
            put("name", name)
            put("protocol", protocol)
            put("host", host)
            put("port", port)
            put("rawConfig", rawConfig)
            put("enabled", enabled)
            put("backupId", backupId)
            put("routeMode", routeMode.wire)
            put("rules", JSONArray(rules))
            put("appPackages", JSONArray(appPackages))
            if (pingMs != null) put("pingMs", pingMs)
            if (subscriptionInfo.isNotBlank()) put("subscriptionInfo", subscriptionInfo)
            put("killSwitch", killSwitch)
            put("killSwitchScope", killSwitchScope.wire)
            put("killSwitchStrictWhenOff", killSwitchStrictWhenOff)
        }

    companion object {
        fun fromJson(obj: JSONObject): ObhodVpn {
            val rulesArr = obj.optJSONArray("rules")
            val rulesList = buildList {
                if (rulesArr != null) {
                    for (i in 0 until rulesArr.length()) {
                        val s = rulesArr.optString(i).trim()
                        if (s.isNotEmpty()) add(s)
                    }
                }
            }
            val pkgArr = obj.optJSONArray("appPackages")
            val pkgList = buildList {
                if (pkgArr != null) {
                    for (i in 0 until pkgArr.length()) {
                        val s = pkgArr.optString(i).trim()
                        if (s.isNotEmpty()) add(s)
                    }
                }
            }
            return ObhodVpn(
                id = obj.optString("id").ifBlank { UUID.randomUUID().toString().replace("-", "").take(12) },
                name = obj.optString("name").ifBlank { obj.optString("host", "VPN") },
                protocol = obj.optString("protocol").ifBlank { "VPN" },
                host = obj.optString("host", ""),
                port = obj.optInt("port", 443),
                rawConfig = obj.optString("rawConfig", ""),
                enabled = obj.optBoolean("enabled", false),
                backupId = obj.optString("backupId", ""),
                routeMode = VpnRouteMode.fromWire(obj.optString("routeMode", "all")),
                rules = rulesList,
                appPackages = pkgList,
                pingMs = if (obj.has("pingMs") && !obj.isNull("pingMs")) obj.optInt("pingMs") else null,
                subscriptionInfo = obj.optString("subscriptionInfo", ""),
                killSwitch = obj.optBoolean("killSwitch", false),
                killSwitchScope = VpnKillSwitchScope.fromWire(obj.optString("killSwitchScope", "vpn_rules")),
                killSwitchStrictWhenOff = obj.optBoolean("killSwitchStrictWhenOff", false),
            )
        }
    }
}

data class ObhodSettings(
    val theme: ObhodThemeMode = ObhodThemeMode.DARK,
    val autoReturn: Boolean = true,
    val autoStart: Boolean = false,
    val diagnosticMode: Boolean = false,
    val dnsServer: String = "1.1.1.1",
    val mtu: Int = 1280,
) {
    fun toJson(): JSONObject =
        JSONObject().apply {
            put("theme", theme.wire)
            put("autoReturn", autoReturn)
            put("autoStart", autoStart)
            put("diagnosticMode", diagnosticMode)
            put("dnsServer", dnsServer)
            put("mtu", mtu)
        }

    companion object {
        fun fromJson(obj: JSONObject?): ObhodSettings {
            if (obj == null) return ObhodSettings()
            return ObhodSettings(
                theme = ObhodThemeMode.fromWire(obj.optString("theme", "dark")),
                autoReturn = obj.optBoolean("autoReturn", true),
                autoStart = obj.optBoolean("autoStart", false),
                diagnosticMode = obj.optBoolean("diagnosticMode", false),
                dnsServer = obj.optString("dnsServer", "1.1.1.1").ifBlank { "1.1.1.1" },
                mtu = obj.optInt("mtu", 1280).coerceIn(1200, 1500),
            )
        }
    }
}

data class ObhodAppState(
    val vpns: List<ObhodVpn> = emptyList(),
    val settings: ObhodSettings = ObhodSettings(),
)

data class UpdateCheckResult(
    val available: Boolean,
    val current: String,
    val latest: String,
    val releaseUrl: String,
    val apkUrl: String? = null,
    val notes: String = "",
)
