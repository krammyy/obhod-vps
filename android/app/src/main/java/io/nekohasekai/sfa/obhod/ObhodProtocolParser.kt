package io.nekohasekai.sfa.obhod

import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL
import java.net.URLDecoder
import java.util.Locale

/**
 * Unified VPN URI / config / subscription parser (parity with OBHOD Desktop v3).
 * Supports: vless://, trojan://, hy2://, hysteria2://, ss://, vmess://, tuic://, wg://,
 * WireGuard/AmneziaWG .conf text, obhod://add?d=..., and https:// subscriptions.
 */
object ObhodProtocolParser {
    data class ParsedEntry(
        val name: String,
        val protocol: String,
        val host: String,
        val port: Int,
        val rawConfig: String,
        val outbounds: List<JSONObject>,
        val subscriptionInfo: String = "",
    )

    fun parseInput(
        raw: String,
        preferredName: String = "",
        routeMode: VpnRouteMode = VpnRouteMode.ALL,
        rules: List<String> = emptyList(),
        appPackages: List<String> = emptyList(),
    ): List<ObhodVpn> {
        val text = raw.trim()
        require(text.isNotEmpty()) { "Вставь ссылку, подписку или конфиг" }

        // HTTPS subscription URL
        if ((text.startsWith("https://") || text.startsWith("http://")) && !text.contains("\n")) {
            return fetchSubscription(text, preferredName, routeMode, rules, appPackages)
        }

        // WireGuard / AmneziaWG INI config
        if (text.contains("[Interface]") && text.contains("[Peer]")) {
            val parsed = parseWireGuardIni(text, preferredName)
            return listOf(
                ObhodVpn(
                    name = preferredName.ifBlank { parsed.name },
                    protocol = parsed.protocol,
                    host = parsed.host,
                    port = parsed.port,
                    rawConfig = text,
                    routeMode = routeMode,
                    rules = rules,
                    appPackages = appPackages,
                ),
            )
        }

        val lines = extractUriLines(text)
        require(lines.isNotEmpty()) { "Не найдено поддерживаемых ссылок (vless, hy2, trojan, ss, vmess, tuic, wg, obhod)" }

        return lines.mapIndexed { idx, line ->
            val parsed = parseSingleUri(line)
            val resolvedName =
                when {
                    preferredName.isNotBlank() && lines.size == 1 -> preferredName.trim()
                    preferredName.isNotBlank() -> "${preferredName.trim()} #${idx + 1}"
                    else -> parsed.name
                }
            ObhodVpn(
                name = resolvedName.take(48),
                protocol = parsed.protocol,
                host = parsed.host,
                port = parsed.port,
                rawConfig = line,
                routeMode = routeMode,
                rules = rules,
                appPackages = appPackages,
                subscriptionInfo = parsed.subscriptionInfo,
            )
        }
    }

    fun buildOutboundsForVpn(vpn: ObhodVpn, tagPrefix: String): Pair<String, List<JSONObject>> {
        val text = vpn.rawConfig.trim()
        val parsed =
            if (text.contains("[Interface]") && text.contains("[Peer]")) {
                parseWireGuardIni(text, vpn.name)
            } else {
                parseSingleUri(text)
            }
        if (parsed.outbounds.size == 1) {
            val out = JSONObject(parsed.outbounds[0].toString())
            out.put("tag", tagPrefix)
            return tagPrefix to listOf(out)
        }
        // Multiple transports (e.g. obhod:// with hy2 + ss)
        val tagged = mutableListOf<JSONObject>()
        val subTags = mutableListOf<String>()
        parsed.outbounds.forEachIndexed { idx, rawOut ->
            val out = JSONObject(rawOut.toString())
            val subTag = "${tagPrefix}_t$idx"
            out.put("tag", subTag)
            tagged.add(out)
            subTags.add(subTag)
        }
        val group = JSONObject().apply {
            put("type", "urltest")
            put("tag", tagPrefix)
            put("outbounds", JSONArray(subTags))
            put("url", "https://1.1.1.1/cdn-cgi/trace")
            put("interval", "2m")
            put("tolerance", 80)
            put("idle_timeout", "5m")
            put("interrupt_exist_connections", false)
        }
        tagged.add(group)
        return tagPrefix to tagged
    }

    private fun fetchSubscription(
        urlStr: String,
        preferredName: String,
        routeMode: VpnRouteMode,
        rules: List<String>,
        appPackages: List<String>,
    ): List<ObhodVpn> {
        val conn = (URL(urlStr).openConnection() as HttpURLConnection).apply {
            connectTimeout = 10_000
            readTimeout = 15_000
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "OBHOD/3.0.0 (Android)")
        }
        try {
            val code = conn.responseCode
            require(code in 200..299) { "Подписка вернула HTTP $code" }
            val rawBytes = conn.inputStream.use { it.readBytes() }
            require(rawBytes.size <= 2 * 1024 * 1024) { "Ответ подписки слишком большой" }
            val body = String(rawBytes, Charsets.UTF_8).trim()
            val decoded =
                if (extractUriLines(body).isNotEmpty()) {
                    body
                } else {
                    decodeBase64Flexible(body)
                }
            val subTitle = decodeProfileTitle(conn.getHeaderField("Profile-Title"))
            val userInfo = formatUserInfo(conn.getHeaderField("Subscription-Userinfo"))
            val lines = extractUriLines(decoded)
            require(lines.isNotEmpty()) { "В подписке не найдено ни одного сервера" }
            return lines.mapIndexed { idx, line ->
                val parsed = parseSingleUri(line)
                val finalName =
                    when {
                        preferredName.isNotBlank() && lines.size == 1 -> preferredName.trim()
                        preferredName.isNotBlank() -> "${preferredName.trim()} · ${parsed.name}"
                        subTitle.isNotBlank() && parsed.name == parsed.host -> "$subTitle #${idx + 1}"
                        else -> parsed.name
                    }
                ObhodVpn(
                    name = finalName.take(48),
                    protocol = parsed.protocol,
                    host = parsed.host,
                    port = parsed.port,
                    rawConfig = line,
                    routeMode = routeMode,
                    rules = rules,
                    appPackages = appPackages,
                    subscriptionInfo = userInfo,
                )
            }
        } finally {
            conn.disconnect()
        }
    }

    private fun extractUriLines(text: String): List<String> =
        text.lines()
            .map { it.trim() }
            .filter { line ->
                val lower = line.lowercase(Locale.ROOT)
                lower.startsWith("vless://") ||
                    lower.startsWith("trojan://") ||
                    lower.startsWith("hy2://") ||
                    lower.startsWith("hysteria2://") ||
                    lower.startsWith("ss://") ||
                    lower.startsWith("vmess://") ||
                    lower.startsWith("tuic://") ||
                    lower.startsWith("wg://") ||
                    lower.startsWith("wireguard://") ||
                    lower.startsWith("obhod://")
            }

    fun parseSingleUri(uriStr: String): ParsedEntry {
        val trimmed = uriStr.trim()
        val lower = trimmed.lowercase(Locale.ROOT)
        return when {
            lower.startsWith("obhod://") -> parseObhod(trimmed)
            lower.startsWith("vless://") -> parseVless(trimmed)
            lower.startsWith("trojan://") -> parseTrojan(trimmed)
            lower.startsWith("hy2://") || lower.startsWith("hysteria2://") -> parseHysteria2(trimmed)
            lower.startsWith("ss://") -> parseShadowsocks(trimmed)
            lower.startsWith("vmess://") -> parseVmess(trimmed)
            lower.startsWith("tuic://") -> parseTuic(trimmed)
            lower.startsWith("wg://") || lower.startsWith("wireguard://") -> parseWireGuardUri(trimmed)
            else -> throw IllegalArgumentException("Неподдерживаемый протокол")
        }
    }

    private fun parseObhod(uriStr: String): ParsedEntry {
        val srv = ObhodImport.parse(uriStr)
        val outs = mutableListOf<JSONObject>()
        var mainPort = srv.hy2Port ?: srv.ssPort ?: 2080
        if (srv.hy2Password != null && srv.hy2Port != null) {
            outs.add(
                JSONObject().apply {
                    put("type", "hysteria2")
                    put("server", srv.host)
                    put("server_port", srv.hy2Port)
                    put("password", srv.hy2Password)
                    put("up_mbps", 500)
                    put("down_mbps", 500)
                    put(
                        "tls",
                        JSONObject().apply {
                            put("enabled", true)
                            put("server_name", srv.hy2Sni)
                            put("alpn", JSONArray(listOf("h3")))
                            put("insecure", true)
                        },
                    )
                    if (!srv.hy2Obfs.isNullOrBlank()) {
                        put(
                            "obfs",
                            JSONObject().apply {
                                put("type", "salamander")
                                put("password", srv.hy2Obfs)
                            },
                        )
                    }
                },
            )
            mainPort = srv.hy2Port
        }
        if (srv.ssPassword != null && srv.ssPort != null) {
            outs.add(
                JSONObject().apply {
                    put("type", "shadowsocks")
                    put("server", srv.host)
                    put("server_port", srv.ssPort)
                    put("method", srv.ssMethod)
                    put("password", srv.ssPassword)
                    put("udp_over_tcp", JSONObject().put("enabled", true))
                },
            )
        }
        return ParsedEntry(
            name = srv.name,
            protocol = "OBHOD",
            host = srv.host,
            port = mainPort,
            rawConfig = uriStr,
            outbounds = outs,
        )
    }

    private fun parseVless(uriStr: String): ParsedEntry {
        val uri = URI(uriStr)
        val uuid = decodeUrl(uri.rawUserInfo ?: "").substringBefore(":")
        val host = uri.host ?: throw IllegalArgumentException("VLESS: отсутствует хост")
        val port = if (uri.port > 0) uri.port else 443
        val q = parseQuery(uri.rawQuery)
        val name = decodeUrl(uri.rawFragment ?: "").ifBlank { "$host:$port" }

        val out = JSONObject().apply {
            put("type", "vless")
            put("server", host)
            put("server_port", port)
            put("uuid", uuid)
            q["flow"]?.takeIf { it.isNotBlank() }?.let { put("flow", it) }
            put("packet_encoding", q["packetEncoding"]?.ifBlank { "xudp" } ?: "xudp")
        }

        val security = (q["security"] ?: "none").lowercase(Locale.ROOT)
        if (security == "tls" || security == "reality") {
            val tls = JSONObject().apply {
                put("enabled", true)
                put("server_name", q["sni"]?.ifBlank { host } ?: host)
                if (q["allowInsecure"] == "1" || q["insecure"] == "1") {
                    put("insecure", true)
                }
                q["alpn"]?.takeIf { it.isNotBlank() }?.let { alpn ->
                    put("alpn", JSONArray(alpn.split(",").map { it.trim() }.filter { it.isNotEmpty() }))
                }
                val fp = q["fp"]?.ifBlank { "chrome" } ?: "chrome"
                put(
                    "utls",
                    JSONObject().apply {
                        put("enabled", true)
                        put("fingerprint", fp)
                    },
                )
                if (security == "reality") {
                    put(
                        "reality",
                        JSONObject().apply {
                            put("enabled", true)
                            put("public_key", q["pbk"] ?: "")
                            put("short_id", q["sid"] ?: "")
                        },
                    )
                }
            }
            out.put("tls", tls)
        }

        applyTransport(out, q["type"] ?: "tcp", q["path"] ?: "/", q["host"] ?: "", q["serviceName"] ?: "")

        return ParsedEntry(name = name, protocol = "VLESS", host = host, port = port, rawConfig = uriStr, outbounds = listOf(out))
    }

    private fun parseTrojan(uriStr: String): ParsedEntry {
        val uri = URI(uriStr)
        val password = decodeUrl(uri.rawUserInfo ?: "")
        val host = uri.host ?: throw IllegalArgumentException("Trojan: отсутствует хост")
        val port = if (uri.port > 0) uri.port else 443
        val q = parseQuery(uri.rawQuery)
        val name = decodeUrl(uri.rawFragment ?: "").ifBlank { "$host:$port" }

        val out = JSONObject().apply {
            put("type", "trojan")
            put("server", host)
            put("server_port", port)
            put("password", password)
            put(
                "tls",
                JSONObject().apply {
                    put("enabled", true)
                    put("server_name", q["sni"]?.ifBlank { host } ?: host)
                    if (q["allowInsecure"] == "1" || q["insecure"] == "1") put("insecure", true)
                    q["alpn"]?.takeIf { it.isNotBlank() }?.let { alpn ->
                        put("alpn", JSONArray(alpn.split(",").map { it.trim() }.filter { it.isNotEmpty() }))
                    }
                    q["fp"]?.takeIf { it.isNotBlank() }?.let { fp ->
                        put("utls", JSONObject().put("enabled", true).put("fingerprint", fp))
                    }
                },
            )
        }
        applyTransport(out, q["type"] ?: "tcp", q["path"] ?: "/", q["host"] ?: "", q["serviceName"] ?: "")
        return ParsedEntry(name = name, protocol = "TROJAN", host = host, port = port, rawConfig = uriStr, outbounds = listOf(out))
    }

    private fun parseHysteria2(uriStr: String): ParsedEntry {
        val normalized = uriStr.replaceFirst(Regex("^hysteria2://", RegexOption.IGNORE_CASE), "hy2://")
        val uri = URI(normalized)
        val password = decodeUrl(uri.rawUserInfo ?: "")
        val host = uri.host ?: throw IllegalArgumentException("Hysteria2: отсутствует хост")
        val port = if (uri.port > 0) uri.port else 443
        val q = parseQuery(uri.rawQuery)
        val name = decodeUrl(uri.rawFragment ?: "").ifBlank { "$host:$port" }

        val out = JSONObject().apply {
            put("type", "hysteria2")
            put("server", host)
            put("server_port", port)
            put("password", password)
            put("up_mbps", (q["upmbps"]?.toIntOrNull() ?: 200).coerceIn(10, 2000))
            put("down_mbps", (q["downmbps"]?.toIntOrNull() ?: 500).coerceIn(10, 2000))
            put(
                "tls",
                JSONObject().apply {
                    put("enabled", true)
                    put("server_name", q["sni"]?.ifBlank { host } ?: host)
                    put("alpn", JSONArray(listOf("h3")))
                    if (q["insecure"] == "1" || q["allowInsecure"] == "1") put("insecure", true)
                },
            )
            val obfsType = q["obfs"]?.lowercase(Locale.ROOT)
            val obfsPass = q["obfs-password"] ?: ""
            if (obfsType == "salamander" && obfsPass.isNotBlank()) {
                put("obfs", JSONObject().put("type", "salamander").put("password", obfsPass))
            }
        }
        return ParsedEntry(name = name, protocol = "HY2", host = host, port = port, rawConfig = uriStr, outbounds = listOf(out))
    }

    private fun parseShadowsocks(uriStr: String): ParsedEntry {
        val withoutScheme = uriStr.substringAfter("://")
        val fragment = decodeUrl(withoutScheme.substringAfter("#", ""))
        val mainPart = withoutScheme.substringBefore("#").substringBefore("?")
        val (method, password, host, port) =
            if (mainPart.contains("@")) {
                val userPart = mainPart.substringBefore("@")
                val hostPort = mainPart.substringAfter("@")
                val creds = if (userPart.contains(":")) decodeUrl(userPart) else decodeBase64Flexible(userPart)
                val m = creds.substringBefore(":")
                val p = creds.substringAfter(":")
                val (h, prt) = splitHostPort(hostPort, 8388)
                Quad(m, p, h, prt)
            } else {
                val decoded = decodeBase64Flexible(mainPart)
                val creds = decoded.substringBefore("@")
                val hostPort = decoded.substringAfter("@")
                val m = creds.substringBefore(":")
                val p = creds.substringAfter(":")
                val (h, prt) = splitHostPort(hostPort, 8388)
                Quad(m, p, h, prt)
            }
        val name = fragment.ifBlank { "$host:$port" }
        val out = JSONObject().apply {
            put("type", "shadowsocks")
            put("server", host)
            put("server_port", port)
            put("method", method)
            put("password", password)
            put("udp_over_tcp", JSONObject().put("enabled", true))
        }
        return ParsedEntry(name = name, protocol = "SS", host = host, port = port, rawConfig = uriStr, outbounds = listOf(out))
    }

    private fun parseVmess(uriStr: String): ParsedEntry {
        val b64 = uriStr.substringAfter("://").trim()
        val j = JSONObject(decodeBase64Flexible(b64))
        val host = j.optString("add").ifBlank { throw IllegalArgumentException("VMess: отсутствует хост") }
        val port = j.optInt("port", 443)
        val uuid = j.optString("id")
        val alterId = j.optInt("aid", 0)
        val security = j.optString("scy", "auto").ifBlank { "auto" }
        val name = j.optString("ps").ifBlank { "$host:$port" }
        val net = j.optString("net", "tcp")
        val tlsFlag = j.optString("tls", "")
        val sni = j.optString("sni").ifBlank { j.optString("host").ifBlank { host } }

        val out = JSONObject().apply {
            put("type", "vmess")
            put("server", host)
            put("server_port", port)
            put("uuid", uuid)
            put("alter_id", alterId)
            put("security", security)
            if (tlsFlag.equals("tls", ignoreCase = true)) {
                put(
                    "tls",
                    JSONObject().apply {
                        put("enabled", true)
                        put("server_name", sni)
                    },
                )
            }
        }
        applyTransport(out, net, j.optString("path", "/"), j.optString("host", ""), j.optString("path", ""))
        return ParsedEntry(name = name, protocol = "VMESS", host = host, port = port, rawConfig = uriStr, outbounds = listOf(out))
    }

    private fun parseTuic(uriStr: String): ParsedEntry {
        val uri = URI(uriStr)
        val userInfo = decodeUrl(uri.rawUserInfo ?: "")
        val uuid = userInfo.substringBefore(":")
        val password = userInfo.substringAfter(":", "")
        val host = uri.host ?: throw IllegalArgumentException("TUIC: отсутствует хост")
        val port = if (uri.port > 0) uri.port else 443
        val q = parseQuery(uri.rawQuery)
        val name = decodeUrl(uri.rawFragment ?: "").ifBlank { "$host:$port" }

        val out = JSONObject().apply {
            put("type", "tuic")
            put("server", host)
            put("server_port", port)
            put("uuid", uuid)
            put("password", password)
            put("congestion_control", q["congestion_control"]?.ifBlank { "bbr" } ?: "bbr")
            put("udp_relay_mode", q["udp_relay_mode"]?.ifBlank { "native" } ?: "native")
            put(
                "tls",
                JSONObject().apply {
                    put("enabled", true)
                    put("server_name", q["sni"]?.ifBlank { host } ?: host)
                    val alpn = q["alpn"]?.split(",")?.map { it.trim() }?.filter { it.isNotEmpty() }.orEmpty()
                    put("alpn", JSONArray(if (alpn.isEmpty()) listOf("h3") else alpn))
                    if (q["allow_insecure"] == "1" || q["insecure"] == "1") put("insecure", true)
                },
            )
        }
        return ParsedEntry(name = name, protocol = "TUIC", host = host, port = port, rawConfig = uriStr, outbounds = listOf(out))
    }

    private fun parseWireGuardUri(uriStr: String): ParsedEntry {
        val normalized = uriStr.replaceFirst(Regex("^wireguard://", RegexOption.IGNORE_CASE), "wg://")
        val uri = URI(normalized)
        val privateKey = decodeUrl(uri.rawUserInfo ?: "")
        val host = uri.host ?: throw IllegalArgumentException("WireGuard: отсутствует хост")
        val port = if (uri.port > 0) uri.port else 51820
        val q = parseQuery(uri.rawQuery)
        val name = decodeUrl(uri.rawFragment ?: "").ifBlank { "$host:$port" }
        val addrs = (q["address"] ?: "10.0.0.2/32").split(",").map { it.trim() }.filter { it.isNotEmpty() }
        val out = JSONObject().apply {
            put("type", "wireguard")
            put("server", host)
            put("server_port", port)
            put("local_address", JSONArray(addrs))
            put("private_key", privateKey)
            put("peer_public_key", q["publickey"] ?: q["public_key"] ?: "")
            q["presharedkey"]?.takeIf { it.isNotBlank() }?.let { put("pre_shared_key", it) }
            put("mtu", q["mtu"]?.toIntOrNull() ?: 1280)
        }
        return ParsedEntry(name = name, protocol = "WG", host = host, port = port, rawConfig = uriStr, outbounds = listOf(out))
    }

    private fun parseWireGuardIni(ini: String, preferredName: String): ParsedEntry {
        var section = ""
        var privateKey = ""
        var addresses = listOf("10.0.0.2/32")
        var mtu = 1280
        var publicKey = ""
        var presharedKey = ""
        var endpoint = ""

        ini.lines().forEach { rawLine ->
            val line = rawLine.substringBefore("#").trim()
            if (line.isEmpty()) return@forEach
            if (line.startsWith("[") && line.endsWith("]")) {
                section = line.lowercase(Locale.ROOT)
                return@forEach
            }
            val eq = line.indexOf('=')
            if (eq <= 0) return@forEach
            val k = line.substring(0, eq).trim().lowercase(Locale.ROOT)
            val v = line.substring(eq + 1).trim()
            when (section) {
                "[interface]" -> when (k) {
                    "privatekey" -> privateKey = v
                    "address" -> addresses = v.split(",").map { it.trim() }.filter { it.isNotEmpty() }
                    "mtu" -> mtu = v.toIntOrNull() ?: 1280
                }
                "[peer]" -> when (k) {
                    "publickey" -> publicKey = v
                    "presharedkey" -> presharedKey = v
                    "endpoint" -> endpoint = v
                }
            }
        }
        require(endpoint.isNotBlank() && privateKey.isNotBlank() && publicKey.isNotBlank()) {
            "WireGuard .conf: не хватает Endpoint, PrivateKey или PublicKey"
        }
        val (host, port) = splitHostPort(endpoint, 51820)
        val out = JSONObject().apply {
            put("type", "wireguard")
            put("server", host)
            put("server_port", port)
            put("local_address", JSONArray(addresses))
            put("private_key", privateKey)
            put("peer_public_key", publicKey)
            if (presharedKey.isNotBlank()) put("pre_shared_key", presharedKey)
            put("mtu", mtu.coerceIn(1200, 1500))
        }
        return ParsedEntry(
            name = preferredName.ifBlank { "WG · $host" },
            protocol = "WG",
            host = host,
            port = port,
            rawConfig = ini,
            outbounds = listOf(out),
        )
    }

    private fun applyTransport(out: JSONObject, type: String, path: String, host: String, serviceName: String) {
        when (type.lowercase(Locale.ROOT)) {
            "ws" -> {
                val tr = JSONObject().apply {
                    put("type", "ws")
                    put("path", path.ifBlank { "/" })
                    if (host.isNotBlank()) put("headers", JSONObject().put("Host", host))
                }
                out.put("transport", tr)
            }
            "grpc" -> {
                out.put(
                    "transport",
                    JSONObject().apply {
                        put("type", "grpc")
                        put("service_name", serviceName.ifBlank { path.trimStart('/') })
                    },
                )
            }
            "httpupgrade" -> {
                val tr = JSONObject().apply {
                    put("type", "httpupgrade")
                    put("path", path.ifBlank { "/" })
                    if (host.isNotBlank()) put("host", host)
                }
                out.put("transport", tr)
            }
        }
    }

    private fun parseQuery(rawQuery: String?): Map<String, String> {
        if (rawQuery.isNullOrBlank()) return emptyMap()
        val map = mutableMapOf<String, String>()
        rawQuery.split("&").forEach { pair ->
            if (pair.isBlank()) return@forEach
            val idx = pair.indexOf('=')
            if (idx > 0) {
                map[decodeUrl(pair.substring(0, idx))] = decodeUrl(pair.substring(idx + 1))
            }
        }
        return map
    }

    private fun decodeUrl(value: String): String =
        runCatching { URLDecoder.decode(value, "UTF-8") }.getOrDefault(value)

    private fun decodeBase64Flexible(input: String): String {
        val clean = input.trim().replace("\n", "").replace("\r", "")
        val padded = when (clean.length % 4) {
            2 -> "$clean=="
            3 -> "$clean="
            else -> clean
        }
        return try {
            String(Base64.decode(padded, Base64.DEFAULT), Charsets.UTF_8)
        } catch (_: Exception) {
            String(Base64.decode(padded, Base64.URL_SAFE), Charsets.UTF_8)
        }
    }

    private fun decodeProfileTitle(header: String?): String {
        if (header.isNullOrBlank()) return ""
        return if (header.startsWith("base64:", ignoreCase = true)) {
            runCatching { decodeBase64Flexible(header.substringAfter(":")) }.getOrDefault("")
        } else {
            header.trim()
        }
    }

    private fun formatUserInfo(header: String?): String {
        if (header.isNullOrBlank()) return ""
        val parts = header.split(";").associate {
            val kv = it.trim().split("=", limit = 2)
            (kv.getOrNull(0)?.lowercase(Locale.ROOT) ?: "") to (kv.getOrNull(1)?.toLongOrNull() ?: 0L)
        }
        val used = (parts["upload"] ?: 0L) + (parts["download"] ?: 0L)
        val total = parts["total"] ?: 0L
        return if (total > 0L) {
            val usedGb = used / (1024.0 * 1024.0 * 1024.0)
            val totalGb = total / (1024.0 * 1024.0 * 1024.0)
            String.format(Locale.US, "%.1f / %.0f ГБ", usedGb, totalGb)
        } else {
            ""
        }
    }

    private fun splitHostPort(hostPort: String, defaultPort: Int): Pair<String, Int> {
        if (hostPort.startsWith("[")) {
            val close = hostPort.indexOf(']')
            val h = hostPort.substring(1, close)
            val p = hostPort.substringAfter("]:", "").toIntOrNull() ?: defaultPort
            return h to p
        }
        val idx = hostPort.lastIndexOf(':')
        return if (idx > 0) {
            hostPort.substring(0, idx) to (hostPort.substring(idx + 1).toIntOrNull() ?: defaultPort)
        } else {
            hostPort to defaultPort
        }
    }

    private data class Quad<A, B, C, D>(val first: A, val second: B, val third: C, val fourth: D)
}
