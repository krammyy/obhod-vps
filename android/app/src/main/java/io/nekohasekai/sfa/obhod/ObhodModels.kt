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

data class ObhodSubscription(
    val url: String,
    val name: String,
    val upload: Long = 0L,
    val download: Long = 0L,
    val total: Long = 0L,
    val expire: Long = 0L,
    val updateIntervalHours: Int = 24,
    val updatedAt: Long = System.currentTimeMillis() / 1000L,
    val supportUrl: String = "",
    val announceUrl: String = "",
    val webUrl: String = "",
) {
    fun toJson(): JSONObject =
        JSONObject().apply {
            put("url", url)
            put("name", name)
            put("upload", upload)
            put("download", download)
            put("total", total)
            put("expire", expire)
            put("updateIntervalHours", updateIntervalHours)
            put("updatedAt", updatedAt)
            if (supportUrl.isNotBlank()) put("supportUrl", supportUrl)
            if (announceUrl.isNotBlank()) put("announceUrl", announceUrl)
            if (webUrl.isNotBlank()) put("webUrl", webUrl)
        }

    companion object {
        fun fromJson(obj: JSONObject): ObhodSubscription =
            ObhodSubscription(
                url = obj.optString("url", ""),
                name = obj.optString("name", "").ifBlank { obj.optString("url", "Подписка") },
                upload = obj.optLong("upload", 0L),
                download = obj.optLong("download", 0L),
                total = obj.optLong("total", 0L),
                expire = obj.optLong("expire", 0L),
                updateIntervalHours = obj.optInt("updateIntervalHours", 24).coerceIn(1, 720),
                updatedAt = obj.optLong("updatedAt", 0L),
                supportUrl = obj.optString("supportUrl", ""),
                announceUrl = obj.optString("announceUrl", ""),
                webUrl = obj.optString("webUrl", ""),
            )
    }
}

data class ObhodVpn(
    val id: String = UUID.randomUUID().toString().replace("-", "").take(12),
    val name: String,
    val protocol: String, // VLESS, VLESS XHTTP, HY2, TROJAN, WG, SS, VMESS, TUIC, OBHOD, AUTO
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
    val subUrl: String = "",
    val groupName: String = "",
    val isAutoSelect: Boolean = false,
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
            if (subUrl.isNotBlank()) put("subUrl", subUrl)
            if (groupName.isNotBlank()) put("groupName", groupName)
            if (isAutoSelect) put("isAutoSelect", true)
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
                subUrl = obj.optString("subUrl", ""),
                groupName = obj.optString("groupName", ""),
                isAutoSelect = obj.optBoolean("isAutoSelect", false),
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

data class ObhodCustomGroup(
    val id: String = "group:" + UUID.randomUUID().toString().replace("-", "").take(10),
    val name: String,
    val autoSelect: Boolean = true,
    val updatedAt: Long = System.currentTimeMillis() / 1000L,
) {
    fun toJson(): JSONObject =
        JSONObject().apply {
            put("id", id)
            put("name", name)
            put("autoSelect", autoSelect)
            put("updatedAt", updatedAt)
        }

    companion object {
        fun fromJson(obj: JSONObject): ObhodCustomGroup =
            ObhodCustomGroup(
                id = obj.optString("id", "").ifBlank { "group:" + UUID.randomUUID().toString().replace("-", "").take(10) },
                name = obj.optString("name", "").ifBlank { "Группа" },
                autoSelect = obj.optBoolean("autoSelect", true),
                updatedAt = obj.optLong("updatedAt", 0L),
            )
    }
}

data class ObhodAppState(
    val vpns: List<ObhodVpn> = emptyList(),
    val subscriptions: List<ObhodSubscription> = emptyList(),
    val customGroups: List<ObhodCustomGroup> = emptyList(),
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
