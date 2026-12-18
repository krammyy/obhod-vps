package io.nekohasekai.sfa.compose.obhod

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.widget.Toast
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.PathParser
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.nekohasekai.sfa.BuildConfig
import io.nekohasekai.sfa.obhod.ObhodSettings
import io.nekohasekai.sfa.obhod.ObhodThemeMode
import io.nekohasekai.sfa.obhod.ObhodUpdater
import io.nekohasekai.sfa.obhod.UpdateCheckResult
import kotlinx.coroutines.launch

@Composable
fun ObhodSettingsScreen(
    settings: ObhodSettings,
    logLines: List<String>,
    onThemeChange: (ObhodThemeMode) -> Unit,
    onSaveSettings: (ObhodSettings) -> Unit,
    onClearLogs: () -> Unit,
    onBack: () -> Unit,
) {
    val c = LocalObhodColors.current
    val context = LocalContext.current
    val scope = rememberCoroutineScope()

    var autoReturn by remember(settings.autoReturn) { mutableStateOf(settings.autoReturn) }
    var autoStart by remember(settings.autoStart) { mutableStateOf(settings.autoStart) }
    var diagnosticMode by remember(settings.diagnosticMode) { mutableStateOf(settings.diagnosticMode) }
    var dnsServer by remember(settings.dnsServer) { mutableStateOf(settings.dnsServer) }
    var mtuText by remember(settings.mtu) { mutableStateOf(settings.mtu.toString()) }

    var checkingUpdate by remember { mutableStateOf(false) }
    var updateResult by remember { mutableStateOf<UpdateCheckResult?>(null) }
    var updateError by remember { mutableStateOf<String?>(null) }

    val fieldColors = OutlinedTextFieldDefaults.colors(
        focusedBorderColor = c.borderStrong,
        unfocusedBorderColor = c.border,
        focusedTextColor = c.text,
        unfocusedTextColor = c.text,
        focusedContainerColor = c.bg,
        unfocusedContainerColor = c.bg,
    )

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(c.bg)
            .statusBarsPadding()
            .navigationBarsPadding()
            .padding(horizontal = 16.dp),
    ) {
        // Header
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(vertical = 12.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                val backArrowIcon = remember {
                    val nodes = PathParser()
                        .parsePathString("M19,12 L5,12 M12,19 L5,12 L12,5")
                        .toNodes()
                    ImageVector.Builder(
                        name = "BackArrow",
                        defaultWidth = 14.dp,
                        defaultHeight = 14.dp,
                        viewportWidth = 24f,
                        viewportHeight = 24f,
                    ).addPath(
                        pathData = nodes,
                        stroke = SolidColor(c.text),
                        strokeLineWidth = 2.4f,
                        strokeLineCap = androidx.compose.ui.graphics.StrokeCap.Round,
                        strokeLineJoin = androidx.compose.ui.graphics.StrokeJoin.Round,
                    ).build()
                }
                Row(
                    modifier = Modifier
                        .clip(RoundedCornerShape(9.dp))
                        .background(c.elevated)
                        .border(1.dp, c.border, RoundedCornerShape(9.dp))
                        .clickable(onClick = onBack)
                        .padding(horizontal = 12.dp, vertical = 9.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    Icon(
                        imageVector = backArrowIcon,
                        contentDescription = null,
                        tint = c.text,
                        modifier = Modifier.size(14.dp),
                    )
                    Text(
                        text = "Назад",
                        color = c.text,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.SemiBold,
                        maxLines = 1,
                        softWrap = false,
                    )
                }
                Spacer(Modifier.width(12.dp))
                Text(
                    text = "Настройки",
                    color = c.text,
                    fontSize = 19.sp,
                    fontWeight = FontWeight.Bold,
                )
            }
            ObhodButton(
                text = "Сохранить",
                primary = true,
                onClick = {
                    val next = settings.copy(
                        autoReturn = autoReturn,
                        autoStart = autoStart,
                        diagnosticMode = diagnosticMode,
                        dnsServer = dnsServer.trim().ifBlank { "1.1.1.1" },
                        mtu = (mtuText.toIntOrNull() ?: 1280).coerceIn(1200, 1500),
                    )
                    onSaveSettings(next)
                    Toast.makeText(context, "Настройки сохранены", Toast.LENGTH_SHORT).show()
                },
            )
        }

        Column(
            modifier = Modifier
                .weight(1f)
                .verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            // 1. Theme selector (3 monochrome themes)
            ObhodCard {
                Text(
                    text = "ТЕМА ОФОРМЛЕНИЯ",
                    color = c.textMuted,
                    fontSize = 11.sp,
                    fontWeight = FontWeight.SemiBold,
                    letterSpacing = 0.6.sp,
                )
                Spacer(Modifier.height(10.dp))
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    ObhodThemeMode.entries.forEach { mode ->
                        val active = settings.theme == mode
                        Box(
                            modifier = Modifier
                                .weight(1f)
                                .clip(RoundedCornerShape(9.dp))
                                .background(if (active) c.accentBg else c.elevated)
                                .border(1.dp, if (active) c.accentBg else c.border, RoundedCornerShape(9.dp))
                                .clickable { onThemeChange(mode) }
                                .padding(vertical = 10.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(
                                text = mode.labelRu,
                                color = if (active) c.accentFg else c.text,
                                fontSize = 13.sp,
                                fontWeight = FontWeight.SemiBold,
                            )
                        }
                    }
                }
            }

            // 2. Behavior toggles
            ObhodCard {
                Text(
                    text = "ПОВЕДЕНИЕ И БЕЗОПАСНОСТЬ",
                    color = c.textMuted,
                    fontSize = 11.sp,
                    fontWeight = FontWeight.SemiBold,
                    letterSpacing = 0.6.sp,
                )
                Spacer(Modifier.height(8.dp))
                ObhodToggleRow(
                    title = "Автовозврат на основной VPN",
                    subtitle = "Возвращаться с резервного, когда основной снова доступен",
                    checked = autoReturn,
                    onCheckedChange = { autoReturn = it },
                )
                ObhodToggleRow(
                    title = "Автозапуск при старте",
                    subtitle = "Подключать активные VPN после перезагрузки телефона",
                    checked = autoStart,
                    onCheckedChange = { autoStart = it },
                )
                ObhodToggleRow(
                    title = "Режим диагностики",
                    subtitle = "Подробные debug-логи ядра для отладки",
                    checked = diagnosticMode,
                    onCheckedChange = { diagnosticMode = it },
                )
            }

            // 3. Network (DNS & MTU)
            ObhodCard {
                Text(
                    text = "СЕТЬ (DNS / MTU)",
                    color = c.textMuted,
                    fontSize = 11.sp,
                    fontWeight = FontWeight.SemiBold,
                    letterSpacing = 0.6.sp,
                )
                Spacer(Modifier.height(10.dp))
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Column(modifier = Modifier.weight(1.4f)) {
                        Text("DoH DNS", color = c.textMuted, fontSize = 11.sp)
                        Spacer(Modifier.height(4.dp))
                        OutlinedTextField(
                            value = dnsServer,
                            onValueChange = { dnsServer = it },
                            singleLine = true,
                            shape = RoundedCornerShape(9.dp),
                            colors = fieldColors,
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                    Column(modifier = Modifier.weight(1f)) {
                        Text("MTU", color = c.textMuted, fontSize = 11.sp)
                        Spacer(Modifier.height(4.dp))
                        OutlinedTextField(
                            value = mtuText,
                            onValueChange = { mtuText = it.filter { ch -> ch.isDigit() } },
                            singleLine = true,
                            shape = RoundedCornerShape(9.dp),
                            colors = fieldColors,
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                }
            }

            // 4. Tall Live Log Console
            ObhodCard {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        text = "ЖУРНАЛ РАБОТЫ (${logLines.size})",
                        color = c.textMuted,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.SemiBold,
                        letterSpacing = 0.6.sp,
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        ObhodSmallPill("Копировать") {
                            val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                            cm.setPrimaryClip(ClipData.newPlainText("OBHOD Logs", logLines.joinToString("\n")))
                            Toast.makeText(context, "Логи скопированы", Toast.LENGTH_SHORT).show()
                        }
                        ObhodSmallPill("Очистить") { onClearLogs() }
                    }
                }
                Spacer(Modifier.height(8.dp))
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(260.dp)
                        .clip(RoundedCornerShape(10.dp))
                        .background(c.terminalBg)
                        .border(1.dp, c.border, RoundedCornerShape(10.dp))
                        .padding(10.dp)
                        .verticalScroll(rememberScrollState()),
                ) {
                    Text(
                        text = if (logLines.isEmpty()) {
                            "Журнал пуст. Включи любой VPN на главном экране."
                        } else {
                            logLines.takeLast(120).joinToString("\n")
                        },
                        color = c.terminalText,
                        fontSize = 11.sp,
                        lineHeight = 15.sp,
                        fontFamily = FontFamily.Monospace,
                    )
                }
            }

            // 5. GitHub Auto-Update (directly above About App)
            ObhodCard {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column {
                        Text(
                            text = "ОБНОВЛЕНИЕ (GITHUB)",
                            color = c.textMuted,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.SemiBold,
                            letterSpacing = 0.6.sp,
                        )
                        Spacer(Modifier.height(4.dp))
                        Text(
                            text = "Текущая версия: v${BuildConfig.VERSION_NAME}",
                            color = c.text,
                            fontSize = 13.sp,
                            fontFamily = FontFamily.Monospace,
                            fontWeight = FontWeight.Medium,
                        )
                    }
                    ObhodButton(
                        text = if (checkingUpdate) "Проверка…" else "Проверить",
                        primary = false,
                        enabled = !checkingUpdate,
                        onClick = {
                            checkingUpdate = true
                            updateError = null
                            scope.launch {
                                runCatching {
                                    ObhodUpdater.checkForUpdate(BuildConfig.VERSION_NAME)
                                }.onSuccess {
                                    updateResult = it
                                }.onFailure {
                                    updateError = it.message ?: "Ошибка проверки"
                                }
                                checkingUpdate = false
                            }
                        },
                    )
                }
                if (updateError != null) {
                    Spacer(Modifier.height(8.dp))
                    Text(updateError!!, color = c.textMuted, fontSize = 12.sp)
                }
                updateResult?.let { res ->
                    Spacer(Modifier.height(8.dp))
                    if (res.available) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                text = "Доступна версия v${res.latest}",
                                color = c.text,
                                fontSize = 13.sp,
                                fontWeight = FontWeight.SemiBold,
                            )
                            ObhodButton(
                                text = "Скачать APK",
                                primary = true,
                                onClick = {
                                    val url = res.apkUrl ?: res.releaseUrl
                                    runCatching {
                                        context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
                                    }
                                },
                            )
                        }
                    } else {
                        Text(
                            text = "Установлена актуальная версия (v${res.latest})",
                            color = c.textMuted,
                            fontSize = 12.sp,
                        )
                    }
                }
            }

            // 6. About App (GitHub link — 1:1 with HTML mockup, single-line ellipsis)
            val githubIcon = remember {
                val nodes = PathParser()
                    .parsePathString(
                        "M12,0.5 C5.65,0.5 0.5,5.65 0.5,12 C0.5,17.08 3.79,21.39 8.36,22.91 " +
                            "C8.94,23.02 9.15,22.66 9.15,22.35 C9.15,22.07 9.14,21.33 9.13,20.35 " +
                            "C5.93,21.05 5.25,18.81 5.25,18.81 C4.73,17.48 3.97,17.12 3.97,17.12 " +
                            "C2.92,16.4 4.05,16.42 4.05,16.42 C5.21,16.5 5.82,17.61 5.82,17.61 " +
                            "C6.85,19.38 8.53,18.87 9.19,18.57 C9.29,17.82 9.59,17.31 9.92,17.02 " +
                            "C7.37,16.73 4.68,15.74 4.68,11.34 C4.68,10.09 5.13,9.06 5.87,8.26 " +
                            "C5.75,7.97 5.35,6.8 5.98,5.21 C5.98,5.21 6.95,4.9 9.16,6.39 " +
                            "C10.08,6.13 11.07,6.01 12.05,6.0 C13.03,6.01 14.02,6.13 14.95,6.39 " +
                            "C17.16,4.9 18.13,5.21 18.13,5.21 C18.76,6.8 18.36,7.97 18.24,8.26 " +
                            "C18.98,9.06 19.43,10.09 19.43,11.34 C19.43,15.75 16.74,16.73 14.17,17.01 " +
                            "C14.58,17.37 14.95,18.08 14.95,19.16 C14.95,20.71 14.94,21.96 14.94,22.34 " +
                            "C14.94,22.65 15.15,23.02 15.74,22.9 C20.31,21.38 23.5,17.07 23.5,12 " +
                            "C23.5,5.65 18.35,0.5 12,0.5 Z",
                    )
                    .toNodes()
                ImageVector.Builder(
                    name = "GitHub",
                    defaultWidth = 24.dp,
                    defaultHeight = 24.dp,
                    viewportWidth = 24f,
                    viewportHeight = 24f,
                ).addPath(
                    pathData = nodes,
                    fill = SolidColor(c.text),
                ).build()
            }
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(16.dp))
                    .background(c.surface)
                    .border(1.dp, c.border, RoundedCornerShape(16.dp))
                    .clickable {
                        runCatching {
                            context.startActivity(
                                Intent(Intent.ACTION_VIEW, Uri.parse("https://github.com/krammyy/obhod-vps")),
                            )
                        }
                    }
                    .padding(horizontal = 16.dp, vertical = 14.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Row(
                    modifier = Modifier.weight(1f).padding(end = 10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Box(
                        modifier = Modifier
                            .size(40.dp)
                            .clip(RoundedCornerShape(11.dp))
                            .background(c.elevated)
                            .border(1.dp, c.border, RoundedCornerShape(11.dp)),
                        contentAlignment = Alignment.Center,
                    ) {
                        Icon(
                            imageVector = githubIcon,
                            contentDescription = "GitHub",
                            tint = c.text,
                            modifier = Modifier.size(20.dp),
                        )
                    }
                    Spacer(Modifier.width(12.dp))
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = "О приложении",
                            color = c.text,
                            fontSize = 14.sp,
                            fontWeight = FontWeight.SemiBold,
                            maxLines = 1,
                        )
                        Spacer(Modifier.height(2.dp))
                        Text(
                            text = "github.com/krammyy/obhod-vps",
                            color = c.textMuted,
                            fontSize = 11.sp,
                            fontFamily = FontFamily.Monospace,
                            maxLines = 1,
                            softWrap = false,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(7.dp))
                        .background(c.elevated)
                        .border(1.dp, c.border, RoundedCornerShape(7.dp))
                        .padding(horizontal = 10.dp, vertical = 5.dp),
                ) {
                    Text(
                        text = "GitHub ↗",
                        color = c.textMuted,
                        fontSize = 11.sp,
                        fontFamily = FontFamily.Monospace,
                        fontWeight = FontWeight.Medium,
                        maxLines = 1,
                        softWrap = false,
                    )
                }
            }

            Spacer(Modifier.height(16.dp))
        }
    }
}

@Composable
fun ObhodCard(
    modifier: Modifier = Modifier,
    content: @Composable () -> Unit,
) {
    val c = LocalObhodColors.current
    Column(
        modifier = modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .background(c.surface)
            .border(1.dp, c.border, RoundedCornerShape(12.dp))
            .padding(14.dp),
    ) {
        content()
    }
}

@Composable
private fun ObhodToggleRow(
    title: String,
    subtitle: String,
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
) {
    val c = LocalObhodColors.current
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 6.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(modifier = Modifier.weight(1f).padding(end = 12.dp)) {
            Text(title, color = c.text, fontSize = 13.sp, fontWeight = FontWeight.Medium)
            Text(subtitle, color = c.textMuted, fontSize = 11.sp, lineHeight = 14.sp)
        }
        Switch(
            checked = checked,
            onCheckedChange = onCheckedChange,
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
