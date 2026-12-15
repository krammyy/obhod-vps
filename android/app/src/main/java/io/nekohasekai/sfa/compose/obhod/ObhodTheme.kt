package io.nekohasekai.sfa.compose.obhod

import android.app.Activity
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalView
import androidx.core.view.WindowCompat
import io.nekohasekai.sfa.compose.theme.Shapes
import io.nekohasekai.sfa.compose.theme.Typography
import io.nekohasekai.sfa.obhod.ObhodThemeMode

data class ObhodPalette(
    val isLight: Boolean,
    val bg: Color,
    val surface: Color,
    val elevated: Color,
    val border: Color,
    val borderStrong: Color,
    val text: Color,
    val textMuted: Color,
    val accentBg: Color,
    val accentFg: Color,
    val chipBg: Color,
    val graphLine: Color,
    val graphGrid: Color,
    val terminalBg: Color,
    val terminalText: Color,
)

private val DarkPalette =
    ObhodPalette(
        isLight = false,
        bg = Color(0xFF000000),
        surface = Color(0xFF0A0A0A),
        elevated = Color(0xFF141416),
        border = Color(0xFF222226),
        borderStrong = Color(0xFF3A3A40),
        text = Color(0xFFF4F4F5),
        textMuted = Color(0xFF8A8A93),
        accentBg = Color(0xFFFFFFFF),
        accentFg = Color(0xFF000000),
        chipBg = Color(0xFF18181B),
        graphLine = Color(0xFFFFFFFF),
        graphGrid = Color(0xFF1F1F23),
        terminalBg = Color(0xFF060607),
        terminalText = Color(0xFFD4D4D8),
    )

private val LightPalette =
    ObhodPalette(
        isLight = true,
        bg = Color(0xFFF5F5F3),
        surface = Color(0xFFFFFFFF),
        elevated = Color(0xFFECECE8),
        border = Color(0xFFD8D8D4),
        borderStrong = Color(0xFFB4B4AE),
        text = Color(0xFF111111),
        textMuted = Color(0xFF6B6B72),
        accentBg = Color(0xFF111111),
        accentFg = Color(0xFFFFFFFF),
        chipBg = Color(0xFFEAEAE6),
        graphLine = Color(0xFF111111),
        graphGrid = Color(0xFFE0E0DC),
        terminalBg = Color(0xFFEEEEEC),
        terminalText = Color(0xFF1F1F22),
    )

private val GraphitePalette =
    ObhodPalette(
        isLight = false,
        bg = Color(0xFF1A1A1C),
        surface = Color(0xFF232326),
        elevated = Color(0xFF2C2C30),
        border = Color(0xFF38383E),
        borderStrong = Color(0xFF52525A),
        text = Color(0xFFF4F4F5),
        textMuted = Color(0xFF9C9CA5),
        accentBg = Color(0xFFF4F4F5),
        accentFg = Color(0xFF1A1A1C),
        chipBg = Color(0xFF2F2F34),
        graphLine = Color(0xFFF4F4F5),
        graphGrid = Color(0xFF34343A),
        terminalBg = Color(0xFF151517),
        terminalText = Color(0xFFDCDCE0),
    )

val LocalObhodColors = staticCompositionLocalOf { DarkPalette }

@Composable
fun ObhodTheme(
    mode: ObhodThemeMode = ObhodThemeMode.DARK,
    content: @Composable () -> Unit,
) {
    val palette =
        when (mode) {
            ObhodThemeMode.DARK -> DarkPalette
            ObhodThemeMode.LIGHT -> LightPalette
            ObhodThemeMode.GRAPHITE -> GraphitePalette
        }

    val colorScheme =
        if (palette.isLight) {
            lightColorScheme(
                primary = palette.accentBg,
                onPrimary = palette.accentFg,
                secondary = palette.textMuted,
                onSecondary = palette.surface,
                background = palette.bg,
                onBackground = palette.text,
                surface = palette.surface,
                onSurface = palette.text,
                surfaceVariant = palette.elevated,
                onSurfaceVariant = palette.textMuted,
                outline = palette.border,
            )
        } else {
            darkColorScheme(
                primary = palette.accentBg,
                onPrimary = palette.accentFg,
                secondary = palette.textMuted,
                onSecondary = palette.surface,
                background = palette.bg,
                onBackground = palette.text,
                surface = palette.surface,
                onSurface = palette.text,
                surfaceVariant = palette.elevated,
                onSurfaceVariant = palette.textMuted,
                outline = palette.border,
            )
        }

    val view = LocalView.current
    if (!view.isInEditMode) {
        SideEffect {
            val window = (view.context as? Activity)?.window ?: return@SideEffect
            @Suppress("DEPRECATION")
            window.statusBarColor = palette.bg.toArgb()
            @Suppress("DEPRECATION")
            window.navigationBarColor = palette.bg.toArgb()
            WindowCompat.getInsetsController(window, view).apply {
                isAppearanceLightStatusBars = palette.isLight
                isAppearanceLightNavigationBars = palette.isLight
            }
        }
    }

    CompositionLocalProvider(LocalObhodColors provides palette) {
        MaterialTheme(
            colorScheme = colorScheme,
            typography = Typography,
            shapes = Shapes,
            content = content,
        )
    }
}
