package io.nekohasekai.sfa.compose.obhod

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

    val telemetryHistory = remember { mutableStateListOf<Int?>() }

    // Reset persistent Keep-Alive telemetry socket whenever VPN state changes
    LaunchedEffect(serviceStatus) {
        ObhodMultiCompiler.resetTunnelProbe()
    }

    // Background telemetry probe every 2.5s (objective 1-RTT Keep-Alive HTTP 204)
    LaunchedEffect(Unit) {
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
                serviceStatus = serviceStatus,
                telemetryHistory = telemetryHistory.toList(),
                isPinging = isPinging,
                onOpenSettings = { showSettings = true },
                onPingAll = {
                    if (isPinging) return@ObhodMainScreen
                    isPinging = true
                    scope.launch {
                        val results = ObhodMultiCompiler.pingAll(appState.vpns, context = context)
                        ObhodStore.updatePings(context, results)
                        isPinging = false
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
                        runCatching {
                            withContext(Dispatchers.IO) {
                                ObhodProtocolParser.parseInput(
                                    raw = payload.rawConfig,
                                    preferredName = payload.name,
                                    routeMode = payload.routeMode,
                                    rules = payload.rules,
                                    appPackages = payload.appPackages,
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
                            val editTarget = editingVpn
                            if (editTarget != null && withKs.size == 1) {
                                val updated = withKs.first().copy(
                                    id = editTarget.id,
                                    enabled = editTarget.enabled,
                                    backupId = editTarget.backupId,
                                    pingMs = editTarget.pingMs,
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
