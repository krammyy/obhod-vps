package io.nekohasekai.sfa.compose.obhod

import android.content.Intent
import android.net.TrafficStats
import android.net.Uri
import android.widget.Toast
import androidx.activity.compose.BackHandler
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import io.nekohasekai.sfa.compose.component.qr.QRScanSheet
import io.nekohasekai.sfa.compose.screen.log.LogViewModel
import io.nekohasekai.sfa.compose.screen.qrscan.QRScanResult
import io.nekohasekai.sfa.constant.Status
import io.nekohasekai.sfa.database.Settings
import io.nekohasekai.sfa.obhod.ObhodMultiCompiler
import io.nekohasekai.sfa.obhod.ObhodProtocolParser
import io.nekohasekai.sfa.obhod.ObhodSettings
import io.nekohasekai.sfa.obhod.ObhodStore
import io.nekohasekai.sfa.obhod.ObhodVpn
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

@Composable
fun ObhodRootApp(
    serviceStatus: Status,
    logViewModel: LogViewModel,
    onStartOrReloadVpn: () -> Unit,
    onStopVpn: () -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()

    LaunchedEffect(Unit) {
        ObhodStore.init(context)
    }

    val appState by ObhodStore.state.collectAsState()
    val logState by logViewModel.uiState.collectAsState()

    var showSettings by remember { mutableStateOf(false) }
    var editorVisible by remember { mutableStateOf(false) }
    var editingVpn by remember { mutableStateOf<ObhodVpn?>(null) }
    var scannedRawOverride by remember { mutableStateOf<String?>(null) }
    var showQrScanner by remember { mutableStateOf(false) }
    var isPinging by remember { mutableStateOf(false) }
    var refreshingSubs by remember { mutableStateOf<Set<String>>(emptySet()) }
    var exitIp by remember { mutableStateOf("") }
    var exitLoc by remember { mutableStateOf("") }
    var sessionSec by remember { mutableStateOf(0L) }
    var sessionRxBytes by remember { mutableStateOf(0L) }
    var sessionTxBytes by remember { mutableStateOf(0L) }

    val telemetryHistory = remember { mutableStateListOf<Int?>() }

    // Background auto-refresh for stale subscriptions once on startup
    LaunchedEffect(Unit) {
        delay(3000L)
        val now = System.currentTimeMillis() / 1000L
        val stale = ObhodStore.state.value.subscriptions.filter { sub ->
            sub.url.startsWith("https://") && (now - sub.updatedAt) >= sub.updateIntervalHours * 3600L
        }
        for (sub in stale) {
            runCatching {
                val bundle = withContext(Dispatchers.IO) {
                    ObhodProtocolParser.fetchSubscriptionBundle(rawUrl = sub.url, context = context)
                }
                ObhodStore.upsertSubscriptionWithVpns(context, bundle.subscription, bundle.vpns)
            }
        }
    }

    // Reset persistent Keep-Alive telemetry socket & refresh Exit IP whenever VPN is active
    LaunchedEffect(serviceStatus) {
        ObhodMultiCompiler.resetTunnelProbe()
        if (serviceStatus == Status.Started) {
            delay(350L)
            val (ip, loc) = ObhodMultiCompiler.probeExitIp(timeoutMs = 2500)
            if (!ip.isNullOrBlank()) {
                exitIp = ip
                exitLoc = loc.orEmpty()
            }
        } else if (serviceStatus == Status.Stopped) {
            exitIp = ""
            exitLoc = ""
        }
    }

    // Session timer & RX/TX traffic counters while tunnel is active
    LaunchedEffect(serviceStatus) {
        if (serviceStatus == Status.Started) {
            sessionSec = 0L
            sessionRxBytes = 0L
            sessionTxBytes = 0L
            var baseRx = TrafficStats.getTotalRxBytes().coerceAtLeast(0L)
            var baseTx = TrafficStats.getTotalTxBytes().coerceAtLeast(0L)
            while (isActive) {
                delay(1000L)
                sessionSec += 1L
                val curRx = TrafficStats.getTotalRxBytes().coerceAtLeast(0L)
                val curTx = TrafficStats.getTotalTxBytes().coerceAtLeast(0L)
                if (curRx >= baseRx) sessionRxBytes = curRx - baseRx else baseRx = curRx
                if (curTx >= baseTx) sessionTxBytes = curTx - baseTx else baseTx = curTx
            }
        } else if (serviceStatus == Status.Stopped) {
            sessionSec = 0L
            sessionRxBytes = 0L
            sessionTxBytes = 0L
        }
    }

    // Background telemetry probe every 2.5s while VPN is active (objective 1-RTT Keep-Alive HTTPS 204)
    LaunchedEffect(serviceStatus) {
        if (serviceStatus != Status.Started) return@LaunchedEffect
        while (isActive) {
            val ms = ObhodMultiCompiler.measureTunnelLatency(timeoutMs = 2500)
            telemetryHistory.add(ms)
            if (telemetryHistory.size > 40) telemetryHistory.removeAt(0)
            delay(2500L)
        }
    }

    fun applyActiveVpnState(vpns: List<ObhodVpn>, settings: ObhodSettings) {
        scope.launch {
            val hasActive = vpns.any { it.enabled || (it.killSwitch && it.killSwitchStrictWhenOff) }
            if (!hasActive) {
                onStopVpn()
                return@launch
            }
            runCatching {
                ObhodMultiCompiler.compileAndActivate(context, vpns, settings)
            }.onSuccess {
                onStartOrReloadVpn()
            }.onFailure { err ->
                withContext(Dispatchers.Main) {
                    Toast.makeText(
                        context,
                        "Ошибка конфига: ${err.message ?: "проверь параметры VPN"}",
                        Toast.LENGTH_LONG,
                    ).show()
                }
            }
        }
    }

    BackHandler(enabled = showSettings) {
        showSettings = false
    }

    ObhodTheme(mode = appState.settings.theme) {
        if (showSettings) {
            val ansiRegex = remember { Regex("\u001B\\[[0-9;]*m") }
            val lines = remember(logState.logs) {
                logState.logs.map {
                    val clean = ansiRegex.replace(it.entry.message, "")
                    "[${it.entry.level.label}] $clean"
                }
            }
            ObhodSettingsScreen(
                settings = appState.settings,
                logLines = lines,
                onThemeChange = { mode ->
                    ObhodStore.updateSettings(context) { it.copy(theme = mode) }
                },
                onSaveSettings = { next ->
                    ObhodStore.updateSettings(context) { next }
                    Settings.startedByUser = next.autoStart
                    if (appState.vpns.any { it.enabled }) {
                        applyActiveVpnState(appState.vpns, next)
                    }
                },
                onClearLogs = { logViewModel.clearLogs() },
                onBack = { showSettings = false },
            )
        } else {
            ObhodMainScreen(
                vpns = appState.vpns,
                subscriptions = appState.subscriptions,
                customGroups = appState.customGroups,
                serviceStatus = serviceStatus,
                telemetryHistory = telemetryHistory.toList(),
                exitIp = exitIp,
                exitLoc = exitLoc,
                sessionSec = sessionSec,
                sessionRxBytes = sessionRxBytes,
                sessionTxBytes = sessionTxBytes,
                dnsServer = appState.settings.dnsServer,
                isPinging = isPinging,
                refreshingSubs = refreshingSubs,
                onOpenSettings = { showSettings = true },
                onSaveCustomGroup = { groupId, name, autoSelect, memberIds ->
                    val entry = ObhodStore.saveCustomGroup(context, groupId, name, autoSelect, memberIds)
                    if (ObhodStore.state.value.vpns.any { it.enabled }) {
                        applyActiveVpnState(ObhodStore.state.value.vpns, ObhodStore.state.value.settings)
                    }
                    Toast.makeText(
                        context,
                        if (groupId != null) "Группа «${entry.name}» обновлена" else "Группа «${entry.name}» создана",
                        Toast.LENGTH_SHORT,
                    ).show()
                },
                onDeleteCustomGroup = { groupId, deleteMembers ->
                    val wasEnabled = ObhodStore.deleteCustomGroup(context, groupId, deleteMembers)
                    if (wasEnabled) {
                        applyActiveVpnState(ObhodStore.state.value.vpns, ObhodStore.state.value.settings)
                    }
                    Toast.makeText(context, "Группа удалена", Toast.LENGTH_SHORT).show()
                },
                onPingAll = {
                    if (isPinging) return@ObhodMainScreen
                    isPinging = true
                    scope.launch {
                        val results = ObhodMultiCompiler.pingAll(appState.vpns, context = context)
                        ObhodStore.updatePings(context, results)
                        isPinging = false
                    }
                },
                onPingGroup = { subUrl ->
                    if (isPinging) return@ObhodMainScreen
                    isPinging = true
                    scope.launch {
                        val members = ObhodStore.state.value.vpns.filter { it.subUrl == subUrl }
                        val results = ObhodMultiCompiler.pingAll(members, context = context)
                        ObhodStore.updatePings(context, results)
                        isPinging = false
                    }
                },
                onRefreshSubscription = { subUrl ->
                    if (subUrl in refreshingSubs) return@ObhodMainScreen
                    refreshingSubs = refreshingSubs + subUrl
                    scope.launch {
                        runCatching {
                            withContext(Dispatchers.IO) {
                                ObhodProtocolParser.fetchSubscriptionBundle(rawUrl = subUrl, context = context)
                            }
                        }.onSuccess { bundle ->
                            ObhodStore.upsertSubscriptionWithVpns(context, bundle.subscription, bundle.vpns)
                            val allNow = ObhodStore.state.value.vpns
                            if (allNow.any { it.subUrl == subUrl && it.enabled }) {
                                applyActiveVpnState(allNow, ObhodStore.state.value.settings)
                            }
                            Toast.makeText(context, "Обновлено: ${bundle.vpns.size} серверов", Toast.LENGTH_SHORT).show()
                        }.onFailure { err ->
                            Toast.makeText(context, err.message ?: "Ошибка обновления подписки", Toast.LENGTH_LONG).show()
                        }
                        refreshingSubs = refreshingSubs - subUrl
                    }
                },
                onDeleteSubscription = { subUrl ->
                    val wasEnabled = ObhodStore.deleteSubscription(context, subUrl)
                    if (wasEnabled) {
                        applyActiveVpnState(ObhodStore.state.value.vpns, ObhodStore.state.value.settings)
                    }
                    Toast.makeText(context, "Подписка удалена", Toast.LENGTH_SHORT).show()
                },
                onOpenUrl = { url ->
                    if (url.startsWith("https://")) {
                        runCatching {
                            context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
                        }
                    }
                },
                onAddVpn = {
                    editingVpn = null
                    scannedRawOverride = null
                    editorVisible = true
                },
                onToggleVpn = { vpn, enabled ->
                    ObhodStore.updateVpn(context, vpn.id) { it.copy(enabled = enabled) }
                    applyActiveVpnState(ObhodStore.state.value.vpns, ObhodStore.state.value.settings)
                },
                onSelectBackup = { vpn, backupId ->
                    ObhodStore.updateVpn(context, vpn.id) { it.copy(backupId = backupId) }
                    if (vpn.enabled) {
                        applyActiveVpnState(ObhodStore.state.value.vpns, ObhodStore.state.value.settings)
                    }
                },
                onEditVpn = { vpn ->
                    editingVpn = vpn
                    scannedRawOverride = null
                    editorVisible = true
                },
                onDeleteVpn = { vpn ->
                    val wasEnabled = vpn.enabled
                    ObhodStore.deleteVpn(context, vpn.id)
                    if (wasEnabled) {
                        applyActiveVpnState(ObhodStore.state.value.vpns, ObhodStore.state.value.settings)
                    }
                },
                onDisconnectAll = {
                    ObhodStore.disableAllVpns(context)
                    onStopVpn()
                },
            )
        }

        if (editorVisible) {
            ObhodVpnEditorDialog(
                initial = editingVpn,
                initialRawOverride = scannedRawOverride,
                onDismiss = {
                    editorVisible = false
                    editingVpn = null
                    scannedRawOverride = null
                },
                onOpenQrScanner = {
                    showQrScanner = true
                },
                onSave = { payload ->
                    scope.launch {
                        val editTarget = editingVpn
                        if (editTarget != null && editTarget.isAutoSelect) {
                            val updated = editTarget.copy(
                                name = payload.name.trim().ifBlank { editTarget.name },
                                routeMode = payload.routeMode,
                                rules = payload.rules,
                                appPackages = payload.appPackages,
                                killSwitch = payload.killSwitch,
                                killSwitchScope = payload.killSwitchScope,
                                killSwitchStrictWhenOff = payload.killSwitchStrictWhenOff,
                            )
                            ObhodStore.upsertVpn(context, updated)
                            val allNow = ObhodStore.state.value.vpns
                            if (updated.enabled || (updated.killSwitch && updated.killSwitchStrictWhenOff) || editTarget.killSwitchStrictWhenOff) {
                                applyActiveVpnState(allNow, ObhodStore.state.value.settings)
                            }
                            editorVisible = false
                            editingVpn = null
                            scannedRawOverride = null
                            Toast.makeText(context, "Настройки «Авто выбора» сохранены", Toast.LENGTH_SHORT).show()
                            return@launch
                        }
                        if (editTarget == null && ObhodProtocolParser.isSubscriptionUrl(payload.rawConfig)) {
                            runCatching {
                                withContext(Dispatchers.IO) {
                                    ObhodProtocolParser.fetchSubscriptionBundle(
                                        rawUrl = payload.rawConfig,
                                        preferredName = payload.name,
                                        routeMode = payload.routeMode,
                                        rules = payload.rules,
                                        appPackages = payload.appPackages,
                                        context = context,
                                    )
                                }
                            }.onSuccess { bundle ->
                                ObhodStore.upsertSubscriptionWithVpns(
                                    context = context,
                                    subscription = bundle.subscription,
                                    fetchedVpns = bundle.vpns,
                                    defaultRouteMode = payload.routeMode,
                                    defaultRules = payload.rules,
                                    defaultApps = payload.appPackages,
                                    defaultKillSwitch = payload.killSwitch,
                                    defaultKillSwitchScope = payload.killSwitchScope,
                                    defaultKillSwitchStrict = payload.killSwitchStrictWhenOff,
                                    enableAutoIfNone = true,
                                )
                                val allNow = ObhodStore.state.value.vpns
                                if (allNow.any { it.enabled || (it.killSwitch && it.killSwitchStrictWhenOff) }) {
                                    applyActiveVpnState(allNow, ObhodStore.state.value.settings)
                                }
                                editorVisible = false
                                editingVpn = null
                                scannedRawOverride = null
                                Toast.makeText(
                                    context,
                                    "Подписка «${bundle.subscription.name}»: ${bundle.vpns.size} серверов",
                                    Toast.LENGTH_SHORT,
                                ).show()
                            }.onFailure { err ->
                                Toast.makeText(
                                    context,
                                    err.message ?: "Не удалось загрузить подписку",
                                    Toast.LENGTH_LONG,
                                ).show()
                            }
                            return@launch
                        }
                        runCatching {
                            withContext(Dispatchers.IO) {
                                ObhodProtocolParser.parseInput(
                                    raw = payload.rawConfig,
                                    preferredName = payload.name,
                                    routeMode = payload.routeMode,
                                    rules = payload.rules,
                                    appPackages = payload.appPackages,
                                    context = context,
                                )
                            }
                        }.onSuccess { parsedList ->
                            val withKs = parsedList.map {
                                it.copy(
                                    killSwitch = payload.killSwitch,
                                    killSwitchScope = payload.killSwitchScope,
                                    killSwitchStrictWhenOff = payload.killSwitchStrictWhenOff,
                                )
                            }
                            if (editTarget != null && withKs.size == 1) {
                                val updated = withKs.first().copy(
                                    id = editTarget.id,
                                    enabled = editTarget.enabled,
                                    backupId = editTarget.backupId,
                                    pingMs = editTarget.pingMs,
                                    subUrl = editTarget.subUrl,
                                    groupName = editTarget.groupName,
                                    isAutoSelect = editTarget.isAutoSelect,
                                )
                                ObhodStore.upsertVpn(context, updated)
                                val allNow = ObhodStore.state.value.vpns
                                if (updated.enabled || (updated.killSwitch && updated.killSwitchStrictWhenOff) || editTarget.killSwitchStrictWhenOff) {
                                    applyActiveVpnState(allNow, ObhodStore.state.value.settings)
                                }
                            } else {
                                ObhodStore.addVpns(context, withKs)
                                if (withKs.any { it.killSwitch && it.killSwitchStrictWhenOff }) {
                                    applyActiveVpnState(ObhodStore.state.value.vpns, ObhodStore.state.value.settings)
                                }
                            }
                            editorVisible = false
                            editingVpn = null
                            scannedRawOverride = null
                            val msg = if (parsedList.size == 1) "VPN сохранён" else "Добавлено серверов: ${parsedList.size}"
                            Toast.makeText(context, msg, Toast.LENGTH_SHORT).show()
                        }.onFailure { err ->
                            Toast.makeText(
                                context,
                                err.message ?: "Не удалось распознать ссылку/конфиг",
                                Toast.LENGTH_LONG,
                            ).show()
                        }
                    }
                },
            )
        }

        if (showQrScanner) {
            QRScanSheet(
                onDismiss = { showQrScanner = false },
                onScanResult = { result ->
                    showQrScanner = false
                    if (result is QRScanResult.RemoteProfile) {
                        scannedRawOverride = result.uri.toString()
                    }
                },
            )
        }
    }
}
