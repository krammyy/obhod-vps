package io.nekohasekai.sfa.obhod

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

object ObhodUpdater {
    const val REPO = "krammyy/obhod-vps"
    const val API_URL = "https://api.github.com/repos/$REPO/releases/latest"

    fun parseSemver(tag: String): Triple<Int, Int, Int> {
        val clean = tag.trim().removePrefix("v").removePrefix("V").substringBefore("-")
        val parts = clean.split(".")
        return Triple(
            parts.getOrNull(0)?.toIntOrNull() ?: 0,
            parts.getOrNull(1)?.toIntOrNull() ?: 0,
            parts.getOrNull(2)?.toIntOrNull() ?: 0,
        )
    }

    fun isNewer(latest: String, current: String): Boolean {
        val (l1, l2, l3) = parseSemver(latest)
        val (c1, c2, c3) = parseSemver(current)
        if (l1 != c1) return l1 > c1
        if (l2 != c2) return l2 > c2
        return l3 > c3
    }

    suspend fun checkForUpdate(currentVersion: String): UpdateCheckResult =
        withContext(Dispatchers.IO) {
            val conn = (URL(API_URL).openConnection() as HttpURLConnection).apply {
                connectTimeout = 8000
                readTimeout = 8000
                setRequestProperty("Accept", "application/vnd.github+json")
                setRequestProperty(
                    "User-Agent",
                    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
                )
            }
            try {
                val code = conn.responseCode
                require(code in 200..299) { "GitHub API вернул HTTP $code" }
                val json = JSONObject(conn.inputStream.bufferedReader().use { it.readText() })
                val tag = json.optString("tag_name", "").removePrefix("v").removePrefix("V")
                val htmlUrl = json.optString("html_url", "https://github.com/$REPO/releases")
                val body = json.optString("body", "")
                var apkUrl: String? = null
                val assets = json.optJSONArray("assets")
                if (assets != null) {
                    for (i in 0 until assets.length()) {
                        val a = assets.optJSONObject(i) ?: continue
                        val name = a.optString("name", "")
                        if (name.endsWith(".apk", ignoreCase = true)) {
                            apkUrl = a.optString("browser_download_url")
                            break
                        }
                    }
                }
                UpdateCheckResult(
                    available = tag.isNotBlank() && isNewer(tag, currentVersion),
                    current = currentVersion,
                    latest = tag.ifBlank { currentVersion },
                    releaseUrl = htmlUrl,
                    apkUrl = apkUrl,
                    notes = body,
                )
            } finally {
                conn.disconnect()
            }
        }
}
