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

    // Background telemetry probe every 2.5s
    LaunchedEffect(Unit) {
        while (isActive) {
            val activeVpn = ObhodStore.state.value.vpns.firstOrNull { it.enabled }
            val probeHost = activeVpn?.host?.takeIf { it.isNotBlank() } ?: "1.1.1.1"
            val probePort = if (activeVpn != null && activeVpn.port > 0) activeVpn.port else 443
            val ms = ObhodMultiCompiler.measureTcpPing(probeHost, probePort, timeoutMs = 2000)
            telemetryHistory.add(ms)
            if (telemetryHistory.size > 40) telemetryHistory.removeAt(0)
            delay(2500L)
        }
    }

    fun applyActiveVpnState(vpns: List<ObhodVpn>, settings: ObhodSettings) {
        scope.launch {
            val hasEnabled = vpns.any { it.enabled }
            if (!hasEnabled) {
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
            val lines = remember(logState.logs) {
                logState.logs.map { "[${it.entry.level.label}] ${it.entry.message}" }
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
                        val results = ObhodMultiCompiler.pingAll(appState.vpns)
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
                            val editTarget = editingVpn
                            if (editTarget != null && parsedList.size == 1) {
                                val updated = parsedList.first().copy(
                                    id = editTarget.id,
                                    enabled = editTarget.enabled,
                                    backupId = editTarget.backupId,
                                    pingMs = editTarget.pingMs,
                                )
                                ObhodStore.upsertVpn(context, updated)
                                if (updated.enabled) {
                                    applyActiveVpnState(ObhodStore.state.value.vpns, ObhodStore.state.value.settings)
                                }
                            } else {
                                ObhodStore.addVpns(context, parsedList)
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
