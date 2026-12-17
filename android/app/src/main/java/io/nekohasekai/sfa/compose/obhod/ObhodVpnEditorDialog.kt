package io.nekohasekai.sfa.compose.obhod

import android.content.ClipboardManager
import android.content.Context
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.nekohasekai.sfa.obhod.ObhodVpn
import io.nekohasekai.sfa.obhod.VpnKillSwitchScope
import io.nekohasekai.sfa.obhod.VpnRouteMode

data class VpnEditorPayload(
    val editingId: String?,
    val name: String,
    val rawConfig: String,
    val routeMode: VpnRouteMode,
    val rules: List<String>,
    val appPackages: List<String>,
    val killSwitch: Boolean = false,
    val killSwitchScope: VpnKillSwitchScope = VpnKillSwitchScope.VPN_RULES,
    val killSwitchStrictWhenOff: Boolean = false,
)

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ObhodVpnEditorDialog(
    initial: ObhodVpn?,
    initialRawOverride: String? = null,
    onDismiss: () -> Unit,
    onOpenQrScanner: () -> Unit,
    onSave: (VpnEditorPayload) -> Unit,
) {
    val c = LocalObhodColors.current
    val context = LocalContext.current

    var name by remember(initial?.id) { mutableStateOf(initial?.name ?: "") }
    var rawConfig by remember(initial?.id, initialRawOverride) {
        mutableStateOf(initialRawOverride ?: initial?.rawConfig ?: "")
    }
    var routeMode by remember(initial?.id) { mutableStateOf(initial?.routeMode ?: VpnRouteMode.ALL) }
    var rulesText by remember(initial?.id) { mutableStateOf(initial?.rules?.joinToString("\n") ?: "") }
    var appPackages by remember(initial?.id) { mutableStateOf(initial?.appPackages ?: emptyList()) }
    var killSwitch by remember(initial?.id) { mutableStateOf(initial?.killSwitch ?: false) }
    var killSwitchScope by remember(initial?.id) {
        mutableStateOf(initial?.killSwitchScope ?: VpnKillSwitchScope.VPN_RULES)
    }
    var killSwitchStrictWhenOff by remember(initial?.id) {
        mutableStateOf(initial?.killSwitchStrictWhenOff ?: false)
    }
    var showAppPicker by remember { mutableStateOf(false) }

    val filePicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            runCatching {
                context.contentResolver.openInputStream(uri)?.bufferedReader()?.use { it.readText() }
            }.getOrNull()?.let { content ->
                if (content.isNotBlank()) rawConfig = content.trim()
            }
        }
    }

    val fieldColors = OutlinedTextFieldDefaults.colors(
        focusedBorderColor = c.borderStrong,
        unfocusedBorderColor = c.border,
        focusedTextColor = c.text,
        unfocusedTextColor = c.text,
        focusedContainerColor = c.bg,
        unfocusedContainerColor = c.bg,
    )

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth(0.95f)
                .clip(RoundedCornerShape(14.dp))
                .background(c.surface)
                .border(1.dp, c.border, RoundedCornerShape(14.dp))
                .padding(16.dp)
                .verticalScroll(rememberScrollState()),
        ) {
            // Header
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = if (initial == null) "Добавить VPN" else "Редактировать VPN",
                    color = c.text,
                    fontSize = 17.sp,
                    fontWeight = FontWeight.Bold,
                )
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(8.dp))
                        .background(c.elevated)
                        .border(1.dp, c.border, RoundedCornerShape(8.dp))
                        .clickable(onClick = onDismiss)
                        .padding(horizontal = 10.dp, vertical = 4.dp),
                ) {
                    Text("✕", color = c.text, fontSize = 13.sp)
                }
            }

            Spacer(Modifier.height(14.dp))

            // Section 1: Connection
            Text(
                text = "1. ДАННЫЕ ПОДКЛЮЧЕНИЯ",
                color = c.textMuted,
                fontSize = 11.sp,
                fontWeight = FontWeight.SemiBold,
                letterSpacing = 0.6.sp,
            )
            Spacer(Modifier.height(8.dp))

            Text("Название", color = c.textMuted, fontSize = 12.sp)
            Spacer(Modifier.height(4.dp))
            OutlinedTextField(
                value = name,
                onValueChange = { name = it },
                placeholder = { Text("например: Нидерланды · YouTube", color = c.textMuted, fontSize = 13.sp) },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(10.dp),
                colors = fieldColors,
            )

            Spacer(Modifier.height(10.dp))

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = "Конфиг",
                    color = c.textMuted,
                    fontSize = 12.sp,
                )
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    ObhodSmallPill("Вставить") {
                        val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                        val clip = cm.primaryClip?.getItemAt(0)?.coerceToText(context)?.toString()?.trim()
                        if (!clip.isNullOrBlank()) rawConfig = clip
                    }
                    ObhodSmallPill("QR-код") { onOpenQrScanner() }
                    ObhodSmallPill("Файл") { filePicker.launch(arrayOf("text/*", "application/octet-stream", "*/*")) }
                }
            }
            Spacer(Modifier.height(6.dp))
            OutlinedTextField(
                value = rawConfig,
                onValueChange = { rawConfig = it },
                placeholder = {
                    Text(
                        "vless://, hy2://, trojan://, ss://, vmess://, tuic://, wg://, obhod://, https:// или WireGuard .conf",
                        color = c.textMuted,
                        fontSize = 12.sp,
                    )
                },
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(min = 96.dp, max = 160.dp),
                shape = RoundedCornerShape(10.dp),
                colors = fieldColors,
                textStyle = androidx.compose.ui.text.TextStyle(
                    fontFamily = FontFamily.Monospace,
                    fontSize = 12.sp,
                    color = c.text,
                ),
            )

            Spacer(Modifier.height(16.dp))

            // Section 2: Routing
            Text(
                text = "2. ЧТО ИДЁТ ЧЕРЕЗ ЭТОТ VPN",
                color = c.textMuted,
                fontSize = 11.sp,
                fontWeight = FontWeight.SemiBold,
                letterSpacing = 0.6.sp,
            )
            Spacer(Modifier.height(8.dp))

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                VpnRouteMode.entries.forEach { mode ->
                    val active = routeMode == mode
                    Box(
                        modifier = Modifier
                            .weight(1f)
                            .clip(RoundedCornerShape(9.dp))
                            .background(if (active) c.accentBg else c.elevated)
                            .border(1.dp, if (active) c.accentBg else c.border, RoundedCornerShape(9.dp))
                            .clickable { routeMode = mode }
                            .padding(vertical = 10.dp, horizontal = 4.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(
                            text = mode.labelRu,
                            color = if (active) c.accentFg else c.text,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.SemiBold,
                            textAlign = TextAlign.Center,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                }
            }

            if (routeMode != VpnRouteMode.ALL) {
                Spacer(Modifier.height(10.dp))
                Text(
                    text = if (routeMode == VpnRouteMode.ONLY) {
                        "Домены / IP / подсети"
                    } else {
                        "Исключения: домены / IP (пойдут напрямую)"
                    },
                    color = c.textMuted,
                    fontSize = 12.sp,
                )
                Spacer(Modifier.height(4.dp))
                OutlinedTextField(
                    value = rulesText,
                    onValueChange = { rulesText = it },
                    placeholder = { Text("youtube.com, 10.20.0.0/16, discord.com", color = c.textMuted, fontSize = 12.sp) },
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(min = 70.dp, max = 120.dp),
                    shape = RoundedCornerShape(10.dp),
                    colors = fieldColors,
                    textStyle = androidx.compose.ui.text.TextStyle(
                        fontFamily = FontFamily.Monospace,
                        fontSize = 12.sp,
                        color = c.text,
                    ),
                )

                if (appPackages.isNotEmpty()) {
                    Spacer(Modifier.height(8.dp))
                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        appPackages.forEach { pkg ->
                            Box(
                                modifier = Modifier
                                    .clip(RoundedCornerShape(7.dp))
                                    .background(c.chipBg)
                                    .border(1.dp, c.border, RoundedCornerShape(7.dp))
                                    .clickable { appPackages = appPackages - pkg }
                                    .padding(horizontal = 8.dp, vertical = 4.dp),
                            ) {
                                Text(
                                    text = "$pkg ✕",
                                    color = c.text,
                                    fontSize = 11.sp,
                                    fontFamily = FontFamily.Monospace,
                                )
                            }
                        }
                    }
                }
            }

            Spacer(Modifier.height(16.dp))

            // Section 3: Per-VPN Kill Switch
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(modifier = Modifier.weight(1f).padding(end = 10.dp)) {
                    Text(
                        text = "3. KILL SWITCH ДЛЯ ЭТОГО VPN",
                        color = c.textMuted,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.SemiBold,
                        letterSpacing = 0.6.sp,
                    )
                    Spacer(Modifier.height(3.dp))
                    Text(
                        text = "При обрыве блокирует утечку, не затрагивая другие VPN",
                        color = c.textMuted,
                        fontSize = 11.sp,
                        lineHeight = 14.sp,
                    )
                }
                Switch(
                    checked = killSwitch,
                    onCheckedChange = { killSwitch = it },
                    colors = SwitchDefaults.colors(
                        checkedThumbColor = c.accentFg,
                        checkedTrackColor = c.accentBg,
                        uncheckedThumbColor = c.textMuted,
                        uncheckedTrackColor = c.elevated,
                        uncheckedBorderColor = c.borderStrong,
                    ),
                )
            }

            AnimatedVisibility(
                visible = killSwitch,
                enter = fadeIn() + expandVertically(),
                exit = fadeOut() + shrinkVertically(),
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(top = 10.dp)
                        .clip(RoundedCornerShape(10.dp))
                        .background(c.bg)
                        .border(1.dp, c.border, RoundedCornerShape(10.dp))
                        .padding(12.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Text(
                        text = "Что блокировать при сбое:",
                        color = c.textMuted,
                        fontSize = 11.sp,
                    )
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        listOf(VpnKillSwitchScope.ALL, VpnKillSwitchScope.VPN_RULES).forEach { scope ->
                            val active = killSwitchScope == scope
                            Box(
                                modifier = Modifier
                                    .weight(1f)
                                    .clip(RoundedCornerShape(9.dp))
                                    .background(if (active) c.accentBg else c.elevated)
                                    .border(1.dp, if (active) c.accentBg else c.border, RoundedCornerShape(9.dp))
                                    .clickable { killSwitchScope = scope }
                                    .padding(vertical = 9.dp, horizontal = 6.dp),
                                contentAlignment = Alignment.Center,
                            ) {
                                Text(
                                    text = scope.labelRu,
                                    color = if (active) c.accentFg else c.text,
                                    fontSize = 12.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    maxLines = 1,
                                    softWrap = false,
                                )
                            }
                        }
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(modifier = Modifier.weight(1f).padding(end = 10.dp)) {
                            Text(
                                text = "Блокировать, пока VPN выкл",
                                color = c.text,
                                fontSize = 12.sp,
                                fontWeight = FontWeight.Medium,
                            )
                            Text(
                                text = "Zero-leak: не пускать в сеть даже при ручном выключении",
                                color = c.textMuted,
                                fontSize = 10.sp,
                                lineHeight = 13.sp,
                            )
                        }
                        Switch(
                            checked = killSwitchStrictWhenOff,
                            onCheckedChange = { killSwitchStrictWhenOff = it },
                            colors = SwitchDefaults.colors(
                                checkedThumbColor = c.accentFg,
                                checkedTrackColor = c.accentBg,
                                uncheckedThumbColor = c.textMuted,
                                uncheckedTrackColor = c.elevated,
                                uncheckedBorderColor = c.borderStrong,
                            ),
                        )
                    }

                    val whenTxt = if (killSwitchStrictWhenOff) "При обрыве или выключении" else "При обрыве"
                    val whatTxt = if (killSwitchScope == VpnKillSwitchScope.ALL) {
                        "блокируется весь интернет (кроме LAN)."
                    } else {
                        "блокируется только трафик этого VPN (остальные VPN работают штатно)."
                    }
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(8.dp))
                            .background(c.elevated)
                            .padding(horizontal = 10.dp, vertical = 7.dp),
                    ) {
                        Text(
                            text = "$whenTxt $whatTxt",
                            color = c.textMuted,
                            fontSize = 11.sp,
                            lineHeight = 14.sp,
                        )
                    }
                }
            }

            Spacer(Modifier.height(16.dp))

            // Footer: All buttons exact same vertical height (38.dp)
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                if (routeMode != VpnRouteMode.ALL) {
                    ObhodButton(
                        text = if (appPackages.isEmpty()) "Приложения" else "Приложения (${appPackages.size})",
                        primary = false,
                        compact = true,
                        modifier = Modifier.height(38.dp),
                        onClick = { showAppPicker = true },
                    )
                }
                Spacer(Modifier.weight(1f))
                ObhodButton(
                    text = "Отмена",
                    primary = false,
                    compact = true,
                    modifier = Modifier.height(38.dp),
                    onClick = onDismiss,
                )
                ObhodButton(
                    text = "Сохранить",
                    primary = true,
                    compact = true,
                    modifier = Modifier.height(38.dp),
                    onClick = {
                        val parsedRules =
                            rulesText
                                .split('\n', ',', ';')
                                .map { it.trim() }
                                .filter { it.isNotEmpty() }
                                .distinct()
                        onSave(
                            VpnEditorPayload(
                                editingId = initial?.id,
                                name = name.trim(),
                                rawConfig = rawConfig.trim(),
                                routeMode = routeMode,
                                rules = if (routeMode == VpnRouteMode.ALL) emptyList() else parsedRules,
                                appPackages = if (routeMode == VpnRouteMode.ALL) emptyList() else appPackages,
                                killSwitch = killSwitch,
                                killSwitchScope = killSwitchScope,
                                killSwitchStrictWhenOff = killSwitchStrictWhenOff,
                            ),
                        )
                    },
                )
            }
        }
    }

    if (showAppPicker) {
        ObhodAppPickerDialog(
            initialSelected = appPackages,
            onDismiss = { showAppPicker = false },
            onConfirm = {
                appPackages = it
                showAppPicker = false
            },
        )
    }
}

@Composable
fun ObhodButton(
    text: String,
    primary: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    compact: Boolean = false,
) {
    val c = LocalObhodColors.current
    Box(
        modifier = modifier
            .clip(RoundedCornerShape(9.dp))
            .background(if (primary) c.accentBg else c.elevated)
            .border(1.dp, if (primary) c.accentBg else c.border, RoundedCornerShape(9.dp))
            .clickable(enabled = enabled, onClick = onClick)
            .padding(horizontal = if (compact) 10.dp else 14.dp, vertical = if (compact) 0.dp else 9.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text = text,
            color = if (primary) c.accentFg else c.text,
            fontSize = if (compact) 12.sp else 13.sp,
            fontWeight = FontWeight.SemiBold,
            maxLines = 1,
            softWrap = false,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
fun ObhodSmallPill(
    text: String,
    onClick: () -> Unit,
) {
    val c = LocalObhodColors.current
    Box(
        modifier = Modifier
            .clip(RoundedCornerShape(7.dp))
            .background(c.elevated)
            .border(1.dp, c.border, RoundedCornerShape(7.dp))
            .clickable(onClick = onClick)
            .padding(horizontal = 9.dp, vertical = 4.dp),
    ) {
        Text(
            text = text,
            color = c.text,
            fontSize = 11.sp,
            fontWeight = FontWeight.Medium,
        )
    }
}
