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
                    val subArr = root.optJSONArray("subscriptions") ?: JSONArray()
                    val subs = buildList {
                        for (i in 0 until subArr.length()) {
                            subArr.optJSONObject(i)?.let {
                                val s = ObhodSubscription.fromJson(it)
                                if (s.url.isNotBlank()) add(s)
                            }
                        }
                    }
                    val grpArr = root.optJSONArray("customGroups") ?: JSONArray()
                    val customGroups = buildList {
                        for (i in 0 until grpArr.length()) {
                            grpArr.optJSONObject(i)?.let {
                                val g = ObhodCustomGroup.fromJson(it)
                                if (g.id.isNotBlank()) add(g)
                            }
                        }
                    }
                    _state.value = ObhodAppState(
                        vpns = vpns,
                        subscriptions = subs,
                        customGroups = customGroups,
                        settings = settings,
                    )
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
                put("subscriptions", JSONArray().apply { next.subscriptions.forEach { put(it.toJson()) } })
                put("customGroups", JSONArray().apply { next.customGroups.forEach { put(it.toJson()) } })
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

    fun upsertSubscriptionWithVpns(
        context: Context,
        subscription: ObhodSubscription,
        fetchedVpns: List<ObhodVpn>,
        defaultRouteMode: VpnRouteMode = VpnRouteMode.ALL,
        defaultRules: List<String> = emptyList(),
        defaultApps: List<String> = emptyList(),
        defaultKillSwitch: Boolean = false,
        defaultKillSwitchScope: VpnKillSwitchScope = VpnKillSwitchScope.VPN_RULES,
        defaultKillSwitchStrict: Boolean = false,
        enableAutoIfNone: Boolean = false,
    ) {
        init(context)
        val cur = _state.value
        val subUrl = subscription.url
        val prevGroup = cur.vpns.filter { it.subUrl == subUrl }
        val prevAuto = prevGroup.firstOrNull { it.isAutoSelect }
        val prevByKey = prevGroup.filterNot { it.isAutoSelect }.associateBy { "${it.name}\u0000${it.host}" }
        val prevByName = prevGroup.filterNot { it.isAutoSelect }.associateBy { it.name }
        val keptVpns = cur.vpns.filterNot { it.subUrl == subUrl }
        val anyEnabledBefore = cur.vpns.any { it.enabled }

        val nextGroup = buildList {
            if (fetchedVpns.size >= 2) {
                val baseAuto = ObhodVpn(
                    id = prevAuto?.id ?: java.util.UUID.randomUUID().toString().replace("-", "").take(12),
                    name = "Авто выбор",
                    protocol = "AUTO",
                    host = "auto",
                    port = 0,
                    rawConfig = subUrl,
                    enabled = prevAuto?.enabled ?: (enableAutoIfNone && !anyEnabledBefore),
                    backupId = prevAuto?.backupId ?: "",
                    routeMode = prevAuto?.routeMode ?: defaultRouteMode,
                    rules = prevAuto?.rules ?: defaultRules,
                    appPackages = prevAuto?.appPackages ?: defaultApps,
                    pingMs = prevAuto?.pingMs,
                    killSwitch = prevAuto?.killSwitch ?: defaultKillSwitch,
                    killSwitchScope = prevAuto?.killSwitchScope ?: defaultKillSwitchScope,
                    killSwitchStrictWhenOff = prevAuto?.killSwitchStrictWhenOff ?: defaultKillSwitchStrict,
                    subUrl = subUrl,
                    groupName = subscription.name,
                    isAutoSelect = true,
                )
                add(baseAuto)
            }
            fetchedVpns.forEachIndexed { idx, v ->
                val prev = prevByKey["${v.name}\u0000${v.host}"] ?: prevByName[v.name]
                add(
                    v.copy(
                        id = prev?.id ?: v.id,
                        enabled = prev?.enabled ?: (enableAutoIfNone && fetchedVpns.size == 1 && idx == 0 && !anyEnabledBefore),
                        backupId = prev?.backupId ?: "",
                        routeMode = prev?.routeMode ?: defaultRouteMode,
                        rules = prev?.rules ?: defaultRules,
                        appPackages = prev?.appPackages ?: defaultApps,
                        pingMs = prev?.pingMs,
                        killSwitch = prev?.killSwitch ?: defaultKillSwitch,
                        killSwitchScope = prev?.killSwitchScope ?: defaultKillSwitchScope,
                        killSwitchStrictWhenOff = prev?.killSwitchStrictWhenOff ?: defaultKillSwitchStrict,
                        subUrl = subUrl,
                        groupName = subscription.name,
                        isAutoSelect = false,
                    ),
                )
            }
        }
        val nextSubs = cur.subscriptions.filterNot { it.url == subUrl } + subscription
        persist(context, cur.copy(vpns = keptVpns + nextGroup, subscriptions = nextSubs))
    }

    fun deleteSubscription(context: Context, subUrl: String): Boolean {
        init(context)
        val cur = _state.value
        val removedIds = cur.vpns.filter { it.subUrl == subUrl }.map { it.id }.toSet()
        val wasEnabled = cur.vpns.any { it.subUrl == subUrl && it.enabled }
        val nextVpns = cur.vpns
            .filterNot { it.id in removedIds }
            .map { if (it.backupId in removedIds) it.copy(backupId = "") else it }
        val nextSubs = cur.subscriptions.filterNot { it.url == subUrl }
        persist(context, cur.copy(vpns = nextVpns, subscriptions = nextSubs))
        return wasEnabled
    }

    fun saveCustomGroup(
        context: Context,
        groupId: String?,
        name: String,
        autoSelect: Boolean,
        memberIds: Set<String>,
    ): ObhodCustomGroup {
        init(context)
        val cleanName = name.trim().take(48).ifBlank { "Группа" }
        val gid = groupId?.takeIf { it.startsWith("group:") }
            ?: ("group:" + java.util.UUID.randomUUID().toString().replace("-", "").take(10))
        val cur = _state.value
        val prevAuto = cur.vpns.firstOrNull { it.isAutoSelect && it.subUrl == gid }

        val updatedVpns = cur.vpns
            .filterNot { it.isAutoSelect && it.subUrl == gid }
            .map { v ->
                if (v.isAutoSelect) {
                    v
                } else if (v.id in memberIds && !v.subUrl.startsWith("https://")) {
                    v.copy(subUrl = gid, groupName = cleanName)
                } else if (v.subUrl == gid && v.id !in memberIds) {
                    v.copy(subUrl = "", groupName = "")
                } else {
                    v
                }
            }
            .toMutableList()

        val actualMembers = updatedVpns.filter { !it.isAutoSelect && it.subUrl == gid }
        if (autoSelect && actualMembers.size >= 2) {
            val autoNode = ObhodVpn(
                id = prevAuto?.id ?: java.util.UUID.randomUUID().toString().replace("-", "").take(12),
                name = "Авто выбор",
                protocol = "AUTO",
                host = "auto",
                port = 0,
                rawConfig = gid,
                enabled = prevAuto?.enabled ?: false,
                backupId = prevAuto?.backupId ?: "",
                routeMode = prevAuto?.routeMode ?: VpnRouteMode.ALL,
                rules = prevAuto?.rules ?: emptyList(),
                appPackages = prevAuto?.appPackages ?: emptyList(),
                pingMs = prevAuto?.pingMs,
                killSwitch = prevAuto?.killSwitch ?: false,
                killSwitchScope = prevAuto?.killSwitchScope ?: VpnKillSwitchScope.VPN_RULES,
                killSwitchStrictWhenOff = prevAuto?.killSwitchStrictWhenOff ?: false,
                subUrl = gid,
                groupName = cleanName,
                isAutoSelect = true,
            )
            updatedVpns.add(0, autoNode)
        }

        val entry = ObhodCustomGroup(
            id = gid,
            name = cleanName,
            autoSelect = autoSelect,
            updatedAt = System.currentTimeMillis() / 1000L,
        )
        val nextGroups = cur.customGroups.filterNot { it.id == gid } + entry
        persist(context, cur.copy(vpns = updatedVpns, customGroups = nextGroups))
        return entry
    }

    fun deleteCustomGroup(context: Context, groupId: String, deleteMembers: Boolean): Boolean {
        init(context)
        val cur = _state.value
        val wasEnabled = cur.vpns.any { it.subUrl == groupId && it.enabled }
        val removedIds = buildSet {
            cur.vpns.forEach { v ->
                if (v.subUrl == groupId && (v.isAutoSelect || deleteMembers)) {
                    add(v.id)
                }
            }
        }
        val nextVpns = cur.vpns
            .filterNot { it.id in removedIds }
            .map { v ->
                var out = if (v.backupId in removedIds) v.copy(backupId = "") else v
                if (!deleteMembers && out.subUrl == groupId) {
                    out = out.copy(subUrl = "", groupName = "")
                }
                out
            }
        val nextGroups = cur.customGroups.filterNot { it.id == groupId }
        persist(context, cur.copy(vpns = nextVpns, customGroups = nextGroups))
        return wasEnabled
    }
}
