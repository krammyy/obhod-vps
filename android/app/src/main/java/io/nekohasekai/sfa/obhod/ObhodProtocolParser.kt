package io.nekohasekai.sfa.obhod

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.os.Build
import android.provider.Settings
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL
import java.net.URLDecoder
import java.security.MessageDigest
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

    private const val ZERO_UUID = "00000000-0000-0000-0000-000000000000"
    private const val NEUTRAL_USER_AGENT =
        "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
    private val ipv4LiteralRegex = Regex("""^\d{1,3}(\.\d{1,3}){3}$""")

    private fun attachDomainResolverIfNeeded(out: JSONObject) {
        val server = out.optString("server", "").trim().removePrefix("[").removeSuffix("]")
        if (server.isNotEmpty() && !ipv4LiteralRegex.matches(server) && !server.contains(':')) {
            if (!out.has("domain_resolver")) {
                out.put("domain_resolver", "dns-local")
            }
        }
    }

    private fun deviceHwid(context: Context?): String {
        val aid = context?.let {
            runCatching { Settings.Secure.getString(it.contentResolver, Settings.Secure.ANDROID_ID) }.getOrNull()
        }?.trim()
        if (!aid.isNullOrBlank()) return aid
        val raw = "${Build.BOARD}|${Build.BRAND}|${Build.MODEL}|${Build.HARDWARE}"
        val digest = MessageDigest.getInstance("SHA-256").digest(raw.toByteArray(Charsets.UTF_8))
        return digest.take(8).joinToString("") { "%02x".format(it) }
    }

    private fun isNoticeEntry(entry: ParsedEntry): Boolean {
        if (entry.port != 1 || (entry.host != "0.0.0.0" && entry.host != "127.0.0.1")) return false
        val ob = entry.outbounds.firstOrNull() ?: return false
        return ob.optString("uuid") == ZERO_UUID
    }

    fun parseInput(
        raw: String,
        preferredName: String = "",
        routeMode: VpnRouteMode = VpnRouteMode.ALL,
        rules: List<String> = emptyList(),
        appPackages: List<String> = emptyList(),
        context: Context? = null,
    ): List<ObhodVpn> {
        val text = raw.trim()
        require(text.isNotEmpty()) { "Вставь ссылку, подписку или конфиг" }

        // HTTPS subscription URL (strictly HTTPS to prevent MITM / HWID leaks)
        if (text.startsWith("https://") && !text.contains("\n")) {
            return fetchSubscription(text, preferredName, routeMode, rules, appPackages, context)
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
            attachDomainResolverIfNeeded(out)
            return tagPrefix to listOf(out)
        }
        // Multiple transports (e.g. obhod:// with hy2 + ss)
        val tagged = mutableListOf<JSONObject>()
        val subTags = mutableListOf<String>()
        parsed.outbounds.forEachIndexed { idx, rawOut ->
            val out = JSONObject(rawOut.toString())
            val subTag = "${tagPrefix}_t$idx"
            out.put("tag", subTag)
            attachDomainResolverIfNeeded(out)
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

    data class SubscriptionFetchResult(
        val subscription: ObhodSubscription,
        val vpns: List<ObhodVpn>,
    )

    fun unwrapSubscriptionUrl(raw: String): String {
        val cleaned = raw.trim().removePrefix("\uFEFF").trim()
        val lower = cleaned.lowercase(Locale.ROOT)
        if (lower.startsWith("obhod://subscribe?") || lower.startsWith("obhod://sub?") || lower.startsWith("obhod://import?")) {
            val query = cleaned.substringAfter("?", "")
            query.split("&").forEach { pair ->
                val kv = pair.split("=", limit = 2)
                if (kv.size == 2 && kv[0].equals("url", ignoreCase = true)) {
                    return runCatching { URLDecoder.decode(kv[1], "UTF-8") }.getOrDefault(kv[1]).trim()
                }
            }
        }
        return when {
            lower.startsWith("incy://add/") -> cleaned.substring("incy://add/".length)
            lower.startsWith("incy://import/") -> cleaned.substring("incy://import/".length)
            else -> cleaned
        }
    }

    fun isSubscriptionUrl(raw: String): Boolean {
        val u = unwrapSubscriptionUrl(raw).lowercase(Locale.ROOT)
        return u.startsWith("https://") && !u.contains("\n") && !u.contains(" ")
    }

    private fun parseUserInfoMap(raw: String?): Map<String, Long> {
        if (raw.isNullOrBlank()) return emptyMap()
        val out = mutableMapOf<String, Long>()
        raw.split(";").forEach { part ->
            val kv = part.trim().split("=", limit = 2)
            if (kv.size == 2) {
                kv[1].trim().toLongOrNull()?.let { out[kv[0].trim().lowercase(Locale.ROOT)] = it }
            }
        }
        return out
    }

    private fun openSubscriptionConnection(urlStr: String, context: Context?, forceUnderlying: Boolean): HttpURLConnection {
        val url = URL(urlStr)
        val rawConn =
            if (forceUnderlying && context != null) {
                val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
                @Suppress("DEPRECATION")
                val underlying: Network? = cm?.allNetworks?.firstOrNull { net ->
                    val caps = cm.getNetworkCapabilities(net) ?: return@firstOrNull false
                    !caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN) &&
                        caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
                }
                if (underlying != null) underlying.openConnection(url) else url.openConnection()
            } else {
                url.openConnection()
            }
        val model = "${Build.MANUFACTURER} ${Build.MODEL}".replace(Regex("[^\\x20-\\x7e]"), "").trim().take(64).ifBlank { "Android" }
        return (rawConn as HttpURLConnection).apply {
            connectTimeout = 10_000
            readTimeout = 15_000
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", NEUTRAL_USER_AGENT)
            setRequestProperty("Accept", "text/plain, application/octet-stream, application/json, */*")
            setRequestProperty("x-hwid", deviceHwid(context))
            setRequestProperty("x-device-os", "Android")
            setRequestProperty("x-ver-os", (Build.VERSION.RELEASE ?: "14").take(32))
            setRequestProperty("x-device-model", model)
        }
    }

    private fun parseObhodBundleJson(
        doc: JSONObject,
        urlStr: String,
        preferredName: String,
        headerTitle: String,
        headerIntervalHours: Int,
        userInfoMap: Map<String, Long>,
        userInfo: String,
        supportUrl: String,
        announceUrl: String,
        webUrl: String,
        routeMode: VpnRouteMode,
        rules: List<String>,
        appPackages: List<String>,
    ): SubscriptionFetchResult {
        val bundleTitle = doc.optString("title", "").trim()
        val intervalHours = doc.optInt("update_interval", headerIntervalHours).coerceIn(1, 720)
        val groupTitle = preferredName.trim()
            .ifBlank { bundleTitle }
            .ifBlank { headerTitle }
            .ifBlank { runCatching { URI(urlStr).host ?: "Подписка" }.getOrDefault("Подписка") }

        val profilesArr = doc.optJSONArray("profiles")
            ?: throw IllegalArgumentException("OBHOD Bundle не содержит списка profiles")
        val result = mutableListOf<ObhodVpn>()
        var firstError: String? = null

        for (i in 0 until profilesArr.length()) {
            val rawItem = profilesArr.opt(i) ?: continue
            try {
                if (rawItem is String) {
                    val uri = rawItem.trim()
                    if (uri.isEmpty()) continue
                    val parsed = parseSingleUri(uri)
                    if (isNoticeEntry(parsed)) continue
                    result.add(
                        ObhodVpn(
                            name = parsed.name.take(48),
                            protocol = parsed.protocol,
                            host = parsed.host,
                            port = parsed.port,
                            rawConfig = uri,
                            routeMode = routeMode,
                            rules = rules,
                            appPackages = appPackages,
                            subscriptionInfo = userInfo,
                            subUrl = urlStr,
                            groupName = groupTitle,
                        ),
                    )
                    continue
                }
                val item = rawItem as? JSONObject ?: continue
                if (item.has("enabled") && !item.optBoolean("enabled", true)) continue
                val kind = item.optString("type", "").trim().lowercase(Locale.ROOT)
                val customName = item.optString("name", "").trim()

                if ((kind.isEmpty() || kind == "uri") && item.optString("uri", "").isNotBlank()) {
                    val uri = item.optString("uri").trim()
                    val parsed = parseSingleUri(uri)
                    if (isNoticeEntry(parsed)) continue
                    result.add(
                        ObhodVpn(
                            name = customName.ifBlank { parsed.name }.take(48),
                            protocol = parsed.protocol,
                            host = parsed.host,
                            port = parsed.port,
                            rawConfig = uri,
                            routeMode = routeMode,
                            rules = rules,
                            appPackages = appPackages,
                            subscriptionInfo = userInfo,
                            subUrl = urlStr,
                            groupName = groupTitle,
                        ),
                    )
                } else if (kind == "amneziawg" || kind == "awg" || kind == "wireguard") {
                    val cfgText =
                        item.optString("config", "").trim().ifBlank {
                            val b64 = item.optString("config_b64", "").trim()
                            if (b64.isNotBlank()) decodeBase64Flexible(b64) else ""
                        }
                    if (cfgText.isBlank()) continue
                    val parsed = parseWireGuardIni(cfgText, customName)
                    result.add(
                        ObhodVpn(
                            name = customName.ifBlank { parsed.name }.take(48),
                            protocol = parsed.protocol,
                            host = parsed.host,
                            port = parsed.port,
                            rawConfig = cfgText,
                            routeMode = routeMode,
                            rules = rules,
                            appPackages = appPackages,
                            subscriptionInfo = userInfo,
                            subUrl = urlStr,
                            groupName = groupTitle,
                        ),
                    )
                }
            } catch (err: Exception) {
                if (firstError == null) firstError = err.message
            }
        }

        if (result.isEmpty()) {
            throw IllegalArgumentException(firstError ?: "OBHOD Bundle не содержит поддерживаемых серверов для Android")
        }
        val sub = ObhodSubscription(
            url = urlStr,
            name = groupTitle.take(64),
            upload = userInfoMap["upload"] ?: 0L,
            download = userInfoMap["download"] ?: 0L,
            total = userInfoMap["total"] ?: 0L,
            expire = userInfoMap["expire"] ?: 0L,
            updateIntervalHours = intervalHours,
            updatedAt = System.currentTimeMillis() / 1000L,
            supportUrl = supportUrl,
            announceUrl = announceUrl,
            webUrl = webUrl,
        )
        return SubscriptionFetchResult(subscription = sub, vpns = result)
    }

    private fun readBoundedBytes(stream: java.io.InputStream, maxBytes: Int): ByteArray {
        val out = java.io.ByteArrayOutputStream()
        val buf = ByteArray(16 * 1024)
        var total = 0
        while (true) {
            val n = stream.read(buf)
            if (n < 0) break
            total += n
            require(total <= maxBytes) { "Ответ подписки слишком большой" }
            out.write(buf, 0, n)
        }
        return out.toByteArray()
    }

    fun fetchSubscriptionBundle(
        rawUrl: String,
        preferredName: String = "",
        routeMode: VpnRouteMode = VpnRouteMode.ALL,
        rules: List<String> = emptyList(),
        appPackages: List<String> = emptyList(),
        context: Context? = null,
    ): SubscriptionFetchResult {
        val urlStr = unwrapSubscriptionUrl(rawUrl)
        require(urlStr.lowercase(Locale.ROOT).startsWith("https://")) {
            "Поддерживаются только защищённые HTTPS-подписки"
        }
        var conn = openSubscriptionConnection(urlStr, context, forceUnderlying = false)
        val code =
            try {
                conn.responseCode
            } catch (firstErr: Exception) {
                runCatching { conn.disconnect() }
                if (context != null) {
                    conn = openSubscriptionConnection(urlStr, context, forceUnderlying = true)
                    conn.responseCode
                } else {
                    throw firstErr
                }
            }
        try {
            require(code in 200..299) { "Подписка вернула HTTP $code" }
            val rawBytes = conn.inputStream.use { readBoundedBytes(it, 2 * 1024 * 1024) }
            val body = String(rawBytes, Charsets.UTF_8).trim().removePrefix("\uFEFF").trim()
            val subTitle = decodeProfileTitle(conn.getHeaderField("Profile-Title"))
            val rawUserInfo = conn.getHeaderField("Subscription-Userinfo")
            val userInfoMap = parseUserInfoMap(rawUserInfo)
            val userInfo = formatUserInfo(rawUserInfo)
            val intervalHours = conn.getHeaderField("Profile-Update-Interval")?.trim()?.toIntOrNull()?.coerceIn(1, 720) ?: 24
            val supportUrl = conn.getHeaderField("Support-Url")?.trim()?.takeIf { it.startsWith("https://") } ?: ""
            val announceUrl = conn.getHeaderField("Announce-Url")?.trim()?.takeIf { it.startsWith("https://") } ?: ""
            val webUrl = conn.getHeaderField("Profile-Web-Page-Url")?.trim()?.takeIf { it.startsWith("https://") } ?: ""

            if (body.startsWith("{")) {
                val bundleDoc = runCatching { JSONObject(body) }.getOrNull()
                if (bundleDoc != null && bundleDoc.optString("obhod_bundle", "") == "1") {
                    return parseObhodBundleJson(
                        doc = bundleDoc,
                        urlStr = urlStr,
                        preferredName = preferredName,
                        headerTitle = subTitle,
                        headerIntervalHours = intervalHours,
                        userInfoMap = userInfoMap,
                        userInfo = userInfo,
                        supportUrl = supportUrl,
                        announceUrl = announceUrl,
                        webUrl = webUrl,
                        routeMode = routeMode,
                        rules = rules,
                        appPackages = appPackages,
                    )
                }
            }

            val decoded =
                if (extractUriLines(body).isNotEmpty()) {
                    body
                } else {
                    decodeBase64Flexible(body)
                }

            val lines = extractUriLines(decoded)
            require(lines.isNotEmpty()) { "В подписке не найдено ни одного сервера" }
            val result = mutableListOf<ObhodVpn>()
            val notices = mutableListOf<String>()
            var firstError: String? = null
            val groupTitle = preferredName.trim().ifBlank { subTitle }.ifBlank {
                runCatching { URI(urlStr).host ?: "Подписка" }.getOrDefault("Подписка")
            }
            lines.forEachIndexed { idx, line ->
                val parsed = runCatching { parseSingleUri(line) }.getOrElse { err ->
                    if (firstError == null) firstError = err.message
                    return@forEachIndexed
                }
                if (isNoticeEntry(parsed)) {
                    notices.add(parsed.name)
                    return@forEachIndexed
                }
                val finalName =
                    when {
                        subTitle.isNotBlank() && parsed.name == parsed.host -> "$subTitle #${idx + 1}"
                        else -> parsed.name
                    }
                result.add(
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
                        subUrl = urlStr,
                        groupName = groupTitle,
                    ),
                )
            }
            if (result.isEmpty()) {
                if (notices.isNotEmpty()) {
                    throw IllegalArgumentException("Подписка вернула уведомление: ${notices.joinToString(" ").take(280)}")
                }
                throw IllegalArgumentException(firstError ?: "Подписка не содержит поддерживаемых серверов")
            }
            val sub = ObhodSubscription(
                url = urlStr,
                name = groupTitle.take(64),
                upload = userInfoMap["upload"] ?: 0L,
                download = userInfoMap["download"] ?: 0L,
                total = userInfoMap["total"] ?: 0L,
                expire = userInfoMap["expire"] ?: 0L,
                updateIntervalHours = intervalHours,
                updatedAt = System.currentTimeMillis() / 1000L,
                supportUrl = supportUrl,
                announceUrl = announceUrl,
                webUrl = webUrl,
            )
            return SubscriptionFetchResult(subscription = sub, vpns = result)
        } finally {
            conn.disconnect()
        }
    }

    private fun fetchSubscription(
        urlStr: String,
        preferredName: String,
        routeMode: VpnRouteMode,
        rules: List<String>,
        appPackages: List<String>,
        context: Context? = null,
    ): List<ObhodVpn> =
        fetchSubscriptionBundle(urlStr, preferredName, routeMode, rules, appPackages, context).vpns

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

        val trType = (q["type"] ?: "tcp").lowercase(Locale.ROOT).let { if (it == "splithttp") "xhttp" else it }
        val out = JSONObject().apply {
            put("type", "vless")
            put("server", host)
            put("server_port", port)
            put("uuid", uuid)
            val enc = q["encryption"]?.trim() ?: ""
            if (enc.isNotEmpty() && enc != "none") {
                put("encryption", enc)
            }
            if (trType in setOf("tcp", "raw", "", "none")) {
                q["flow"]?.takeIf { it.isNotBlank() }?.let { put("flow", it) }
            }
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
                            if (trType in setOf("tcp", "raw", "", "none")) {
                                put("key_share", "classical")
                            }
                        },
                    )
                }
            }
            out.put("tls", tls)
        }

        applyTransport(
            out = out,
            type = trType,
            path = q["path"] ?: "/",
            host = q["host"] ?: "",
            serviceName = q["serviceName"] ?: "",
            mode = q["mode"] ?: "auto",
            extra = q["extra"] ?: "",
        )

        val protoLabel = if (trType == "xhttp") "VLESS XHTTP" else "VLESS"
        return ParsedEntry(name = name, protocol = protoLabel, host = host, port = port, rawConfig = uriStr, outbounds = listOf(out))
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

    private fun applyTransport(
        out: JSONObject,
        type: String,
        path: String,
        host: String,
        serviceName: String,
        mode: String = "auto",
        extra: String = "",
    ) {
        when (val t = type.lowercase(Locale.ROOT).let { if (it == "splithttp") "xhttp" else it }) {
            "", "tcp", "raw", "none" -> Unit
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
            "xhttp" -> {
                val tr = JSONObject().apply {
                    put("type", "xhttp")
                    val m = mode.trim().lowercase(Locale.ROOT)
                    put("mode", if (m in setOf("auto", "packet-up", "stream-up", "stream-one")) m else "auto")
                    val p = path.trim().ifBlank { "/" }
                    put("path", if (p.startsWith("/")) p else "/$p")
                    if (host.isNotBlank()) put("host", host.trim())
                    if (extra.isNotBlank()) {
                        runCatching { JSONObject(extra.trim()) }.getOrNull()?.let { ex ->
                            ex.optString("xPaddingBytes").takeIf { it.isNotBlank() }?.let { put("x_padding_bytes", it) }
                            if (ex.optBoolean("noGRPCHeader", false)) put("no_grpc_header", true)
                            ex.optString("scMaxEachPostBytes").takeIf { it.isNotBlank() }?.let { put("sc_max_each_post_bytes", it) }
                            ex.optString("scMinPostsIntervalMs").takeIf { it.isNotBlank() }?.let { put("sc_min_posts_interval_ms", it) }
                            ex.optJSONObject("headers")?.takeIf { it.length() > 0 }?.let { put("headers", it) }
                            ex.optJSONObject("xmux")?.let { rawXmux ->
                                val xmux = JSONObject()
                                val pairs = listOf(
                                    "maxConnections" to "max_connections",
                                    "maxConcurrency" to "max_concurrency",
                                    "cMaxReuseTimes" to "c_max_reuse_times",
                                    "hMaxRequestTimes" to "h_max_request_times",
                                    "hMaxReusableSecs" to "h_max_reusable_secs",
                                )
                                for ((src, dst) in pairs) {
                                    val v = rawXmux.opt(src)?.toString()?.trim() ?: ""
                                    if (v.isNotEmpty() && v != "0" && v != "null") xmux.put(dst, v)
                                }
                                val keepAlive = rawXmux.optInt("hKeepAlivePeriod", 0)
                                if (keepAlive > 0) xmux.put("h_keep_alive_period", keepAlive)
                                if (xmux.length() > 0) put("xmux", xmux)
                            }
                        }
                    }
                }
                out.put("transport", tr)
            }
            else -> throw IllegalArgumentException("Транспорт '$t' не поддерживается ядром")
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
