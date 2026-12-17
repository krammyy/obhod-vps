package io.nekohasekai.sfa.compose.obhod

import androidx.compose.animation.core.FastOutSlowInEasing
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
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.nekohasekai.sfa.BuildConfig
import io.nekohasekai.sfa.R
import io.nekohasekai.sfa.constant.Status
import io.nekohasekai.sfa.obhod.ObhodVpn
import io.nekohasekai.sfa.obhod.VpnRouteMode
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.roundToInt

@Composable
fun ObhodMainScreen(
    vpns: List<ObhodVpn>,
    serviceStatus: Status,
    telemetryHistory: List<Int?>,
    isPinging: Boolean,
    onOpenSettings: () -> Unit,
    onPingAll: () -> Unit,
    onAddVpn: () -> Unit,
    onToggleVpn: (ObhodVpn, Boolean) -> Unit,
    onSelectBackup: (ObhodVpn, String) -> Unit,
    onEditVpn: (ObhodVpn) -> Unit,
    onDeleteVpn: (ObhodVpn) -> Unit,
    onDisconnectAll: () -> Unit,
) {
    val c = LocalObhodColors.current
    val activeCount = vpns.count { it.enabled }
    val strictKsActive = vpns.any { !it.enabled && it.killSwitch && it.killSwitchStrictWhenOff }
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
        // Top Header (1:1 spirit with desktop OBHOD v3)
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

        // Telemetry Card
        TelemetryCard(
            history = telemetryHistory,
            serviceStatus = serviceStatus,
        )

        Spacer(Modifier.height(14.dp))

        // Section Header: Список VPN + Пинг всех + Добавить VPN
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = "Список VPN",
                color = c.text,
                fontSize = 15.sp,
                fontWeight = FontWeight.Bold,
            )
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                ObhodButton(
                    text = if (isPinging) "Пинг…" else "Пинг всех",
                    primary = false,
                    enabled = !isPinging && vpns.isNotEmpty(),
                    onClick = onPingAll,
                )
                ObhodButton(
                    text = "+ Добавить",
                    primary = true,
                    onClick = onAddVpn,
                )
            }
        }

        Spacer(Modifier.height(10.dp))

        // VPN List
        if (vpns.isEmpty()) {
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
            LazyColumn(
                modifier = Modifier.weight(1f),
                contentPadding = PaddingValues(bottom = 16.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                items(vpns, key = { it.id }) { vpn ->
                    VpnItemCard(
                        vpn = vpn,
                        allVpns = vpns,
                        onToggle = { onToggleVpn(vpn, it) },
                        onSelectBackup = { onSelectBackup(vpn, it) },
                        onEdit = { onEditVpn(vpn) },
                        onDelete = { onDeleteVpn(vpn) },
                    )
                }
            }
        }
    }
}

@Composable
private fun TelemetryCard(
    history: List<Int?>,
    serviceStatus: Status,
) {
    val c = LocalObhodColors.current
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

    // Smoothly fade heartbeat + glow in/out when VPN turns on/off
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

    ObhodCard {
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

                    // Soft ambient glow + subtle expanding heartbeat halo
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

                    drawCircle(
                        color = dotColor,
                        radius = baseR * scale,
                        center = center,
                    )
                }
                Spacer(Modifier.width(5.dp))
                Text(
                    text = "ТЕЛЕМЕТРИЯ",
                    color = c.textMuted,
                    fontSize = 10.sp,
                    fontWeight = FontWeight.SemiBold,
                    letterSpacing = 0.6.sp,
                )
                Spacer(Modifier.width(8.dp))
                Text(
                    text = if (latest != null) "$latest мс" else "—",
                    color = c.text,
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Bold,
                    fontFamily = FontFamily.Monospace,
                )
            }
            Text(
                text = if (tunActive) "TUN вкл" else "TUN выкл",
                color = if (tunActive) c.text else c.textMuted,
                fontSize = 11.sp,
                fontFamily = FontFamily.Monospace,
            )
        }

        Spacer(Modifier.height(4.dp))
        Text(
            text = "ср. ${avg?.let { "$it мс" } ?: "—"} · ±$jitter мс · потери: $lossPct%",
            color = c.textMuted,
            fontSize = 11.sp,
            fontFamily = FontFamily.Monospace,
        )

        Spacer(Modifier.height(10.dp))

        // Live Monochrome Telemetry Canvas
        Canvas(
            modifier = Modifier
                .fillMaxWidth()
                .height(62.dp)
                .clip(RoundedCornerShape(8.dp))
                .background(c.bg)
                .border(1.dp, c.border, RoundedCornerShape(8.dp)),
        ) {
            val w = size.width
            val h = size.height
            val padY = 10f
            val midY = h / 2f

            // Subtle horizontal grid lines
            drawLine(c.graphGrid, Offset(0f, midY), Offset(w, midY), strokeWidth = 1f)
            drawLine(c.graphGrid, Offset(0f, padY), Offset(w, padY), strokeWidth = 1f)
            drawLine(c.graphGrid, Offset(0f, h - padY), Offset(w, h - padY), strokeWidth = 1f)

            val pts = history.takeLast(30)
            if (pts.size >= 2) {
                val maxVal = max(100, pts.filterNotNull().maxOrNull() ?: 100).toFloat()
                val stepX = w / (pts.size - 1).coerceAtLeast(1)
                val path = Path()
                var started = false
                pts.forEachIndexed { i, v ->
                    if (v != null) {
                        val x = i * stepX
                        val norm = (v.toFloat() / maxVal).coerceIn(0f, 1f)
                        val y = (h - padY) - norm * (h - 2 * padY)
                        if (!started) {
                            path.moveTo(x, y)
                            started = true
                        } else {
                            path.lineTo(x, y)
                        }
                    } else {
                        started = false
                    }
                }
                drawPath(
                    path = path,
                    color = c.graphLine,
                    style = Stroke(width = 2.4f, cap = StrokeCap.Round, join = StrokeJoin.Round),
                )
            }
        }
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
                val extra = if (vpn.subscriptionInfo.isNotBlank()) " · ${vpn.subscriptionInfo}" else ""
                Text(
                    text = "${vpn.host}:${vpn.port} · $ruleSummary$extra",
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
                ObhodSmallPill("Удалить") { onDelete() }
            }
        }
    }
}
