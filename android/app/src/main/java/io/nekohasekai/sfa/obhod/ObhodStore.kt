package io.nekohasekai.sfa.obhod

import android.content.Context
import android.util.AtomicFile
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

object ObhodStore {
    private const val FILE_NAME = "obhod_v3_state.json"
    private val lock = Any()

    private val _state = MutableStateFlow(ObhodAppState())
    val state: StateFlow<ObhodAppState> = _state.asStateFlow()

    @Volatile
    private var loaded = false

    fun init(context: Context) {
        if (loaded) return
        synchronized(lock) {
            if (loaded) return
            val file = File(context.filesDir, FILE_NAME)
            if (file.isFile) {
                runCatching {
                    val root = JSONObject(file.readText(Charsets.UTF_8))
                    val settings = ObhodSettings.fromJson(root.optJSONObject("settings"))
                    val arr = root.optJSONArray("vpns") ?: JSONArray()
                    val vpns = buildList {
                        for (i in 0 until arr.length()) {
                            arr.optJSONObject(i)?.let { add(ObhodVpn.fromJson(it)) }
                        }
                    }
                    _state.value = ObhodAppState(vpns = vpns, settings = settings)
                }
            }
            loaded = true
        }
    }

    private fun persist(context: Context, next: ObhodAppState) {
        synchronized(lock) {
            _state.value = next
            val root = JSONObject().apply {
                put("version", 3)
                put("settings", next.settings.toJson())
                put("vpns", JSONArray().apply { next.vpns.forEach { put(it.toJson()) } })
            }
            val file = File(context.filesDir, FILE_NAME)
            val atomic = AtomicFile(file)
            val stream = atomic.startWrite()
            try {
                stream.write(root.toString(2).toByteArray(Charsets.UTF_8))
                atomic.finishWrite(stream)
            } catch (e: Exception) {
                atomic.failWrite(stream)
                throw e
            }
        }
    }

    fun updateSettings(context: Context, transform: (ObhodSettings) -> ObhodSettings) {
        init(context)
        val cur = _state.value
        persist(context, cur.copy(settings = transform(cur.settings)))
    }

    fun addVpns(context: Context, items: List<ObhodVpn>) {
        if (items.isEmpty()) return
        init(context)
        val cur = _state.value
        persist(context, cur.copy(vpns = cur.vpns + items))
    }

    fun upsertVpn(context: Context, vpn: ObhodVpn) {
        init(context)
        val cur = _state.value
        val idx = cur.vpns.indexOfFirst { it.id == vpn.id }
        val nextList =
            if (idx >= 0) {
                cur.vpns.toMutableList().also { it[idx] = vpn }
            } else {
                cur.vpns + vpn
            }
        persist(context, cur.copy(vpns = nextList))
    }

    fun updateVpn(context: Context, id: String, transform: (ObhodVpn) -> ObhodVpn) {
        init(context)
        val cur = _state.value
        val nextList = cur.vpns.map { if (it.id == id) transform(it) else it }
        persist(context, cur.copy(vpns = nextList))
    }

    fun deleteVpn(context: Context, id: String) {
        init(context)
        val cur = _state.value
        val nextList =
            cur.vpns
                .filterNot { it.id == id }
                .map { if (it.backupId == id) it.copy(backupId = "") else it }
        persist(context, cur.copy(vpns = nextList))
    }

    fun disableAllVpns(context: Context) {
        init(context)
        val cur = _state.value
        persist(context, cur.copy(vpns = cur.vpns.map { it.copy(enabled = false) }))
    }

    fun updatePings(context: Context, pings: Map<String, Int?>) {
        init(context)
        val cur = _state.value
        val nextList = cur.vpns.map { v -> if (pings.containsKey(v.id)) v.copy(pingMs = pings[v.id]) else v }
        persist(context, cur.copy(vpns = nextList))
    }
}
