package io.nekohasekai.sfa.compose.obhod

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.keyframes
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.clipRect
import kotlinx.coroutines.isActive
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.nekohasekai.sfa.BuildConfig
import io.nekohasekai.sfa.R
import io.nekohasekai.sfa.constant.Status
import io.nekohasekai.sfa.obhod.ObhodCustomGroup
import io.nekohasekai.sfa.obhod.ObhodSubscription
import io.nekohasekai.sfa.obhod.ObhodVpn
import io.nekohasekai.sfa.obhod.VpnRouteMode
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.roundToInt

@Composable
fun ObhodMainScreen(
    vpns: List<ObhodVpn>,
    subscriptions: List<ObhodSubscription> = emptyList(),
    customGroups: List<ObhodCustomGroup> = emptyList(),
    serviceStatus: Status,
    telemetryHistory: List<Int?>,
    exitIp: String = "",
    exitLoc: String = "",
    sessionSec: Long = 0L,
    sessionRxBytes: Long = 0L,
    sessionTxBytes: Long = 0L,
    dnsServer: String = "1.1.1.1",
    isPinging: Boolean,
    refreshingSubs: Set<String> = emptySet(),
    onOpenSettings: () -> Unit,
    onSaveCustomGroup: (groupId: String?, name: String, autoSelect: Boolean, memberIds: Set<String>) -> Unit = { _, _, _, _ -> },
    onDeleteCustomGroup: (groupId: String, deleteMembers: Boolean) -> Unit = { _, _ -> },
    onPingAll: () -> Unit,
    onPingGroup: (String) -> Unit = {},
    onRefreshSubscription: (String) -> Unit = {},
    onDeleteSubscription: (String) -> Unit = {},
    onOpenUrl: (String) -> Unit = {},
    onAddVpn: () -> Unit,
    onToggleVpn: (ObhodVpn, Boolean) -> Unit,
    onSelectBackup: (ObhodVpn, String) -> Unit,
    onEditVpn: (ObhodVpn) -> Unit,
    onDeleteVpn: (ObhodVpn) -> Unit,
    onDisconnectAll: () -> Unit,
) {
    val c = LocalObhodColors.current
    val activeVpns = remember(vpns) { vpns.filter { it.enabled } }
    val activeCount = activeVpns.size
    val strictKsActive = vpns.any { !it.enabled && it.killSwitch && it.killSwitchStrictWhenOff }
    val anyKsActive = activeVpns.any { it.killSwitch } || strictKsActive
    var groupDialogOpen by remember { mutableStateOf(false) }
    var editingGroup by remember { mutableStateOf<ObhodCustomGroup?>(null) }

    val statusLine =
        when (serviceStatus) {
            Status.Started ->
                when {
                    activeCount > 0 && activeCount % 10 == 1 && activeCount % 100 != 11 ->
                        "Подключен · $activeCount VPN"
                    activeCount > 0 ->
                        "Подключено · $activeCount VPN"
                    strictKsActive ->
                        "Kill Switch активен"
                    else ->
                        "Подключено"
                }
            Status.Starting -> "Подключение…"
            Status.Stopping -> "Отключение…"
            else -> "Все VPN выключены"
        }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(c.bg)
            .statusBarsPadding()
            .navigationBarsPadding()
            .padding(horizontal = 16.dp),
    ) {
        // Top Header
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(top = 12.dp, bottom = 12.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.weight(1f),
            ) {
                Image(
                    painter = painterResource(id = R.drawable.obhod_icon),
                    contentDescription = "OBHOD",
                    contentScale = ContentScale.Crop,
                    modifier = Modifier
                        .size(48.dp)
                        .clip(RoundedCornerShape(10.dp))
                        .border(1.dp, c.border, RoundedCornerShape(10.dp)),
                )
                Spacer(Modifier.width(12.dp))
                Column {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            text = "OBHOD",
                            color = c.text,
                            fontSize = 20.sp,
                            fontWeight = FontWeight.Bold,
                            letterSpacing = 0.5.sp,
                        )
                        Spacer(Modifier.width(8.dp))
                        Box(
                            modifier = Modifier
                                .clip(RoundedCornerShape(6.dp))
                                .background(c.elevated)
                                .border(1.dp, c.border, RoundedCornerShape(6.dp))
                                .padding(horizontal = 6.dp, vertical = 2.dp),
                        ) {
                            Text(
                                text = "v${BuildConfig.VERSION_NAME}",
                                color = c.textMuted,
                                fontSize = 10.sp,
                                fontFamily = FontFamily.Monospace,
                            )
                        }
                    }
                    Spacer(Modifier.height(2.dp))
                    Text(
                        text = statusLine,
                        color = c.textMuted,
                        fontSize = 11.sp,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
            Spacer(Modifier.width(8.dp))
            ObhodButton(text = "Настройки", primary = false, onClick = onOpenSettings)
        }

        // Extended Telemetry Card
        TelemetryCard(
            history = telemetryHistory,
            serviceStatus = serviceStatus,
            activeVpns = activeVpns,
            strictKsActive = strictKsActive,
            anyKsActive = anyKsActive,
            exitIp = exitIp,
            exitLoc = exitLoc,
            sessionSec = sessionSec,
            sessionRxBytes = sessionRxBytes,
            sessionTxBytes = sessionTxBytes,
            dnsServer = dnsServer,
        )

        Spacer(Modifier.height(14.dp))

        // Section Header: Список VPN + square 32dp vector ping icon | compact 32dp + Группа + Добавить
        val spinInf = rememberInfiniteTransition(label = "pingSpin")
        val spinDeg by spinInf.animateFloat(
            initialValue = 0f,
            targetValue = 360f,
            animationSpec = infiniteRepeatable(
                animation = tween(durationMillis = 780, easing = LinearEasing),
                repeatMode = RepeatMode.Restart,
            ),
            label = "pingSpinDeg",
        )
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Text(
                    text = "Список VPN",
                    color = c.text,
                    fontSize = 15.sp,
                    fontWeight = FontWeight.Bold,
                )
                Box(
                    modifier = Modifier
                        .size(32.dp)
                        .clip(RoundedCornerShape(8.dp))
                        .background(c.elevated)
                        .border(1.dp, c.borderStrong, RoundedCornerShape(8.dp))
                        .clickable(enabled = !isPinging && vpns.isNotEmpty(), onClick = onPingAll),
                    contentAlignment = Alignment.Center,
                ) {
                    val icoColor = if (isPinging) c.text else c.textMuted
                    Canvas(
                        modifier = Modifier
                            .size(15.dp)
                            .rotate(if (isPinging) spinDeg else 0f),
                    ) {
                        val sw = 1.85.dp.toPx()
                        val pad = sw / 2f + 0.6.dp.toPx()
                        val arcSize = Size(size.width - pad * 2f, size.height - pad * 2f)
                        drawArc(
                            color = icoColor,
                            startAngle = -55f,
                            sweepAngle = 295f,
                            useCenter = false,
                            topLeft = Offset(pad, pad),
                            size = arcSize,
                            style = Stroke(width = sw, cap = StrokeCap.Round),
                        )
                        // Crisp arrowhead at top-right of the arc
                        val tipX = size.width - pad
                        val tipY = pad + arcSize.height * 0.28f
                        val arrowLen = 3.8.dp.toPx()
                        val arrowPath = Path().apply {
                            moveTo(tipX, tipY - arrowLen)
                            lineTo(tipX, tipY)
                            lineTo(tipX - arrowLen, tipY)
                        }
                        drawPath(
                            path = arrowPath,
                            color = icoColor,
                            style = Stroke(width = sw, cap = StrokeCap.Round, join = StrokeJoin.Round),
                        )
                    }
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                ObhodCompactButton(
                    text = "+ Группа",
                    primary = false,
                    onClick = {
                        editingGroup = null
                        groupDialogOpen = true
                    },
                )
                ObhodCompactButton(
                    text = "+ Добавить",
                    primary = true,
                    onClick = onAddVpn,
                )
            }
        }

        Spacer(Modifier.height(10.dp))

        // VPN List
        if (vpns.isEmpty() && customGroups.isEmpty()) {
            ObhodCard {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(vertical = 20.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    Text(
                        text = "VPN пока не добавлены",
                        color = c.text,
                        fontSize = 14.sp,
                        fontWeight = FontWeight.Medium,
                    )
                    Spacer(Modifier.height(4.dp))
                    Text(
                        text = "Нажми «+ Добавить», чтобы вставить ссылку, подписку, конфиг или отсканировать QR-код.",
                        color = c.textMuted,
                        fontSize = 12.sp,
                        lineHeight = 17.sp,
                    )
                }
            }
        } else {
            val standalone = remember(vpns) { vpns.filter { it.subUrl.isBlank() } }
            val subsByUrl = remember(subscriptions) { subscriptions.associateBy { it.url } }
            val customById = remember(customGroups) { customGroups.associateBy { it.id } }
            val allGroups = remember(vpns, customGroups) {
                val order = mutableListOf<String>()
                val map = LinkedHashMap<String, MutableList<ObhodVpn>>()
                customGroups.forEach { g ->
                    if (!map.containsKey(g.id)) {
                        order.add(g.id)
                        map[g.id] = mutableListOf()
                    }
                }
                vpns.filter { it.subUrl.isNotBlank() }.forEach { v ->
                    if (!map.containsKey(v.subUrl)) {
                        order.add(v.subUrl)
                        map[v.subUrl] = mutableListOf()
                    }
                    map[v.subUrl]?.add(v)
                }
                order.map { key -> key to (map[key] ?: emptyList()) }
            }
            var collapsedGroups by remember { mutableStateOf<Set<String>>(emptySet()) }
            var expandedLists by remember { mutableStateOf<Set<String>>(emptySet()) }

            LazyColumn(
                modifier = Modifier.weight(1f),
                contentPadding = PaddingValues(bottom = 16.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                items(standalone, key = { it.id }) { vpn ->
                    VpnItemCard(
                        vpn = vpn,
                        allVpns = vpns,
                        onToggle = { onToggleVpn(vpn, it) },
                        onSelectBackup = { onSelectBackup(vpn, it) },
                        onEdit = { onEditVpn(vpn) },
                        onDelete = { onDeleteVpn(vpn) },
                    )
                }
                items(allGroups, key = { "grp_${it.first}" }) { (groupKey, members) ->
                    val collapsed = groupKey in collapsedGroups
                    val showAllNodes = groupKey in expandedLists
                    val customMeta = customById[groupKey]
                    CompactGroupCard(
                        groupKey = groupKey,
                        subMeta = subsByUrl[groupKey],
                        customMeta = customMeta,
                        members = members,
                        collapsed = collapsed,
                        showAllNodes = showAllNodes,
                        isRefreshing = groupKey in refreshingSubs,
                        onToggleCollapse = {
                            collapsedGroups = if (collapsed) collapsedGroups - groupKey else collapsedGroups + groupKey
                        },
                        onToggleShowAll = {
                            expandedLists = if (showAllNodes) expandedLists - groupKey else expandedLists + groupKey
                        },
                        onRefresh = { onRefreshSubscription(groupKey) },
                        onPingGroup = { onPingGroup(groupKey) },
                        onEditGroup = {
                            if (customMeta != null) {
                                editingGroup = customMeta
                                groupDialogOpen = true
                            }
                        },
                        onUngroupCustom = { onDeleteCustomGroup(groupKey, false) },
                        onDeleteGroup = {
                            if (customMeta != null) {
                                onDeleteCustomGroup(groupKey, true)
                            } else {
                                onDeleteSubscription(groupKey)
                            }
                        },
                        onOpenUrl = onOpenUrl,
                        onToggleVpn = onToggleVpn,
                        onEditVpn = onEditVpn,
                    )
                }
            }
        }
    }

    if (groupDialogOpen) {
        CustomGroupDialog(
            initial = editingGroup,
            vpns = vpns,
            onDismiss = {
                groupDialogOpen = false
                editingGroup = null
            },
            onSave = { gid, name, autoSelect, memberIds ->
                onSaveCustomGroup(gid, name, autoSelect, memberIds)
                groupDialogOpen = false
                editingGroup = null
            },
        )
    }
}

private fun formatUptime(sec: Long): String {
    val s = sec.coerceAtLeast(0L)
    val h = s / 3600L
    val m = (s % 3600L) / 60L
    val rem = s % 60L
    return String.format("%02d:%02d:%02d", h, m, rem)
}

@Composable
private fun TelemetryCard(
    history: List<Int?>,
    serviceStatus: Status,
    activeVpns: List<ObhodVpn>,
    strictKsActive: Boolean,
    anyKsActive: Boolean,
    exitIp: String,
    exitLoc: String,
    sessionSec: Long,
    sessionRxBytes: Long,
    sessionTxBytes: Long,
    dnsServer: String,
) {
    val c = LocalObhodColors.current
    var expanded by remember { mutableStateOf(false) }
    var maskIp by remember { mutableStateOf(false) }

    val valid = history.filterNotNull()
    val latest = valid.lastOrNull()
    val avg = if (valid.isNotEmpty()) valid.average().roundToInt() else null
    val jitter =
        if (valid.size >= 2) {
            valid.zipWithNext { a, b -> abs(a - b) }.average().roundToInt()
        } else {
            0
        }
    val lossPct =
        if (history.isNotEmpty()) {
            ((history.count { it == null }.toDouble() / history.size) * 100.0).roundToInt()
        } else {
            0
        }
    val tunActive = serviceStatus == Status.Started
    val anyOn = activeVpns.isNotEmpty() && tunActive

    val activeFactor by animateFloatAsState(
        targetValue = if (tunActive) 1f else 0f,
        animationSpec = tween(durationMillis = 480, easing = FastOutSlowInEasing),
        label = "telemetryActiveFactor",
    )
    val inf = rememberInfiniteTransition(label = "heartbeat")
    val beatScale by inf.animateFloat(
        initialValue = 1f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(
            animation = keyframes {
                durationMillis = 1500
                1.0f at 0
                1.14f at 190
                0.98f at 350
                1.08f at 520
                1.0f at 760
                1.0f at 1500
            },
            repeatMode = RepeatMode.Restart,
        ),
        label = "beatScale",
    )
    val haloProgress by inf.animateFloat(
        initialValue = 0f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(
            animation = keyframes {
                durationMillis = 1500
                0f at 0
                0.65f at 260
                1f at 720
                1f at 1500
            },
            repeatMode = RepeatMode.Restart,
        ),
        label = "haloProgress",
    )

    val displayIp = if (exitIp.isBlank()) "—" else if (maskIp) "•••.•••.•••.•••" else exitIp
    val displayLoc = exitLoc.ifBlank { if (anyOn) "VPN" else "NET" }
    val firstActive = activeVpns.firstOrNull()
    val routeLabel = when {
        !anyOn -> if (strictKsActive) "· Kill Switch" else "· напрямую"
        firstActive?.isAutoSelect == true -> "· ${firstActive.groupName.ifBlank { "Авто выбор" }}"
        firstActive != null -> "· ${firstActive.name}${if (activeVpns.size > 1) " +${activeVpns.size - 1}" else ""}"
        else -> "· TUN активен"
    }

    // Smooth 60-FPS sliding telemetry state (1-interval lookahead buffer)
    val sampleIntervalMs = 2500f
    var lastArrivalNanos by remember { mutableLongStateOf(System.nanoTime()) }
    var slideT by remember { mutableFloatStateOf(1f) }
    var smoothMax by remember { mutableFloatStateOf(120f) }
    var smoothAvg by remember { mutableFloatStateOf(0f) }

    val historySig = remember(valid) {
        "${valid.size}:${valid.takeLast(4).joinToString(",")}"
    }
    LaunchedEffect(historySig) {
        lastArrivalNanos = System.nanoTime()
        slideT = 0f
    }
    LaunchedEffect(valid.size >= 2) {
        if (valid.size < 2) return@LaunchedEffect
        while (isActive) {
            withFrameNanos { frameNanos ->
                val elapsedMs = (frameNanos - lastArrivalNanos) / 1_000_000f
                slideT = (elapsedMs / sampleIntervalMs).coerceIn(0f, 1f)
                val targetMax = max(80, valid.maxOrNull() ?: 80) * 1.18f
                val targetAvg = (avg ?: 0).toFloat()
                if (smoothAvg <= 0f) {
                    smoothMax = targetMax
                    smoothAvg = targetAvg
                } else {
                    smoothMax += (targetMax - smoothMax) * 0.08f
                    smoothAvg += (targetAvg - smoothAvg) * 0.08f
                }
            }
        }
    }

    val liveDisplayPing = if (valid.size >= 2) {
        val prevV = valid[valid.size - 2].toFloat()
        val nextV = valid.last().toFloat()
        (prevV + (nextV - prevV) * slideT).roundToInt()
    } else {
        latest
    }

    ObhodCard {
        // Row 1: Dot + Headline + Details toggle
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Canvas(modifier = Modifier.size(16.dp)) {
                    val center = Offset(size.width / 2f, size.height / 2f)
                    val baseR = 3.6.dp.toPx()
                    val scale = 1f + (beatScale - 1f) * activeFactor
                    val dotColor = if (activeFactor > 0.05f) {
                        c.accentBg.copy(alpha = 0.35f + 0.65f * activeFactor)
                    } else {
                        c.textMuted.copy(alpha = 0.55f)
                    }
                    if (activeFactor > 0.01f) {
                        val glowR = baseR * 2.15f
                        drawCircle(
                            brush = Brush.radialGradient(
                                colors = listOf(
                                    c.accentBg.copy(alpha = 0.32f * activeFactor),
                                    Color.Transparent,
                                ),
                                center = center,
                                radius = glowR,
                            ),
                            radius = glowR,
                            center = center,
                        )
                        val haloAlpha = (1f - haloProgress) * 0.34f * activeFactor
                        if (haloAlpha > 0.005f) {
                            drawCircle(
                                color = c.accentBg.copy(alpha = haloAlpha),
                                radius = baseR * (1f + haloProgress * 0.9f),
                                center = center,
                            )
                        }
                    }
                    drawCircle(color = dotColor, radius = baseR * scale, center = center)
                }
                Spacer(Modifier.width(5.dp))
                Text(
                    text = "ТЕЛЕМЕТРИЯ СЕТИ",
                    color = c.textMuted,
                    fontSize = 10.sp,
                    fontWeight = FontWeight.SemiBold,
                    letterSpacing = 0.6.sp,
                )
                Spacer(Modifier.width(8.dp))
                Text(
                    text = if (liveDisplayPing != null) "$liveDisplayPing мс" else "—",
                    color = c.text,
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Bold,
                    fontFamily = FontFamily.Monospace,
                )
            }
            Box(
                modifier = Modifier
                    .clip(RoundedCornerShape(6.dp))
                    .background(c.elevated)
                    .border(1.dp, c.border, RoundedCornerShape(6.dp))
                    .clickable { expanded = !expanded }
                    .padding(horizontal = 8.dp, vertical = 3.dp),
            ) {
                Text(
                    text = if (expanded) "Скрыть ▴" else "Детали ▾",
                    color = c.textMuted,
                    fontSize = 10.sp,
                    fontWeight = FontWeight.Medium,
                )
            }
        }

        Spacer(Modifier.height(3.dp))
        Text(
            text = "ср. ${avg?.let { "$it мс" } ?: "—"} · ±$jitter мс · потери $lossPct%",
            color = c.textMuted,
            fontSize = 11.sp,
            fontFamily = FontFamily.Monospace,
        )

        Spacer(Modifier.height(8.dp))

        // Smooth 60-FPS Bezier Ping Graph with dashed avg baseline, gradient fill, and live endpoint
        val shownMax = if (smoothMax > 1f) smoothMax else max(80, valid.maxOrNull() ?: 80) * 1.18f
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .height(68.dp)
                .clip(RoundedCornerShape(8.dp))
                .background(c.bg)
                .border(1.dp, c.border, RoundedCornerShape(8.dp)),
        ) {
            Canvas(modifier = Modifier.fillMaxSize()) {
                val w = size.width
                val h = size.height
                val padL = 6.dp.toPx()
                val padR = 10.dp.toPx()
                val padTop = 12.dp.toPx()
                val padBot = 7.dp.toPx()
                val plotW = (w - padL - padR).coerceAtLeast(1f)
                val plotH = (h - padTop - padBot).coerceAtLeast(1f)

                // Horizontal subtle grid lines
                listOf(0.25f, 0.5f, 0.75f).forEach { frac ->
                    val y = h * frac
                    drawLine(c.graphGrid, Offset(0f, y), Offset(w, y), strokeWidth = 1f)
                }

                val ptsRaw = valid.takeLast(26)
                if (ptsRaw.size >= 2) {
                    fun valToY(v: Float): Float {
                        val norm = (v / shownMax).coerceIn(0f, 1f)
                        return (h - padBot) - norm * plotH
                    }

                    val prevV = ptsRaw[ptsRaw.size - 2].toFloat()
                    val nextV = ptsRaw.last().toFloat()
                    val curV = prevV + (nextV - prevV) * slideT

                    val slots = (ptsRaw.size - 1).coerceIn(12, 24)
                    val stepX = plotW / (slots - 1).coerceAtLeast(1)
                    val baseCount = ptsRaw.size - 1
                    val pts = buildList(baseCount + 1) {
                        for (i in 0 until baseCount) {
                            val slotFromRight = (baseCount - 1 - i) + slideT
                            val x = padL + plotW - slotFromRight * stepX
                            add(Offset(x, valToY(ptsRaw[i].toFloat())))
                        }
                        add(Offset(padL + plotW, valToY(curV)))
                    }

                    clipRect(left = 0f, top = 0f, right = w, bottom = h) {
                        // Dashed average baseline
                        if (smoothAvg > 0f) {
                            val avgY = valToY(smoothAvg)
                            drawLine(
                                color = c.textMuted.copy(alpha = 0.5f),
                                start = Offset(0f, avgY),
                                end = Offset(w, avgY),
                                strokeWidth = 1.2f,
                                pathEffect = PathEffect.dashPathEffect(floatArrayOf(8f, 8f), 0f),
                            )
                        }

                        val linePath = Path().apply {
                            moveTo(pts.first().x, pts.first().y)
                            for (i in 0 until pts.size - 1) {
                                val midX = (pts[i].x + pts[i + 1].x) / 2f
                                val midY = (pts[i].y + pts[i + 1].y) / 2f
                                quadraticTo(pts[i].x, pts[i].y, midX, midY)
                            }
                            lineTo(pts.last().x, pts.last().y)
                        }

                        val fillPath = Path().apply {
                            moveTo(pts.first().x, h)
                            lineTo(pts.first().x, pts.first().y)
                            for (i in 0 until pts.size - 1) {
                                val midX = (pts[i].x + pts[i + 1].x) / 2f
                                val midY = (pts[i].y + pts[i + 1].y) / 2f
                                quadraticTo(pts[i].x, pts[i].y, midX, midY)
                            }
                            lineTo(pts.last().x, pts.last().y)
                            lineTo(pts.last().x, h)
                            close()
                        }

                        drawPath(
                            path = fillPath,
                            brush = Brush.verticalGradient(
                                colors = listOf(
                                    c.graphLine.copy(alpha = 0.22f),
                                    c.graphLine.copy(alpha = 0.04f),
                                    Color.Transparent,
                                ),
                            ),
                        )
                        drawPath(
                            path = linePath,
                            color = c.graphLine,
                            style = Stroke(width = 2.0.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round),
                        )

                        // Glowing live endpoint
                        val lastPt = pts.last()
                        drawCircle(color = c.graphLine.copy(alpha = 0.24f), radius = 5.5.dp.toPx(), center = lastPt)
                        drawCircle(color = c.graphLine, radius = 2.6.dp.toPx(), center = lastPt)
                    }
                }
            }
            if (valid.size >= 2) {
                Text(
                    text = "${shownMax.roundToInt()} ms",
                    color = c.textMuted,
                    fontSize = 9.sp,
                    fontFamily = FontFamily.Monospace,
                    modifier = Modifier.padding(start = 6.dp, top = 3.dp),
                )
            }
        }

        Spacer(Modifier.height(8.dp))

        // Footer row: Country + clickable Exit IP + active route | session timer
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(
                modifier = Modifier.weight(1f).padding(end = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(5.dp),
            ) {
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(4.dp))
                        .background(c.elevated)
                        .border(1.dp, c.border, RoundedCornerShape(4.dp))
                        .padding(horizontal = 5.dp, vertical = 1.dp),
                ) {
                    Text(
                        text = displayLoc,
                        color = c.text,
                        fontSize = 9.sp,
                        fontWeight = FontWeight.Bold,
                        fontFamily = FontFamily.Monospace,
                    )
                }
                Text(
                    text = displayIp,
                    color = c.text,
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                    maxLines = 1,
                    modifier = Modifier.clickable { if (exitIp.isNotBlank()) maskIp = !maskIp },
                )
                Text(
                    text = routeLabel,
                    color = c.textMuted,
                    fontSize = 11.sp,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            Text(
                text = if (tunActive) formatUptime(sessionSec) else if (strictKsActive) "TUN · KS" else "TUN выкл",
                color = if (tunActive) c.text else c.textMuted,
                fontSize = 11.sp,
                fontFamily = FontFamily.Monospace,
            )
        }

        // Expandable 2x2 Details Grid
        AnimatedVisibility(visible = expanded) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(top = 10.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                HorizontalDivider(color = c.border)
                Spacer(Modifier.height(2.dp))
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    TelemetryDetailCell(
                        label = "ВЫХОДНОЙ IP",
                        value = if (exitLoc.isNotBlank() && exitIp.isNotBlank()) "$displayIp · $exitLoc" else displayIp,
                        modifier = Modifier.weight(1f),
                    )
                    TelemetryDetailCell(
                        label = "ТРАФИК СЕССИИ",
                        value = "↓ ${formatSubBytes(sessionRxBytes)} · ↑ ${formatSubBytes(sessionTxBytes)}",
                        modifier = Modifier.weight(1f),
                    )
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    TelemetryDetailCell(
                        label = "КАЧЕСТВО КАНАЛА",
                        value = "ср. ${avg ?: "—"} мс · ±$jitter мс · $lossPct%",
                        modifier = Modifier.weight(1f),
                    )
                    TelemetryDetailCell(
                        label = "ЗАЩИТА И DNS",
                        value = "DoH $dnsServer${if (anyKsActive) " · KS" else ""}",
                        modifier = Modifier.weight(1f),
                    )
                }
            }
        }
    }
}

@Composable
private fun TelemetryDetailCell(
    label: String,
    value: String,
    modifier: Modifier = Modifier,
) {
    val c = LocalObhodColors.current
    Column(
        modifier = modifier
            .clip(RoundedCornerShape(8.dp))
            .background(c.elevated)
            .border(1.dp, c.border, RoundedCornerShape(8.dp))
            .padding(horizontal = 9.dp, vertical = 7.dp),
    ) {
        Text(
            text = label,
            color = c.textMuted,
            fontSize = 9.sp,
            fontWeight = FontWeight.SemiBold,
            letterSpacing = 0.5.sp,
        )
        Spacer(Modifier.height(2.dp))
        Text(
            text = value,
            color = c.text,
            fontSize = 11.sp,
            fontFamily = FontFamily.Monospace,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
private fun VpnItemCard(
    vpn: ObhodVpn,
    allVpns: List<ObhodVpn>,
    onToggle: (Boolean) -> Unit,
    onSelectBackup: (String) -> Unit,
    onEdit: () -> Unit,
    onDelete: () -> Unit,
) {
    val c = LocalObhodColors.current
    var backupMenuOpen by remember { mutableStateOf(false) }
    val candidates = remember(allVpns, vpn.id) { allVpns.filter { it.id != vpn.id } }
    val backupName = candidates.firstOrNull { it.id == vpn.backupId }?.name ?: "Нет"

    val ruleSummary =
        when (vpn.routeMode) {
            VpnRouteMode.ALL -> "Весь трафик"
            VpnRouteMode.EXCEPT -> "Всё кроме (${vpn.rules.size + vpn.appPackages.size})"
            VpnRouteMode.ONLY -> "Только (${vpn.rules.size + vpn.appPackages.size})"
        }

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .background(c.surface)
            .border(1.dp, if (vpn.enabled) c.borderStrong else c.border, RoundedCornerShape(12.dp))
            .padding(14.dp),
    ) {
        // Row 1: Name + Protocol badge + Toggle
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(modifier = Modifier.weight(1f).padding(end = 10.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        text = vpn.name,
                        color = c.text,
                        fontSize = 15.sp,
                        fontWeight = FontWeight.SemiBold,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f, fill = false),
                    )
                    Spacer(Modifier.width(8.dp))
                    Box(
                        modifier = Modifier
                            .clip(RoundedCornerShape(6.dp))
                            .background(c.chipBg)
                            .border(1.dp, c.border, RoundedCornerShape(6.dp))
                            .padding(horizontal = 6.dp, vertical = 2.dp),
                    ) {
                        Text(
                            text = vpn.protocol,
                            color = c.textMuted,
                            fontSize = 10.sp,
                            fontFamily = FontFamily.Monospace,
                            fontWeight = FontWeight.SemiBold,
                        )
                    }
                    if (vpn.killSwitch) {
                        val strictLocked = !vpn.enabled && vpn.killSwitchStrictWhenOff
                        Spacer(Modifier.width(6.dp))
                        Box(
                            modifier = Modifier
                                .clip(RoundedCornerShape(6.dp))
                                .background(if (strictLocked) c.accentBg else c.chipBg)
                                .border(1.dp, if (strictLocked) c.accentBg else c.border, RoundedCornerShape(6.dp))
                                .padding(horizontal = 6.dp, vertical = 2.dp),
                        ) {
                            Text(
                                text = if (strictLocked) "KS БЛОК" else "KS",
                                color = if (strictLocked) c.accentFg else c.textMuted,
                                fontSize = 10.sp,
                                fontFamily = FontFamily.Monospace,
                                fontWeight = FontWeight.SemiBold,
                            )
                        }
                    }
                }
                Spacer(Modifier.height(4.dp))
                val subtitle =
                    if (vpn.isAutoSelect) {
                        val cnt = allVpns.count { !it.isAutoSelect && it.subUrl == vpn.subUrl }
                        "Лучший пинг · $cnt серверов · $ruleSummary"
                    } else {
                        val extra = if (vpn.subscriptionInfo.isNotBlank() && vpn.subUrl.isBlank()) " · ${vpn.subscriptionInfo}" else ""
                        "${vpn.host}:${vpn.port} · $ruleSummary$extra"
                    }
                Text(
                    text = subtitle,
                    color = c.textMuted,
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                val pingLabel = vpn.pingMs?.let { "$it мс" } ?: "—"
                val underlineColor = if (vpn.enabled) c.borderStrong else c.border
                Text(
                    text = pingLabel,
                    color = if (vpn.enabled) c.text else c.textMuted,
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Monospace,
                    modifier = Modifier
                        .drawBehind {
                            val y = size.height + 2.dp.toPx()
                            drawLine(
                                color = underlineColor,
                                start = Offset(0f, y),
                                end = Offset(size.width, y),
                                strokeWidth = 1.dp.toPx(),
                            )
                        }
                        .padding(bottom = 1.dp),
                )
                Switch(
                    checked = vpn.enabled,
                    onCheckedChange = onToggle,
                    colors = SwitchDefaults.colors(
                        checkedThumbColor = c.accentFg,
                        checkedTrackColor = c.accentBg,
                        uncheckedThumbColor = c.textMuted,
                        uncheckedTrackColor = c.elevated,
                        uncheckedBorderColor = c.borderStrong,
                    ),
                )
            }
        }

        Spacer(Modifier.height(10.dp))

        // Row 2: Backup selector + Edit + Delete
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box {
                Row(
                    modifier = Modifier
                        .clip(RoundedCornerShape(8.dp))
                        .background(c.elevated)
                        .border(1.dp, c.border, RoundedCornerShape(8.dp))
                        .clickable(enabled = candidates.isNotEmpty()) { backupMenuOpen = true }
                        .padding(horizontal = 9.dp, vertical = 6.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        text = "Резерв: $backupName ▾",
                        color = c.textMuted,
                        fontSize = 11.sp,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
                DropdownMenu(
                    expanded = backupMenuOpen,
                    onDismissRequest = { backupMenuOpen = false },
                    modifier = Modifier.background(c.surface),
                ) {
                    DropdownMenuItem(
                        text = { Text("Без резервного", color = c.text, fontSize = 13.sp) },
                        onClick = {
                            backupMenuOpen = false
                            onSelectBackup("")
                        },
                    )
                    candidates.forEach { cand ->
                        DropdownMenuItem(
                            text = { Text("${cand.name} (${cand.protocol})", color = c.text, fontSize = 13.sp) },
                            onClick = {
                                backupMenuOpen = false
                                onSelectBackup(cand.id)
                            },
                        )
                    }
                }
            }

            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                ObhodSmallPill("Изменить") { onEdit() }
                if (vpn.subUrl.isBlank() || vpn.isAutoSelect) {
                    ObhodSmallPill("Удалить") { onDelete() }
                }
            }
        }
    }
}

private fun formatSubBytes(bytes: Long): String {
    val b = bytes.coerceAtLeast(0L).toDouble()
    val gb = 1024.0 * 1024.0 * 1024.0
    val mb = 1024.0 * 1024.0
    val kb = 1024.0
    return when {
        b >= gb -> String.format("%.2f ГБ", b / gb)
        b >= mb -> String.format("%.1f МБ", b / mb)
        b >= kb -> String.format("%.0f КБ", b / kb)
        else -> "$bytes Б"
    }
}

private fun formatSubDaysLeft(expireSec: Long): String {
    if (expireSec <= 0L) return ""
    val diff = expireSec - (System.currentTimeMillis() / 1000L)
    if (diff <= 0L) return "Истёк"
    val days = diff / 86400L
    if (days >= 1L) return "Осталось $days дн."
    val hours = (diff / 3600L).coerceAtLeast(1L)
    return "Осталось $hours ч."
}

private fun shortProtoLabel(proto: String): String =
    when (proto) {
        "VLESS XHTTP" -> "XHTTP"
        "VLESS Reality" -> "Reality"
        "AUTO", "Авто выбор" -> "AUTO"
        else -> proto.ifBlank { "VPN" }
    }

@Composable
private fun CompactGroupCard(
    groupKey: String,
    subMeta: ObhodSubscription?,
    customMeta: ObhodCustomGroup?,
    members: List<ObhodVpn>,
    collapsed: Boolean,
    showAllNodes: Boolean,
    isRefreshing: Boolean,
    onToggleCollapse: () -> Unit,
    onToggleShowAll: () -> Unit,
    onRefresh: () -> Unit,
    onPingGroup: () -> Unit,
    onEditGroup: () -> Unit,
    onUngroupCustom: () -> Unit,
    onDeleteGroup: () -> Unit,
    onOpenUrl: (String) -> Unit,
    onToggleVpn: (ObhodVpn, Boolean) -> Unit,
    onEditVpn: (ObhodVpn) -> Unit,
) {
    val c = LocalObhodColors.current
    val isCustom = customMeta != null
    val autoNode = remember(members) { members.firstOrNull { it.isAutoSelect } }
    val realNodes = remember(members) { members.filterNot { it.isAutoSelect } }
    val realCount = realNodes.size
    val activeCount = remember(members) { members.count { it.enabled } }
    var menuOpen by remember { mutableStateOf(false) }

    val title = customMeta?.name?.takeIf { it.isNotBlank() }
        ?: subMeta?.name?.takeIf { it.isNotBlank() }
        ?: members.firstOrNull()?.groupName?.takeIf { it.isNotBlank() }
        ?: "Группа"
    val intervalH = subMeta?.updateIntervalHours ?: 24
    val usedBytes = (subMeta?.upload ?: 0L) + (subMeta?.download ?: 0L)
    val totalBytes = subMeta?.total ?: 0L
    val daysText = if (isCustom) "" else formatSubDaysLeft(subMeta?.expire ?: 0L).removePrefix("Осталось ")
    val trafficText =
        if (!isCustom && (usedBytes > 0L || totalBytes > 0L)) {
            "${formatSubBytes(usedBytes)} / ${if (totalBytes > 0L) formatSubBytes(totalBytes) else "∞"}"
        } else {
            ""
        }
    val srvWord = when {
        realCount % 10 == 1 && realCount % 100 != 11 -> "сервер"
        realCount % 10 in 2..4 && realCount % 100 !in 12..14 -> "сервера"
        else -> "серверов"
    }
    val metaLine = if (isCustom) {
        "$realCount $srvWord · своя группа"
    } else {
        listOf("$realCount $srvWord", trafficText, daysText).filter { it.isNotBlank() }.joinToString(" · ")
    }

    val chevronRot by animateFloatAsState(
        targetValue = if (collapsed) 0f else 90f,
        animationSpec = tween(durationMillis = 180),
        label = "grpChevron",
    )

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .background(c.surface)
            .border(1.dp, if (activeCount > 0) c.borderStrong else c.border, RoundedCornerShape(12.dp)),
    ) {
        // Collapsible Group Header with ⋮ menu
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .clickable(onClick = onToggleCollapse)
                .padding(horizontal = 13.dp, vertical = 11.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(
                modifier = Modifier.weight(1f).padding(end = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(9.dp),
            ) {
                Text(
                    text = "▸",
                    color = c.textMuted,
                    fontSize = 13.sp,
                    modifier = Modifier.rotate(chevronRot),
                )
                Column(modifier = Modifier.weight(1f)) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(7.dp),
                    ) {
                        Text(
                            text = title,
                            color = c.text,
                            fontSize = 14.sp,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.weight(1f, fill = false),
                        )
                        if (activeCount > 0) {
                            Box(
                                modifier = Modifier
                                    .clip(RoundedCornerShape(4.dp))
                                    .background(c.accentBg)
                                    .padding(horizontal = 6.dp, vertical = 1.dp),
                            ) {
                                Text(
                                    text = if (activeCount > 1) "ВКЛ · $activeCount" else "ВКЛ",
                                    color = c.accentFg,
                                    fontSize = 9.sp,
                                    fontWeight = FontWeight.Bold,
                                    fontFamily = FontFamily.Monospace,
                                )
                            }
                        }
                    }
                    Spacer(Modifier.height(2.dp))
                    Text(
                        text = if (isRefreshing) "Обновление подписки…" else metaLine,
                        color = c.textMuted,
                        fontSize = 11.sp,
                        fontFamily = FontFamily.Monospace,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }

            Box {
                Box(
                    modifier = Modifier
                        .size(28.dp)
                        .clip(RoundedCornerShape(7.dp))
                        .background(c.elevated)
                        .border(1.dp, c.border, RoundedCornerShape(7.dp))
                        .clickable { menuOpen = true },
                    contentAlignment = Alignment.Center,
                ) {
                    Text(text = "⋮", color = c.text, fontSize = 15.sp, fontWeight = FontWeight.Bold)
                }
                DropdownMenu(
                    expanded = menuOpen,
                    onDismissRequest = { menuOpen = false },
                    modifier = Modifier.background(c.surface),
                ) {
                    if (isCustom) {
                        DropdownMenuItem(
                            text = { Text("Пинг группы", color = c.text, fontSize = 13.sp) },
                            onClick = { menuOpen = false; onPingGroup() },
                        )
                        DropdownMenuItem(
                            text = { Text("Настроить группу", color = c.text, fontSize = 13.sp) },
                            onClick = { menuOpen = false; onEditGroup() },
                        )
                        HorizontalDivider(color = c.border)
                        DropdownMenuItem(
                            text = { Text("Расформировать (оставить VPN)", color = c.text, fontSize = 13.sp) },
                            onClick = { menuOpen = false; onUngroupCustom() },
                        )
                        DropdownMenuItem(
                            text = { Text("Удалить группу и VPN", color = c.textMuted, fontSize = 13.sp) },
                            onClick = { menuOpen = false; onDeleteGroup() },
                        )
                    } else {
                        DropdownMenuItem(
                            text = { Text("Обновить подписку", color = c.text, fontSize = 13.sp) },
                            onClick = { menuOpen = false; onRefresh() },
                        )
                        DropdownMenuItem(
                            text = { Text("Пинг группы", color = c.text, fontSize = 13.sp) },
                            onClick = { menuOpen = false; onPingGroup() },
                        )
                        val announceUrl = subMeta?.announceUrl?.takeIf { it.startsWith("https://") }
                        val supportUrl = subMeta?.supportUrl?.takeIf { it.startsWith("https://") }
                        if (announceUrl != null || supportUrl != null) {
                            HorizontalDivider(color = c.border)
                            if (announceUrl != null) {
                                DropdownMenuItem(
                                    text = { Text("Личный кабинет ↗", color = c.text, fontSize = 13.sp) },
                                    onClick = { menuOpen = false; onOpenUrl(announceUrl) },
                                )
                            }
                            if (supportUrl != null) {
                                DropdownMenuItem(
                                    text = { Text("Поддержка ↗", color = c.text, fontSize = 13.sp) },
                                    onClick = { menuOpen = false; onOpenUrl(supportUrl) },
                                )
                            }
                        }
                        HorizontalDivider(color = c.border)
                        DropdownMenuItem(
                            text = { Text("Автообновление: раз в $intervalH ч.", color = c.textMuted, fontSize = 12.sp) },
                            enabled = false,
                            onClick = {},
                        )
                        DropdownMenuItem(
                            text = { Text("Удалить подписку", color = c.textMuted, fontSize = 13.sp) },
                            onClick = { menuOpen = false; onDeleteGroup() },
                        )
                    }
                }
            }
        }

        // Collapsible compact body
        AnimatedVisibility(visible = !collapsed) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(c.bg),
            ) {
                HorizontalDivider(color = c.border)
                if (autoNode != null) {
                    CompactGroupNodeRow(
                        vpn = autoNode,
                        realCount = realCount,
                        onToggle = { onToggleVpn(autoNode, it) },
                        onEdit = { onEditVpn(autoNode) },
                    )
                    HorizontalDivider(color = c.border)
                }
                if (realNodes.isEmpty()) {
                    Text(
                        text = "Группа пуста — нажми «⋮ → Настроить группу».",
                        color = c.textMuted,
                        fontSize = 12.sp,
                        modifier = Modifier.padding(horizontal = 14.dp, vertical = 12.dp),
                    )
                } else {
                    val visibleNodes = if (showAllNodes || realNodes.size <= 4) realNodes else realNodes.take(4)
                    visibleNodes.forEachIndexed { idx, node ->
                        CompactGroupNodeRow(
                            vpn = node,
                            realCount = realCount,
                            onToggle = { onToggleVpn(node, it) },
                            onEdit = { onEditVpn(node) },
                        )
                        if (idx < visibleNodes.lastIndex || realNodes.size > 4) {
                            HorizontalDivider(color = c.border)
                        }
                    }
                    if (realNodes.size > 4) {
                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .clickable(onClick = onToggleShowAll)
                                .padding(vertical = 9.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(
                                text = if (showAllNodes) "Свернуть список" else "Показать все ${realNodes.size} серверов",
                                color = c.textMuted,
                                fontSize = 12.sp,
                                fontWeight = FontWeight.Medium,
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun CompactGroupNodeRow(
    vpn: ObhodVpn,
    realCount: Int,
    onToggle: (Boolean) -> Unit,
    onEdit: () -> Unit,
) {
    val c = LocalObhodColors.current
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .background(if (vpn.enabled) c.elevated else if (vpn.isAutoSelect) c.surface else Color.Transparent)
            .padding(horizontal = 12.dp, vertical = 8.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Row(
            modifier = Modifier.weight(1f).padding(end = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            if (vpn.isAutoSelect) {
                Text(text = "⚡", color = c.text, fontSize = 13.sp)
            }
            Column(modifier = Modifier.weight(1f)) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(5.dp),
                ) {
                    Text(
                        text = vpn.name,
                        color = c.text,
                        fontSize = 13.sp,
                        fontWeight = if (vpn.isAutoSelect || vpn.enabled) FontWeight.SemiBold else FontWeight.Medium,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f, fill = false),
                    )
                    if (!vpn.isAutoSelect) {
                        CompactTag(text = shortProtoLabel(vpn.protocol))
                    }
                    if (vpn.routeMode == VpnRouteMode.ONLY) {
                        CompactTag(text = "Только")
                    } else if (vpn.routeMode == VpnRouteMode.EXCEPT) {
                        CompactTag(text = "Кроме")
                    }
                    if (vpn.killSwitch) {
                        val locked = !vpn.enabled && vpn.killSwitchStrictWhenOff
                        CompactTag(text = if (locked) "KS БЛОК" else "KS", inverted = locked)
                    }
                }
                if (vpn.isAutoSelect) {
                    Text(
                        text = "Лучший пинг · $realCount узлов",
                        color = c.textMuted,
                        fontSize = 11.sp,
                        fontFamily = FontFamily.Monospace,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
        }

        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Text(
                text = vpn.pingMs?.let { "$it мс" } ?: "—",
                color = if (vpn.enabled) c.text else c.textMuted,
                fontSize = 11.sp,
                fontFamily = FontFamily.Monospace,
            )
            Box(
                modifier = Modifier
                    .size(26.dp)
                    .clip(RoundedCornerShape(6.dp))
                    .background(c.surface)
                    .border(1.dp, c.border, RoundedCornerShape(6.dp))
                    .clickable(onClick = onEdit),
                contentAlignment = Alignment.Center,
            ) {
                Text(text = "⚙", color = c.textMuted, fontSize = 12.sp)
            }
            Switch(
                checked = vpn.enabled,
                onCheckedChange = onToggle,
                colors = SwitchDefaults.colors(
                    checkedThumbColor = c.accentFg,
                    checkedTrackColor = c.accentBg,
                    uncheckedThumbColor = c.textMuted,
                    uncheckedTrackColor = c.elevated,
                    uncheckedBorderColor = c.borderStrong,
                ),
            )
        }
    }
}

@Composable
private fun ObhodCompactButton(
    text: String,
    primary: Boolean,
    enabled: Boolean = true,
    onClick: () -> Unit,
) {
    val c = LocalObhodColors.current
    val bg = if (primary) c.accentBg else c.elevated
    val fg = if (primary) c.accentFg else c.text
    val border = if (primary) c.accentBg else c.borderStrong
    Box(
        modifier = Modifier
            .height(32.dp)
            .clip(RoundedCornerShape(8.dp))
            .background(if (enabled) bg else bg.copy(alpha = 0.45f))
            .border(1.dp, border, RoundedCornerShape(8.dp))
            .clickable(enabled = enabled, onClick = onClick)
            .padding(horizontal = 11.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text = text,
            color = if (enabled) fg else fg.copy(alpha = 0.55f),
            fontSize = 12.sp,
            fontWeight = FontWeight.SemiBold,
            maxLines = 1,
        )
    }
}

@Composable
private fun CompactTag(text: String, inverted: Boolean = false) {
    val c = LocalObhodColors.current
    Box(
        modifier = Modifier
            .clip(RoundedCornerShape(4.dp))
            .background(if (inverted) c.accentBg else c.chipBg)
            .border(1.dp, if (inverted) c.accentBg else c.border, RoundedCornerShape(4.dp))
            .padding(horizontal = 5.dp, vertical = 1.dp),
    ) {
        Text(
            text = text,
            color = if (inverted) c.accentFg else c.textMuted,
            fontSize = 9.sp,
            fontFamily = FontFamily.Monospace,
            fontWeight = FontWeight.Medium,
        )
    }
}

@Composable
private fun CustomGroupDialog(
    initial: ObhodCustomGroup?,
    vpns: List<ObhodVpn>,
    onDismiss: () -> Unit,
    onSave: (groupId: String?, name: String, autoSelect: Boolean, memberIds: Set<String>) -> Unit,
) {
    val c = LocalObhodColors.current
    val isEdit = initial != null
    var name by remember(initial) { mutableStateOf(initial?.name ?: "") }
    var autoSelect by remember(initial) { mutableStateOf(initial?.autoSelect ?: true) }
    val candidates = remember(vpns, initial) {
        vpns.filter { v ->
            !v.isAutoSelect && (v.subUrl.isBlank() || v.subUrl == initial?.id || !v.subUrl.startsWith("https://"))
        }
    }
    var selectedIds by remember(initial, vpns) {
        mutableStateOf(
            if (isEdit) {
                candidates.filter { it.subUrl == initial?.id }.map { it.id }.toSet()
            } else {
                emptySet()
            },
        )
    }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 18.dp)
                .clip(RoundedCornerShape(14.dp))
                .background(c.surface)
                .border(1.dp, c.borderStrong, RoundedCornerShape(14.dp))
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = if (isEdit) "Настройка группы" else "Новая группа VPN",
                    color = c.text,
                    fontSize = 15.sp,
                    fontWeight = FontWeight.Bold,
                )
                ObhodSmallPill("✕", onClick = onDismiss)
            }

            OutlinedTextField(
                value = name,
                onValueChange = { name = it },
                label = { Text("Название группы", fontSize = 12.sp) },
                placeholder = { Text("например: Рабочие · Офис", fontSize = 12.sp) },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
                colors = OutlinedTextFieldDefaults.colors(
                    focusedTextColor = c.text,
                    unfocusedTextColor = c.text,
                    focusedBorderColor = c.accentBg,
                    unfocusedBorderColor = c.borderStrong,
                    focusedLabelColor = c.text,
                    unfocusedLabelColor = c.textMuted,
                    cursorColor = c.text,
                ),
            )

            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(10.dp))
                    .background(c.elevated)
                    .border(1.dp, c.border, RoundedCornerShape(10.dp))
                    .padding(horizontal = 12.dp, vertical = 8.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(modifier = Modifier.weight(1f).padding(end = 8.dp)) {
                    Text(
                        text = "Авто выбор (лучший пинг)",
                        color = c.text,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Medium,
                    )
                    Text(
                        text = "Общий узел urltest для серверов группы (2+ VPN)",
                        color = c.textMuted,
                        fontSize = 11.sp,
                    )
                }
                Switch(
                    checked = autoSelect,
                    onCheckedChange = { autoSelect = it },
                    colors = SwitchDefaults.colors(
                        checkedThumbColor = c.accentFg,
                        checkedTrackColor = c.accentBg,
                        uncheckedThumbColor = c.textMuted,
                        uncheckedTrackColor = c.surface,
                        uncheckedBorderColor = c.borderStrong,
                    ),
                )
            }

            Text(
                text = "Серверы в группе",
                color = c.textMuted,
                fontSize = 11.sp,
                fontWeight = FontWeight.SemiBold,
            )

            if (candidates.isEmpty()) {
                Text(
                    text = "Нет доступных ручных VPN.",
                    color = c.textMuted,
                    fontSize = 12.sp,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.fillMaxWidth().padding(vertical = 10.dp),
                )
            } else {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(max = 220.dp)
                        .verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    candidates.forEach { v ->
                        val checked = v.id in selectedIds
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .clip(RoundedCornerShape(8.dp))
                                .background(if (checked) c.elevated else c.bg)
                                .border(1.dp, if (checked) c.accentBg else c.border, RoundedCornerShape(8.dp))
                                .clickable {
                                    selectedIds = if (checked) selectedIds - v.id else selectedIds + v.id
                                }
                                .padding(horizontal = 10.dp, vertical = 9.dp),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Row(
                                modifier = Modifier.weight(1f).padding(end = 8.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                Box(
                                    modifier = Modifier
                                        .size(16.dp)
                                        .clip(RoundedCornerShape(4.dp))
                                        .background(if (checked) c.accentBg else Color.Transparent)
                                        .border(1.dp, if (checked) c.accentBg else c.borderStrong, RoundedCornerShape(4.dp)),
                                    contentAlignment = Alignment.Center,
                                ) {
                                    if (checked) {
                                        Text("✓", color = c.accentFg, fontSize = 10.sp, fontWeight = FontWeight.Bold)
                                    }
                                }
                                Text(
                                    text = v.name,
                                    color = c.text,
                                    fontSize = 13.sp,
                                    fontWeight = FontWeight.Medium,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                            CompactTag(text = shortProtoLabel(v.protocol))
                        }
                    }
                }
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.End,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                ObhodButton(text = "Отмена", primary = false, onClick = onDismiss)
                Spacer(Modifier.width(8.dp))
                ObhodButton(
                    text = "Сохранить",
                    primary = true,
                    enabled = name.isNotBlank(),
                    onClick = { onSave(initial?.id, name.trim(), autoSelect, selectedIds) },
                )
            }
        }
    }
}
