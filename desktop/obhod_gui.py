# -*- coding: utf-8 -*-
"""OBHOD GUI (customtkinter) — single-window tabbed interface."""
from __future__ import annotations

import json
import re
import sys
import threading
import time
from pathlib import Path
from tkinter import filedialog, messagebox
from types import SimpleNamespace

import obhod_core as core
import obhod_icons as app_icons

BG = "#090909"
PANEL = "#121212"
PANEL2 = "#171717"
LINE = "#353535"
TEXT = "#f0f0f0"
MUTED = "#ababab"
ACCENT = "#e0e0e0"
ACCENT_DIM = "#454545"
HOME_CLR = ACCENT
HOME_DIM = LINE
PRIVACY_CLR = ACCENT
PRIVACY_DIM = LINE
OFF = "#777777"
HOVER = "#454545"
DANGER = "#e6e6e6"
WARN = "#c6c6c6"
FILL_DIM = "#222222"


def run_gui(*, writable_runtime: bool = True, smoke: bool = False) -> None:
    import customtkinter as ctk
    from collections import deque
    from tkinter import Canvas
    from obhod_shell import Tray, apply_caption
    import obhod_log
    import obhod_failover as failover
    from obhod_net import analyze, probe_tcp, run_diagnostics

    P = core.plat
    F, FM = P.FONT, P.FONT_MONO
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme(str(Path(__file__).with_name("obhod-theme.json")))

    def font(size: int, bold: bool = False, mono: bool = False):
        return ctk.CTkFont(family=FM if mono else F, size=size, weight="bold" if bold else "normal")

    current_mode = {"v": core.get_mode()}
    current_view = {"v": "home"}

    if sys.platform == "win32":
        P.set_taskbar_identity()
    root = ctk.CTk()
    root.title("OBHOD")
    win_w = 540
    win_h = min(800, max(720, root.winfo_screenheight() - 64))
    pos_x = max(0, root.winfo_screenwidth() // 2 - win_w // 2)
    pos_y = max(12, (root.winfo_screenheight() - win_h) // 2 - 16)
    root.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
    root.minsize(520, 700)
    root.configure(fg_color=BG)
    P.set_window_icon(root)
    root.after(100, lambda: apply_caption(root, BG, TEXT))

    # ── Global copy/paste/cut/select-all (works on RU & EN keyboard layouts) + RMB context menu ──
    import tkinter as tk

    def _is_editable(widget) -> bool:
        try:
            return str(widget.cget("state")) == "normal"
        except Exception:
            return False

    def _widget_copy(widget) -> None:
        try:
            if isinstance(widget, tk.Entry):
                if widget.selection_present():
                    sel = widget.selection_get()
                    root.clipboard_clear()
                    root.clipboard_append(sel)
            elif isinstance(widget, tk.Text):
                if widget.tag_ranges("sel"):
                    sel = widget.get("sel.first", "sel.last")
                    root.clipboard_clear()
                    root.clipboard_append(sel)
        except Exception:
            pass

    def _widget_cut(widget) -> None:
        if not _is_editable(widget):
            return
        _widget_copy(widget)
        try:
            if isinstance(widget, tk.Entry):
                if widget.selection_present():
                    widget.delete("sel.first", "sel.last")
            elif isinstance(widget, tk.Text):
                if widget.tag_ranges("sel"):
                    widget.delete("sel.first", "sel.last")
        except Exception:
            pass

    def _widget_paste(widget) -> None:
        if not _is_editable(widget):
            return
        try:
            text = root.clipboard_get()
        except Exception:
            return
        if not text:
            return
        try:
            if isinstance(widget, tk.Entry):
                if widget.selection_present():
                    widget.delete("sel.first", "sel.last")
                widget.insert("insert", text.replace("\r\n", " ").replace("\n", " "))
            elif isinstance(widget, tk.Text):
                if widget.tag_ranges("sel"):
                    widget.delete("sel.first", "sel.last")
                widget.insert("insert", text)
        except Exception:
            pass

    def _widget_select_all(widget) -> None:
        try:
            if isinstance(widget, tk.Entry):
                widget.selection_range(0, "end")
                widget.icursor("end")
            elif isinstance(widget, tk.Text):
                widget.tag_add("sel", "1.0", "end-1c")
                widget.mark_set("insert", "end-1c")
        except Exception:
            pass

    def _on_ctrl_key(event):
        widget = event.widget
        if not isinstance(widget, (tk.Entry, tk.Text)):
            return None
        # Ignore AltGr (Control+Alt on Windows)
        if event.state & 0x20000:
            return None
        code = event.keycode
        if code == 67:  # C
            _widget_copy(widget)
            return "break"
        if code == 86:  # V
            _widget_paste(widget)
            return "break"
        if code == 88:  # X
            _widget_cut(widget)
            return "break"
        if code == 65:  # A
            _widget_select_all(widget)
            return "break"
        return None

    ctx_menu = tk.Menu(
        root, tearoff=0, bg=PANEL2, fg=TEXT,
        activebackground=LINE, activeforeground="#ffffff",
        disabledforeground=OFF, relief="flat", bd=1,
    )

    def _show_context_menu(event):
        widget = event.widget
        if not isinstance(widget, (tk.Entry, tk.Text)):
            return None
        try:
            widget.focus_set()
        except Exception:
            pass
        editable = _is_editable(widget)
        ctx_menu.delete(0, "end")
        ctx_menu.add_command(label="Вырезать", state="normal" if editable else "disabled",
                             command=lambda w=widget: _widget_cut(w))
        ctx_menu.add_command(label="Копировать", command=lambda w=widget: _widget_copy(w))
        ctx_menu.add_command(label="Вставить", state="normal" if editable else "disabled",
                             command=lambda w=widget: _widget_paste(w))
        ctx_menu.add_separator()
        ctx_menu.add_command(label="Выделить всё", command=lambda w=widget: _widget_select_all(w))
        try:
            ctx_menu.tk_popup(event.x_root, event.y_root)
        finally:
            ctx_menu.grab_release()
        return "break"

    root.bind_all("<Control-KeyPress>", _on_ctrl_key, add="+")
    root.bind_class("Entry", "<Button-3>", _show_context_menu, add="+")
    root.bind_class("Text", "<Button-3>", _show_context_menu, add="+")

    busy = {"v": False}
    suppress_toggle = {"v": False}
    wanted_on = {"v": False}
    reconnect = {"n": 0, "last": 0.0}
    last_auto_diag = {"t": 0.0}
    mode_btns: dict = {}
    busy_widgets: list = []

    def error_box(text: str, parent=None) -> None:
        messagebox.showerror(core.APP_NAME, str(text)[:900], parent=parent or root)

    def info_box(text: str, parent=None) -> None:
        messagebox.showinfo(core.APP_NAME, str(text)[:900], parent=parent or root)

    def ui(fn, *args) -> None:
        """Run fn on the Tk thread."""
        try:
            root.after(0, lambda: fn(*args))
        except Exception:
            pass

    def small_btn(parent, text, command, color=LINE, hover="#3e3e3e", text_color=TEXT, width=0, height=30):
        kwargs = {"width": width} if width else {}
        return ctk.CTkButton(parent, text=text, command=command, height=height, corner_radius=4, fg_color=color,
                             hover_color=hover, text_color=text_color, font=font(12), **kwargs)

    # ── header (persistent across all tabs) ──
    header = ctk.CTkFrame(root, fg_color=BG, corner_radius=0)
    header.pack(fill="x", padx=20, pady=(14, 0))
    top_row = ctk.CTkFrame(header, fg_color="transparent")
    top_row.pack(fill="x")
    from PIL import Image
    with Image.open(Path(__file__).with_name("obhod-icon.png")) as source_logo:
        logo = ctk.CTkImage(light_image=source_logo.copy(), size=(44, 44))
    ctk.CTkLabel(top_row, text="", image=logo, width=44, height=44).pack(side="left", padx=(0, 10))
    ctk.CTkLabel(top_row, text="OBHOD", font=ctk.CTkFont(family="Georgia", size=32),
                 text_color=TEXT, anchor="w").pack(side="left")
    ctk.CTkLabel(top_row, text="VPN / DESKTOP", font=font(10, mono=True),
                 text_color=MUTED).pack(side="right")
    settings_nav_btn = ctk.CTkButton(
        top_row, text="Настройки", width=98, height=30, corner_radius=2,
        fg_color=LINE, hover_color=HOVER, text_color=TEXT, font=font(12),
    )
    settings_nav_btn.pack(side="right", padx=(0, 10))
    ctk.CTkFrame(header, fg_color=LINE, height=1, corner_radius=0).pack(fill="x", pady=(8, 0))

    # ── view host (pre-placed views with smooth slide animation, zero repack lag) ──
    view_host = ctk.CTkFrame(root, fg_color=BG, corner_radius=0)
    view_host.pack(fill="both", expand=True)

    views: dict[str, ctk.CTkFrame] = {
        "home": ctk.CTkFrame(view_host, fg_color=BG, corner_radius=0),
        "profiles": ctk.CTkFrame(view_host, fg_color=BG, corner_radius=0),
        "add_profile": ctk.CTkFrame(view_host, fg_color=BG, corner_radius=0),
        "native_editor": ctk.CTkFrame(view_host, fg_color=BG, corner_radius=0),
        "settings": ctk.CTkFrame(view_host, fg_color=BG, corner_radius=0),
    }
    for _vframe in views.values():
        _vframe.place(relx=0.0, rely=0.0, relwidth=1.0, relheight=1.0)

    anim_state = {"token": 0, "after_id": None}
    profiles_cache = {"sig": None}
    settings_cache = {"loaded": False, "autostart": None}

    def _set_alpha(value: float) -> None:
        try:
            root.attributes("-alpha", max(0.75, min(1.0, value)))
        except Exception:
            pass

    def _animate_fade_in(token: int, steps: tuple[float, ...], idx: int = 0) -> None:
        if anim_state["token"] != token:
            return
        _set_alpha(steps[idx])
        if idx + 1 < len(steps):
            anim_state["after_id"] = root.after(14, lambda: _animate_fade_in(token, steps, idx + 1))
        else:
            anim_state["after_id"] = None

    def show_view(name: str, *, animate: bool = True) -> None:
        if name not in views:
            return
        prev = current_view["v"]
        if prev == name and anim_state["token"] > 0:
            return
        if anim_state["after_id"] is not None:
            try:
                root.after_cancel(anim_state["after_id"])
            except Exception:
                pass
            anim_state["after_id"] = None
        anim_state["token"] += 1
        token = anim_state["token"]

        target = views[name]
        if name == "profiles":
            render_profiles_list(force=False)
        elif name == "settings":
            load_settings_into_ui(force=False)

        current_view["v"] = name
        if name == "home":
            settings_nav_btn.configure(text="Настройки", fg_color=LINE, text_color=TEXT)
        elif name == "settings":
            settings_nav_btn.configure(text="← Главная", fg_color=ACCENT, text_color=BG)
        else:
            settings_nav_btn.configure(text="Настройки", fg_color=LINE, text_color=TEXT)

        if animate and prev != name and not smoke and sys.platform == "win32":
            _set_alpha(0.84)
            target.lift()
            anim_state["after_id"] = root.after(
                16, lambda: _animate_fade_in(token, (0.87, 0.91, 0.95, 0.98, 1.0))
            )
        else:
            _set_alpha(1.0)
            target.lift()

    def on_header_settings_click() -> None:
        if current_view["v"] == "settings":
            show_view("home")
        else:
            show_view("settings")

    settings_nav_btn.configure(command=on_header_settings_click)

    # ════════════════════ VIEW 1: HOME ════════════════════
    home_view = views["home"]

    # ── main card ──
    card = ctk.CTkFrame(home_view, fg_color=PANEL, corner_radius=2, border_width=1, border_color=LINE)
    card.pack(fill="both", expand=True, padx=20, pady=(10, 0))

    monitor = ctk.CTkFrame(card, corner_radius=2, fg_color=PANEL2)
    monitor.pack(fill="x", padx=12, pady=(8, 0))
    history_size = 30
    history: deque[int | None] = deque(maxlen=history_size)
    mon_top = ctk.CTkFrame(monitor, fg_color="transparent")
    mon_top.pack(fill="x", padx=8, pady=(3, 0))
    reading = ctk.CTkLabel(mon_top, text="СЕТЬ  ·  Измерение…", height=18, text_color=MUTED,
                           font=font(11, mono=True), anchor="w")
    reading.pack(side="left", fill="x", expand=True)
    mon_scale_lbl = ctk.CTkLabel(mon_top, text="", height=18, text_color=OFF, font=font(10, mono=True), anchor="e")
    mon_scale_lbl.pack(side="right")
    graph = Canvas(monitor, height=30, background=PANEL2, borderwidth=0, highlightthickness=0)
    graph.pack(fill="x", padx=8, pady=(2, 5))

    def reset_monitor() -> None:
        history.clear()
        reading.configure(text="СЕТЬ  ·  Измерение…", text_color=MUTED)
        mon_scale_lbl.configure(text="")
        paint_monitor()

    def paint_monitor(event=None):
        graph.delete("all")
        width, height = graph.winfo_width(), graph.winfo_height()
        if width < 10 or height < 10:
            return
        for y in (5, height // 2, height - 5):
            graph.create_line(0, y, width, y, fill=LINE, dash=(2, 4))
        samples = list(history)
        valid = [v for v in samples if v is not None]
        scale = max([50] + valid)
        if valid:
            mon_scale_lbl.configure(text=f"макс {scale} мс")
        step = max(1, width - 8) / max(1, history_size - 1)
        last = None
        for i, value in enumerate(samples, history_size - len(samples)):
            x = 4 + i * step
            if value is None:
                graph.create_line(x, height - 10, x, height - 3, fill=OFF, width=2)
                last = None
                continue
            y = height - 5 - (value / scale) * max(1, height - 10)
            graph.create_line(x, height - 5, x, y, fill=FILL_DIM, width=2)
            if last:
                graph.create_line(*last, x, y, fill=ACCENT, width=2)
            graph.create_oval(x - 1.5, y - 1.5, x + 1.5, y + 1.5, fill=TEXT, outline="")
            last = (x, y)

    failover_watchdog = failover.FailoverWatchdog()
    profile_latencies: dict[str, int | None] = {}

    def receive_probe(sample, host):
        history.append(sample)
        stats = analyze(list(history))
        cur_s = "—" if stats.current is None else f"{stats.current} мс"
        avg_s = "—" if stats.avg is None else f"{stats.avg} мс"
        jit_s = "—" if stats.jitter is None else f"±{stats.jitter}"
        loss_s = "—" if stats.loss is None else f"{stats.loss}%"
        reading.configure(
            text=f"{cur_s}  (ср. {avg_s} {jit_s})  ·  потери {loss_s}  ·  {stats.status}",
            text_color=TEXT if stats.status == "Стабильно" else (WARN if stats.loss and stats.loss < 100 else MUTED),
        )
        paint_monitor()
        opts = core.get_options()
        if opts.get("log_level") == "diagnostic":
            core.emit_log(
                f"Замер сети ({host}:443) · RTT={cur_s} · ср={avg_s} · jitter={jit_s} · потери={loss_s} · {stats.status}",
                "NET",
            )
        # Cross-engine auto-failover watchdog when enabled and tunnel is expected ON
        sel_mode = opts.get("server_selection", "manual")
        if wanted_on["v"] and not busy["v"] and sel_mode in ("auto_fastest", "failover"):
            failover_watchdog.mode = sel_mode
            failover_watchdog.threshold = int(opts.get("failover_threshold", 3))
            failover_watchdog.cooldown_sec = float(opts.get("failover_cooldown_sec", 60))
            if sample is None:
                def _check_failover() -> None:
                    servers = core.list_servers()
                    cur = core.active_server_or_none()
                    if not cur or len(servers) < 2:
                        return
                    chosen = failover_watchdog.record_sample(None, current_id=cur["id"], servers=servers)
                    if chosen is not None:
                        core.emit_log(f"Автопереключение на сервер · {chosen['name']}", "WARN")
                        ui(switch_server, chosen["id"])
                threading.Thread(target=_check_failover, daemon=True).start()
            else:
                failover_watchdog.reset()
        # Auto-diagnostics on sustained degradation (throttled to once per 60s)
        if (len(history) >= 6 and stats.loss is not None and stats.loss >= 25
                and opts.get("log_level") in ("standard", "diagnostic")
                and time.monotonic() - last_auto_diag["t"] > 60):
            last_auto_diag["t"] = time.monotonic()
            threading.Thread(
                target=lambda: _run_and_log_diagnostics(reason=f"Потери {stats.loss}%"),
                daemon=True,
            ).start()
        root.after(2500, probe_network)

    def probe_network():
        if root.state() in ("withdrawn", "iconic") or current_view["v"] != "home":
            root.after(2500, probe_network)
            return

        def worker():
            try:
                value, host = probe_tcp(timeout_ms=2000)
            except OSError:
                value, host = None, "1.1.1.1"
            ui(receive_probe, value, host)

        threading.Thread(target=worker, daemon=True).start()

    graph.bind("<Configure>", paint_monitor)
    if writable_runtime:
        root.after(300, probe_network)

    status_dot = ctk.CTkLabel(card, text="●  СОЕДИНЕНИЕ", font=font(11, mono=True), text_color=MUTED)
    status_dot.pack(anchor="w", padx=16, pady=(8, 0))
    status_lbl = ctk.CTkLabel(card, text="Не подключено", font=ctk.CTkFont(family="Georgia", size=25), text_color=TEXT)
    status_lbl.pack(anchor="w", padx=16)
    detail_lbl = ctk.CTkLabel(card, text="Трафик идёт как обычно", font=font(12), text_color=MUTED,
                              wraplength=460, justify="left")
    detail_lbl.pack(anchor="w", padx=16)
    switch = ctk.CTkSwitch(card, text="", width=76, height=38, switch_width=76, switch_height=38, corner_radius=19,
                           border_width=0, fg_color=OFF, progress_color=ACCENT, button_color="#f5f5f5",
                           button_hover_color="#ffffff")
    connect_btn = ctk.CTkButton(card, width=158, height=36, text="Подключить", fg_color=ACCENT,
                                hover_color=TEXT, text_color=BG, corner_radius=2, font=font(13, True))
    connect_btn.pack(anchor="w", padx=16, pady=(8, 0))
    busy_widgets.append(connect_btn)
    ip_lbl = ctk.CTkLabel(card, text="", font=font(11, mono=True), text_color=MUTED, wraplength=460)
    ip_lbl.pack(anchor="w", padx=16, pady=(2, 8))

    # ── 01 / ПРОФИЛЬ (only profile dropdown + Профили button) ──
    srv_frame = ctk.CTkFrame(home_view, fg_color=PANEL2, corner_radius=2, border_width=1, border_color=LINE)
    srv_frame.pack(fill="x", padx=20, pady=(10, 0))
    ctk.CTkLabel(srv_frame, text="01 / ПРОФИЛЬ", font=font(11, mono=True), text_color=MUTED, anchor="w").pack(
        anchor="w", padx=14, pady=(8, 4))
    srv_row = ctk.CTkFrame(srv_frame, fg_color="transparent")
    srv_row.pack(fill="x", padx=10, pady=(0, 10))
    server_menu = ctk.CTkOptionMenu(srv_row, values=["—"], height=34, corner_radius=2, font=font(13, True),
                                    fg_color=LINE, button_color=LINE, button_hover_color=HOVER, dynamic_resizing=False,
                                    dropdown_font=font(12), dropdown_fg_color=PANEL, dropdown_hover_color=HOVER,
                                    dropdown_text_color=TEXT, text_color=TEXT)
    server_menu.pack(side="left", fill="x", expand=True, padx=(4, 8))
    servers_btn = ctk.CTkButton(srv_row, text="Профили", width=98, height=34, corner_radius=2, fg_color=LINE,
                                hover_color=HOVER, font=font(12), command=lambda: show_view("profiles"))
    servers_btn.pack(side="left", padx=(0, 4))
    busy_widgets += [server_menu, servers_btn]
    menu_ids: dict[str, str] = {}

    # ── 02 / МАРШРУТИЗАЦИЯ ──
    mode_frame = ctk.CTkFrame(home_view, fg_color=PANEL2, corner_radius=2, border_width=1, border_color=LINE)
    mode_frame.pack(fill="x", padx=20, pady=(10, 0))
    ctk.CTkLabel(mode_frame, text="02 / МАРШРУТИЗАЦИЯ", font=font(11, mono=True), text_color=MUTED, anchor="w").pack(
        anchor="w", padx=14, pady=(8, 5))
    mode_row = ctk.CTkFrame(mode_frame, fg_color="transparent")
    mode_row.pack(fill="x", padx=10, pady=(0, 5))
    mode_hint = ctk.CTkLabel(mode_frame, text=core.MODE_HINTS[current_mode["v"]], font=font(11), text_color=MUTED,
                             anchor="w", wraplength=460, justify="left")
    mode_hint.pack(anchor="w", padx=14, pady=(0, 8))

    def style_mode_btn(key: str, active: bool) -> None:
        mode_btns[key].configure(fg_color=ACCENT if active else LINE,
                                 hover_color=TEXT if active else HOVER,
                                 text_color=BG if active else TEXT)

    def apply_mode_ui() -> None:
        m = current_mode["v"]
        native = core.active_server_or_none()
        protocol = core.native_protocol(native)
        for key in core.VALID_MODES:
            style_mode_btn(key, m == key)
            mode_btns[key].configure(state="disabled" if busy["v"] else "normal")
        if protocol:
            mode_hint.configure(text=f"{protocol} · {core.MODE_HINTS[m]}")
        else:
            mode_hint.configure(text=core.MODE_HINTS[m])
        check_btn.configure(text="Проверить внешний IP")
        card.configure(border_color=LINE)

    def refresh_server_menu() -> None:
        data = core.load_servers()
        menu_ids.clear()
        labels = []
        for s in data["servers"]:
            label = f"{s['name'][:32]}  ·  {s['host'][:28]}"
            base_label = label
            while label in menu_ids:
                label += " ·" if label == base_label else "·"
            menu_ids[label] = s["id"]
            labels.append(label)
        empty_label = "Нет профилей — нажми «Профили»"
        server_menu.configure(values=labels or [empty_label])
        active = next((l for l, i in menu_ids.items() if i == data.get("active")), None)
        server_menu.set(active or (labels[0] if labels else empty_label))
        srv = core.active_server_or_none()
        ip_lbl.configure(text=core.server_label(srv), text_color=MUTED)
        apply_mode_ui()

    def switch_server(server_id: str) -> None:
        """Make server_id active; reconnect if the tunnel is up."""
        data = core.load_servers()
        if data.get("active") == server_id:
            return

        def work() -> None:
            ui(set_busy, True)
            try:
                core.set_active_server(server_id)
                ui(refresh_server_menu)
                ui(reset_monitor)
                srv = core.active_server()
                core.emit_log(f"Активный сервер · {srv['name']} ({srv['host']})", "CMD")
                if core.is_obhod_on():
                    ui(set_connecting_ui, f"Переключение на {srv['name']}…")
                    result = core.restart_if_running()
                    ok, msg = result if result else (False, "")
                    ui(set_ui, ok, msg if ok else "Ошибка переключения")
                    if not ok:
                        wanted_on["v"] = False
                        ui(error_box, msg)
                elif not core.native_protocol(srv):
                    core.write_config()
            except Exception as exc:
                ui(error_box, exc)
            finally:
                ui(set_busy, False)

        threading.Thread(target=work, daemon=True).start()

    def on_server_pick(label: str) -> None:
        if busy["v"] or label not in menu_ids:
            refresh_server_menu()
            return
        switch_server(menu_ids[label])

    server_menu.configure(command=on_server_pick)

    def on_mode_pick(mode: str) -> None:
        if busy["v"] or mode == current_mode["v"]:
            return
        was_on = core.is_obhod_on()
        previous_mode = current_mode["v"]
        core.emit_log(f"Смена режима · {core.MODE_NAMES.get(previous_mode, previous_mode)} → {core.MODE_NAMES.get(mode, mode)}", "CMD")

        def work() -> None:
            ui(set_busy, True)
            try:
                if was_on:
                    ui(set_disconnecting_ui, "Остановка текущего режима…")
                    core.stop_obhod()
                    time.sleep(1)
                current_mode["v"] = mode
                core.set_mode(mode)
                srv = core.active_server_or_none()
                if srv and not core.native_protocol(srv):
                    core.write_config(mode)
                ui(apply_mode_ui)
                if was_on:
                    ui(set_connecting_ui, f"Подключение ({core.MODE_NAMES[mode]})…")
                    ok, msg = core.start_obhod()
                    ui(reset_monitor)
                    ui(set_ui, ok, msg if ok else f"Режим «{core.MODE_NAMES[mode]}» · ошибка")
                else:
                    ui(lambda: detail_lbl.configure(text=f"Режим: {core.MODE_NAMES[mode]}", text_color=TEXT))
            except Exception as exc:
                ui(error_box, exc)
            finally:
                ui(set_busy, False)

        threading.Thread(target=work, daemon=True).start()

    for key, label in core.MODE_NAMES.items():
        mode_btns[key] = ctk.CTkButton(mode_row, text=label, height=34, corner_radius=2,
                                       font=font(13, True), command=lambda k=key: on_mode_pick(k))
        mode_btns[key].pack(side="left", expand=True, fill="x", padx=4)
        busy_widgets.append(mode_btns[key])

    def mode_colors():
        return ACCENT, ACCENT_DIM

    def set_ui(on: bool, detail: str = "") -> None:
        suppress_toggle["v"] = True
        m = current_mode["v"]
        on_color, on_dim = mode_colors()
        try:
            if on:
                switch.select()
                switch.configure(progress_color=on_color)
                connect_btn.configure(text="Отключить", fg_color=LINE, hover_color=HOVER, text_color=TEXT)
                status_dot.configure(text_color=on_color)
                status_lbl.configure(text="Подключено", text_color=on_color)
                srv = core.active_server_or_none()
                ks_note = " · Kill Switch" if core.get_options().get("kill_switch") else ""
                detail_lbl.configure(text=(detail or f"{srv['name'] if srv else ''} · {core.MODE_NAMES[m]}") + ks_note,
                                     text_color=TEXT)
                card.configure(border_color=on_dim)
            else:
                switch.deselect()
                switch.configure(progress_color=ACCENT)
                connect_btn.configure(text="Подключить", fg_color=ACCENT, hover_color=TEXT, text_color=BG)
                status_dot.configure(text_color=OFF)
                status_lbl.configure(text="Не подключено", text_color=TEXT)
                detail_lbl.configure(text=detail or "Трафик идёт как обычно", text_color=MUTED)
                card.configure(border_color=LINE)
        finally:
            suppress_toggle["v"] = False

    def set_connecting_ui(detail: str = "Установка защищённого туннеля…") -> None:
        suppress_toggle["v"] = True
        try:
            switch.select()
            switch.configure(progress_color=WARN)
            connect_btn.configure(text="Подключение…")
            status_dot.configure(text_color=WARN)
            status_lbl.configure(text="Подключение…", text_color=WARN)
            detail_lbl.configure(text=detail, text_color=TEXT)
            card.configure(border_color="#5a5a5a")
        finally:
            suppress_toggle["v"] = False

    def set_disconnecting_ui(detail: str = "Безопасная остановка туннеля…") -> None:
        suppress_toggle["v"] = True
        try:
            switch.deselect()
            switch.configure(progress_color="#bdbdbd")
            connect_btn.configure(text="Отключение…")
            status_dot.configure(text_color="#bdbdbd")
            status_lbl.configure(text="Отключение…", text_color="#bdbdbd")
            detail_lbl.configure(text=detail, text_color=TEXT)
            card.configure(border_color="#505050")
        finally:
            suppress_toggle["v"] = False

    def set_busy(v: bool) -> None:
        busy["v"] = v
        state = "disabled" if v else "normal"
        for widget in busy_widgets:
            try:
                widget.configure(state=state)
            except Exception:
                pass
        if not v:
            apply_mode_ui()

    def _run_and_log_diagnostics(reason: str = "По запросу") -> dict:
        srv = core.active_server_or_none()
        on = core.is_obhod_on()
        core.emit_log(f"=== Диагностика сети ({reason}) ===", "DIAG")
        result = run_diagnostics(srv, vpn_on=on)
        for line in result["summary_lines"]:
            core.emit_log(line, "DIAG")
        return result

    def on_toggle() -> None:
        if suppress_toggle["v"] or busy["v"]:
            return
        want_on = not bool(switch.get())
        if want_on and core.active_server_or_none() is None:
            show_view("add_profile")
            return
        if want_on and "awg_id" in (core.active_server_or_none() or {}):
            from obhod_awg import driver_available
            if not driver_available() and not messagebox.askyesno(
                "OBHOD", "Установить AmneziaWG для подключения этого профиля?", parent=root
            ):
                return
        set_busy(True)
        wanted_on["v"] = want_on
        reconnect["n"] = 0

        def work() -> None:
            ui(set_busy, True)
            try:
                if want_on:
                    ui(set_connecting_ui)
                    ok, msg = core.start_obhod()
                    ui(reset_monitor)
                    ui(set_ui, ok, msg if ok else "Ошибка запуска")
                    if not ok:
                        wanted_on["v"] = False
                        if core.get_options().get("log_level") in ("standard", "diagnostic"):
                            _run_and_log_diagnostics("Сбой подключения")
                        ui(error_box, msg)
                else:
                    ui(set_disconnecting_ui)
                    core.stop_obhod()
                    ui(reset_monitor)
                    ui(set_ui, False, "Выключено")
            except Exception as exc:
                wanted_on["v"] = False
                ui(set_ui, False, "Ошибка")
                ui(error_box, exc)
            finally:
                ui(set_busy, False)

        threading.Thread(target=work, daemon=True).start()

    connect_btn.configure(command=on_toggle)

    # ── live terminal (home view) ──
    terminal_frame = ctk.CTkFrame(home_view, fg_color=BG, corner_radius=2, border_width=1, border_color=LINE)
    terminal_bar = ctk.CTkFrame(terminal_frame, fg_color="transparent", height=30)
    terminal_bar.pack(fill="x", padx=12, pady=(8, 4))
    ctk.CTkLabel(terminal_bar, text=">_  ЖУРНАЛ", font=font(11, True, True), text_color=MUTED).pack(side="left")
    terminal_box = ctk.CTkTextbox(terminal_frame, height=110, corner_radius=2, border_width=0, fg_color=PANEL,
                                  text_color=TEXT, scrollbar_button_color=LINE,
                                  scrollbar_button_hover_color=HOVER, font=font(11, mono=True), wrap="word",
                                  activate_scrollbars=True)
    terminal_box.pack(fill="x", padx=10, pady=(0, 10))
    for tag, color in (("INFO", TEXT), ("CMD", MUTED), ("OK", ACCENT), ("WARN", WARN),
                       ("ERROR", DANGER), ("CORE", MUTED), ("DIAG", TEXT), ("NET", MUTED)):
        terminal_box.tag_config(tag, foreground=color)
    terminal_box.configure(state="disabled")

    def append_console(line: str, level: str = "INFO") -> None:
        clean = re.sub(r"\x1b\[[0-9;]*m", "", str(line)).replace("\r", "").rstrip()
        if not clean:
            return
        terminal_box.configure(state="normal")
        lvl = level if level in {"INFO", "CMD", "OK", "WARN", "ERROR", "CORE", "DIAG", "NET"} else "INFO"
        terminal_box.insert("end", clean + "\n", lvl)
        try:
            total_lines = int(terminal_box.index("end-1c").split(".", 1)[0])
            if total_lines > 700:
                terminal_box.delete("1.0", f"{total_lines - 600}.0")
        except Exception:
            pass
        terminal_box.see("end")
        terminal_box.configure(state="disabled")

    def queue_console(level: str, message: str) -> None:
        if level == "NET":
            return  # Keep console readable; NET probes go to file log in diagnostic mode.
        stamp = time.strftime("%H:%M:%S")
        marker = {"CMD": "$", "OK": "+", "WARN": "!", "ERROR": "x", "INFO": ">", "DIAG": "#"}.get(level, ">")
        ui(append_console, f"[{stamp}] {marker} {message}", level)

    def clear_console() -> None:
        terminal_box.configure(state="normal")
        terminal_box.delete("1.0", "end")
        terminal_box.configure(state="disabled")
        append_console(f"[{time.strftime('%H:%M:%S')}] $ console --clear", "CMD")

    ctk.CTkButton(terminal_bar, text="очистить", width=66, height=22, corner_radius=2, fg_color=LINE,
                  hover_color=HOVER, text_color=MUTED, font=font(10, mono=True),
                  command=clear_console).pack(side="right")
    core.set_log_sink(queue_console)
    append_console(f"[{time.strftime('%H:%M:%S')}] $ obhod --live-log", "CMD")
    append_console(f"[{time.strftime('%H:%M:%S')}] + монитор готов · v{core.APP_VERSION}", "OK")

    core_log = P.log_path()
    tail_state = {"offset": core_log.stat().st_size if core_log.is_file() else 0, "buffer": b""}

    def poll_core_log() -> None:
        try:
            path = P.log_path()
            if path.is_file():
                size = path.stat().st_size
                if size < tail_state["offset"]:
                    tail_state["offset"] = 0
                    tail_state["buffer"] = b""
                if size > tail_state["offset"]:
                    with open(path, "rb") as stream:
                        stream.seek(tail_state["offset"])
                        chunk = stream.read(65536)
                        tail_state["offset"] = stream.tell()
                    data = tail_state["buffer"] + chunk
                    tail_state["buffer"] = b""
                    for raw in data.splitlines(keepends=True):
                        if raw.endswith((b"\n", b"\r")):
                            line_txt = raw.decode("utf-8", "replace").strip()
                            append_console("sing-box > " + line_txt, "CORE")
                            if core.get_options().get("log_level") == "diagnostic":
                                obhod_log.write_entry(
                                    obhod_log.resolve_log_dir(core.get_options().get("log_dir", ""), P.app_dir()),
                                    "CORE", "sing-box > " + line_txt,
                                    mode="diagnostic", enabled=core.get_options().get("log_enabled", True),
                                )
                        else:
                            tail_state["buffer"] = raw
                    if len(tail_state["buffer"]) > 8192:
                        append_console("sing-box > " + tail_state["buffer"].decode("utf-8", "replace"), "CORE")
                        tail_state["buffer"] = b""
        except Exception as exc:
            append_console(f"[{time.strftime('%H:%M:%S')}] ! чтение логов: {exc}", "WARN")
        finally:
            root.after(400, poll_core_log)

    root.after(400, poll_core_log)

    # ── footer (home view) ──
    footer = ctk.CTkFrame(home_view, fg_color=BG, corner_radius=0)
    footer.pack(fill="x", side="bottom", padx=20, pady=(8, 12))

    def toggle_log():
        if terminal_frame.winfo_manager():
            terminal_frame.pack_forget()
            log_btn.configure(text="Журнал")
        else:
            terminal_frame.pack(fill="x", padx=20, pady=(10, 0), before=footer)
            log_btn.configure(text="Скрыть журнал")

    def do_check() -> None:
        if busy["v"]:
            return
        core.emit_log("Проверка внешнего IP и защиты…", "CMD")

        def work() -> None:
            ui(set_busy, True)
            ui(lambda: ip_lbl.configure(text="Проверка VPS…", text_color=MUTED))
            try:
                srv = core.active_server_or_none()
                connected = core.is_obhod_on()
                profile = connected and srv is not None and "outbound" in srv
                native = connected and bool(core.native_protocol(srv))
                privacy = current_mode["v"] == "privacy" and connected and not native
                if privacy:
                    ok, val = core.privacy_status()
                elif profile:
                    ok, val = core.profile_tunnel_ip()
                else:
                    ok, val = core.tunnel_ip()
                if ok:
                    core.emit_log(f"Проверка завершена · {val}", "OK")
                    match = profile or native or (srv is not None and not core.native_protocol(srv) and val == core.server_ip(srv))
                    color = PRIVACY_CLR if privacy else (ACCENT if match else DANGER)
                    if profile:
                        text = val if privacy else f"IP профиля  {val}"
                    else:
                        text = f"Защита  {val}" if privacy else f"Внешний IP  {val}" + ("" if match else "  (не VPS)")
                    ui(lambda: ip_lbl.configure(text=text, text_color=color))
                else:
                    core.emit_log(f"Проверка не пройдена · {val}", "ERROR")
                    ui(lambda: ip_lbl.configure(text=f"Ошибка: {val[:44]}", text_color=DANGER))
            except Exception as exc:
                ui(lambda: ip_lbl.configure(text=f"Ошибка: {str(exc)[:44]}", text_color=DANGER))
            finally:
                ui(set_busy, False)

        threading.Thread(target=work, daemon=True).start()

    check_btn = ctk.CTkButton(footer, text="Проверить внешний IP", height=34, corner_radius=2, fg_color=LINE,
                              hover_color=HOVER, text_color=TEXT, font=font(13), command=do_check)
    check_btn.pack(side="left", fill="x", expand=True, padx=(0, 6))
    busy_widgets.append(check_btn)
    log_btn = ctk.CTkButton(footer, text="Скрыть журнал", width=116, height=34, corner_radius=2,
                            fg_color=LINE, hover_color=HOVER, text_color=TEXT, command=toggle_log)
    log_btn.pack(side="right")
    terminal_frame.pack(fill="x", padx=20, pady=(10, 0), before=footer)

    # ── helper modal for QR share (small overlay) ──
    def show_share(server: dict) -> None:
        link = core.export_link(server)
        win = ctk.CTkToplevel(root)
        win.title(f"{core.APP_NAME} · Телефон · {server['name']}")
        win.geometry("460x620")
        win.configure(fg_color=BG)
        win.transient(root)
        win.after(200, lambda: P.set_window_icon(win))
        win.after(220, lambda: apply_caption(win, BG, TEXT))
        ctk.CTkLabel(win, text=f"Подключить телефон к «{server['name']}»", font=font(15, True),
                     text_color=TEXT).pack(pady=(16, 4), padx=16, anchor="w")
        ctk.CTkLabel(win, text="Откройте OBHOD на Android → «+» → «Сканировать QR».",
                     font=font(11), text_color=MUTED, wraplength=420, justify="left").pack(padx=16, anchor="w")
        try:
            import qrcode
            from PIL import Image as PilImage

            qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_L, box_size=8, border=3)
            qr.add_data(link)
            qr.make(fit=True)
            img = qr.make_image(fill_color="black", back_color="white").convert("RGB").resize((320, 320), PilImage.NEAREST)
            photo = ctk.CTkImage(light_image=img, dark_image=img, size=(320, 320))
            ctk.CTkLabel(win, text="", image=photo).pack(pady=10)
        except Exception as exc:
            ctk.CTkLabel(win, text=f"QR недоступен: {exc}", text_color=DANGER, font=font(11)).pack(pady=10)
        box = ctk.CTkTextbox(win, height=68, font=font(10, mono=True), fg_color=PANEL, wrap="char")
        box.pack(fill="x", padx=16)
        box.insert("1.0", link)
        box.configure(state="disabled")
        row = ctk.CTkFrame(win, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=10)

        def copy() -> None:
            win.clipboard_clear()
            win.clipboard_append(link)
            copy_btn.configure(text="Скопировано ✓")

        def save_android() -> None:
            path = filedialog.asksaveasfilename(parent=win, title="Профиль для Android",
                                                initialfile=f"OBHOD-{server['name']}.json",
                                                defaultextension=".json", filetypes=[("sing-box JSON", "*.json")])
            if not path:
                return
            try:
                Path(path).write_text(json.dumps(core.export_android_profile(server), ensure_ascii=False, indent=2),
                                      encoding="utf-8")
                info_box("Профиль сохранён.", parent=win)
            except Exception as exc:
                error_box(exc, parent=win)

        copy_btn = small_btn(row, "Копировать ссылку", copy)
        copy_btn.pack(side="left", expand=True, fill="x", padx=(0, 4))
        small_btn(row, "Файл для Android…", save_android).pack(side="left", expand=True, fill="x", padx=(4, 0))

    # ════════════════════ VIEW 2: PROFILES ════════════════════
    profiles_view = views["profiles"]
    prof_top = ctk.CTkFrame(profiles_view, fg_color="transparent")
    prof_top.pack(fill="x", padx=24, pady=(14, 8))
    small_btn(prof_top, "← Главная", lambda: show_view("home"), width=96, height=32).pack(side="left")
    ctk.CTkLabel(prof_top, text="Профили", font=font(18, True), text_color=TEXT).pack(side="left", padx=12)
    small_btn(prof_top, "+ Добавить профиль", lambda: show_view("add_profile"),
              color=ACCENT, hover=TEXT, text_color=BG, width=156, height=32).pack(side="right")

    def ping_all_profiles() -> None:
        servers = core.list_servers()
        if not servers:
            return
        ping_all_btn.configure(state="disabled", text="Пинг…")

        def work() -> None:
            res = failover.measure_all_servers(servers)
            profile_latencies.update(res)
            ui(lambda: (ping_all_btn.configure(state="normal", text="Пинг всех"), render_profiles_list(force=True)))

        threading.Thread(target=work, daemon=True).start()

    def refresh_all_subs() -> None:
        subs = core.get_subscriptions()
        if not subs:
            info_box("Нет сохранённых подписок. Добавь HTTPS-ссылку подписки через «+ Добавить профиль».")
            return
        sub_refresh_btn.configure(state="disabled", text="Обновление…")

        def work() -> None:
            total, errs = 0, []
            for sub in subs:
                try:
                    cnt, _ = core.refresh_subscription(sub["url"])
                    total += cnt
                except Exception as exc:
                    errs.append(f"{sub.get('name', sub['url'])}: {exc}")

            def done() -> None:
                sub_refresh_btn.configure(state="normal", text="Подписки")
                refresh_server_menu()
                render_profiles_list(force=True)
                if errs:
                    error_box("Ошибки обновления подписок:\n" + "\n".join(errs[:4]))
                else:
                    info_box(f"Подписки обновлены · профилей: {total}")

            ui(done)

        threading.Thread(target=work, daemon=True).start()

    ping_all_btn = small_btn(prof_top, "Пинг всех", ping_all_profiles, width=88, height=32)
    ping_all_btn.pack(side="right", padx=(0, 6))
    sub_refresh_btn = small_btn(prof_top, "Подписки", refresh_all_subs, width=88, height=32)
    sub_refresh_btn.pack(side="right", padx=(0, 6))

    def open_profile_settings_dialog(server: dict) -> None:
        dlg = ctk.CTkToplevel(root)
        dlg.title(f"Настройки профиля · {server['name']}")
        dlg.geometry("420x360")
        dlg.resizable(False, False)
        dlg.configure(fg_color=BG)
        dlg.transient(root)
        dlg.grab_set()
        opts = server.get("profile_options") or {}
        frame = ctk.CTkFrame(dlg, fg_color=PANEL, corner_radius=4, border_width=1, border_color=LINE)
        frame.pack(fill="both", expand=True, padx=16, pady=16)
        frame.grid_columnconfigure(1, weight=1)
        fields = [
            ("Название", "name", server.get("name", "")),
            ("Группа", "group", opts.get("group", "")),
            ("DNS (DoH)", "doh_server", opts.get("doh_server", "")),
            ("MTU", "mtu", str(opts.get("mtu", "")) if opts.get("mtu") else ""),
            ("SNI (оверрайд)", "sni", opts.get("sni", "")),
            ("Приоритет (1..999)", "priority", str(opts.get("priority", 100))),
        ]
        entries = {}
        for row_i, (lbl, key, val) in enumerate(fields):
            ctk.CTkLabel(frame, text=lbl, font=font(12), text_color=MUTED).grid(
                row=row_i, column=0, sticky="w", padx=12, pady=6)
            ent = ctk.CTkEntry(frame, font=font(12), fg_color=PANEL2, border_color=LINE)
            ent.insert(0, str(val))
            ent.grid(row=row_i, column=1, sticky="ew", padx=12, pady=6)
            entries[key] = ent

        def save_prof() -> None:
            try:
                core.update_profile_options(
                    server["id"],
                    name=entries["name"].get().strip(),
                    group=entries["group"].get().strip(),
                    doh_server=entries["doh_server"].get().strip(),
                    mtu=entries["mtu"].get().strip(),
                    sni=entries["sni"].get().strip(),
                    priority=entries["priority"].get().strip() or 100,
                )
            except Exception as exc:
                error_box(str(exc), parent=dlg)
                return
            dlg.destroy()
            refresh_server_menu()
            render_profiles_list(force=True)

        row_btns = ctk.CTkFrame(frame, fg_color="transparent")
        row_btns.grid(row=len(fields), column=0, columnspan=2, sticky="ew", padx=12, pady=(12, 10))
        small_btn(row_btns, "Отмена", dlg.destroy, width=88, height=32).pack(side="left")
        small_btn(row_btns, "Сохранить", save_prof, color=ACCENT, hover=TEXT, text_color=BG,
                  width=110, height=32).pack(side="right")

    profiles_list_frame = ctk.CTkScrollableFrame(profiles_view, fg_color=BG)
    profiles_list_frame.pack(fill="both", expand=True, padx=20, pady=(0, 14))

    def render_profiles_list(*, force: bool = True) -> None:
        data = core.load_servers()
        sig = (data.get("active"), tuple((s.get("id"), s.get("name"), s.get("host")) for s in data["servers"]))
        if not force and profiles_cache["sig"] == sig:
            return
        profiles_cache["sig"] = sig
        for child in profiles_list_frame.winfo_children():
            child.destroy()
        if not data["servers"]:
            ctk.CTkLabel(profiles_list_frame,
                         text="Профилей пока нет.\nНажми «+ Добавить профиль», чтобы вставить ссылку, выбрать файл или подключить VPS.",
                         font=font(12), text_color=MUTED, justify="center").pack(pady=40)
            return
        for server in data["servers"]:
            active = server["id"] == data.get("active")
            box = ctk.CTkFrame(profiles_list_frame, fg_color=PANEL, corner_radius=4, border_width=1,
                               border_color=ACCENT if active else LINE)
            box.pack(fill="x", pady=5, padx=4)
            head = ctk.CTkFrame(box, fg_color="transparent")
            head.pack(fill="x", padx=12, pady=(10, 0))
            ctk.CTkLabel(head, text=server["name"], font=font(14, True), text_color=TEXT).pack(side="left")
            if active:
                ctk.CTkLabel(head, text="активный", font=font(10, True), text_color=BG, fg_color=ACCENT,
                             corner_radius=4, padx=6).pack(side="left", padx=8)
            grp = (server.get("profile_options") or {}).get("group")
            if grp:
                ctk.CTkLabel(head, text=str(grp)[:24], font=font(10), text_color=MUTED, fg_color=PANEL2,
                             corner_radius=4, padx=6).pack(side="left", padx=(4, 0))
            if server["id"] in profile_latencies:
                rtt_val = profile_latencies[server["id"]]
                rtt_txt = f"{rtt_val} мс" if rtt_val is not None else "тайм-аут"
                ctk.CTkLabel(head, text=rtt_txt, font=font(11, mono=True),
                             text_color=TEXT if rtt_val is not None else DANGER).pack(side="right")
            transports = []
            if core.native_protocol(server):
                transports.append(core.native_protocol(server))
            if server.get("outbound"):
                outbound = server["outbound"]
                transports.append(f"{outbound['type'].upper()}/{outbound['server_port']}")
            if server.get("hy2"):
                transports.append(f"Hy2 UDP/{server['hy2']['port']}")
            if server.get("ss"):
                transports.append(f"SS TCP/{server['ss']['port']}")
            status = ctk.CTkLabel(
                box,
                text=f"{server['host']}   ·   {'  +  '.join(transports)}   ·   добавлен {server.get('added', '—')}",
                font=font(11, mono=True), text_color=MUTED, anchor="w",
            )
            status.pack(fill="x", padx=12, pady=(2, 6))
            btns = ctk.CTkFrame(box, fg_color="transparent")
            btns.pack(fill="x", padx=10, pady=(0, 10))

            def use(s=server) -> None:
                if busy["v"]:
                    return
                switch_server(s["id"])
                root.after(350, render_profiles_list)

            def probe(s=server, label=status) -> None:
                label.configure(text="проверка…", text_color=MUTED)

                def work() -> None:
                    ok, text = core.probe_server(s)
                    ui(lambda: label.winfo_exists() and label.configure(
                        text=f"{s['host']}   ·   {text}", text_color=ACCENT if ok else DANGER))

                threading.Thread(target=work, daemon=True).start()

            def rename(s=server) -> None:
                dialog = ctk.CTkInputDialog(text="Новое название:", title="Переименовать")
                value = (dialog.get_input() or "").strip()
                if value:
                    core.update_server(s["id"], name=value[:40])
                    refresh_server_menu()
                    render_profiles_list()

            def delete(s=server) -> None:
                if s["id"] == core.load_servers().get("active") and core.is_obhod_on():
                    error_box("Это активный профиль, и туннель включён. Сначала отключи VPN или выбери другой профиль.")
                    return
                if messagebox.askyesno(core.APP_NAME, f"Удалить «{s['name']}» из списка?", parent=root):
                    core.remove_server(s["id"])
                    refresh_server_menu()
                    render_profiles_list()

            if not active:
                small_btn(btns, "Выбрать", use, color=ACCENT, hover=TEXT, text_color=BG, width=82).pack(side="left", padx=2)
            if server.get("hy2") or server.get("ss"):
                small_btn(btns, "Телефон / QR", lambda s=server: show_share(s), width=106).pack(side="left", padx=2)
            if core.native_protocol(server):
                small_btn(btns, "Настроить", lambda s=server: open_inline_native_editor(s), width=88).pack(side="left", padx=2)
            else:
                small_btn(btns, "Настроить", lambda s=server: open_profile_settings_dialog(s), width=88).pack(side="left", padx=2)
                small_btn(btns, "Проверить", probe, width=86).pack(side="left", padx=2)
            small_btn(btns, "Имя", rename, width=54).pack(side="left", padx=2)
            small_btn(btns, "Удалить", delete, color="#303030", hover="#4a4a4a", text_color=DANGER, width=76).pack(side="right", padx=2)

    # ════════════════════ VIEW 2b: INLINE NATIVE EDITOR ════════════════════
    native_view = views["native_editor"]
    native_state = {"server": None}
    nat_top = ctk.CTkFrame(native_view, fg_color="transparent")
    nat_top.pack(fill="x", padx=24, pady=(14, 4))
    small_btn(nat_top, "← Профили", lambda: show_view("profiles"), width=102, height=32).pack(side="left")
    nat_title = ctk.CTkLabel(nat_top, text="Конфигурация", font=font(17, True), text_color=TEXT)
    nat_title.pack(side="left", padx=12)
    nat_hint = ctk.CTkLabel(native_view, text="Конфиг может содержать пароль и ключ. Не отправляй его другим.",
                            font=font(11), text_color=MUTED, wraplength=560, justify="left")
    nat_hint.pack(anchor="w", padx=24, pady=(0, 6))
    nat_box = ctk.CTkTextbox(native_view, fg_color=PANEL, font=font(12, mono=True), wrap="none")
    nat_box.pack(fill="both", expand=True, padx=24, pady=(0, 10))
    nat_row = ctk.CTkFrame(native_view, fg_color="transparent")
    nat_row.pack(fill="x", padx=24, pady=(0, 14))

    def open_inline_native_editor(server: dict) -> None:
        protocol = core.native_protocol(server)
        if not protocol or busy["v"]:
            return
        native_state["server"] = server
        nat_title.configure(text=f"{protocol}  /  {server['name']}")
        nat_hint.configure(text="Конфиг может содержать пароль и ключ. Не отправляй его другим.", text_color=MUTED)
        nat_box.configure(state="normal")
        nat_box.delete("1.0", "end")
        nat_box.configure(state="disabled")
        nat_reveal_btn.configure(state="normal")
        nat_save_btn.configure(state="disabled")
        show_view("native_editor")

    def nat_reveal() -> None:
        server = native_state["server"]
        if not server:
            return
        try:
            with core.native_path(server).open(encoding="utf-8-sig") as stream:
                text = stream.read(256 * 1024 + 1)
            if len(text) > 256 * 1024:
                raise ValueError()
            nat_box.configure(state="normal")
            nat_box.delete("1.0", "end")
            nat_box.insert("1.0", text)
            nat_reveal_btn.configure(state="disabled")
            nat_save_btn.configure(state="normal")
        except (OSError, ValueError):
            nat_hint.configure(text="Не удалось открыть сохранённый профиль.", text_color=DANGER)

    def nat_save() -> None:
        server = native_state["server"]
        if not server:
            return
        if busy["v"] or (core.is_obhod_on() and (core.active_server_or_none() or {}).get("id") == server["id"]):
            nat_hint.configure(text="Отключи этот профиль перед сохранением.", text_color=WARN)
            return
        try:
            core.save_native_config(server, nat_box.get("1.0", "end-1c"))
            core.emit_log(f"Конфиг профиля «{server['name']}» обновлён", "OK")
            show_view("profiles")
        except (OSError, ValueError) as exc:
            nat_hint.configure(text=str(exc) if isinstance(exc, ValueError) else "Не удалось сохранить профиль.",
                               text_color=DANGER)

    nat_reveal_btn = small_btn(nat_row, "Показать и редактировать", nat_reveal, width=190, height=34)
    nat_reveal_btn.pack(side="left")
    nat_save_btn = small_btn(nat_row, "Сохранить", nat_save, color=ACCENT, hover=TEXT, text_color=BG, width=120, height=34)
    nat_save_btn.configure(state="disabled")
    nat_save_btn.pack(side="right")

    # ════════════════════ VIEW 3: ADD PROFILE (Link / File / VPS) ════════════════════
    add_view = views["add_profile"]
    add_top = ctk.CTkFrame(add_view, fg_color="transparent")
    add_top.pack(fill="x", padx=24, pady=(14, 6))
    small_btn(add_top, "← Профили", lambda: show_view("profiles"), width=102, height=32).pack(side="left")
    ctk.CTkLabel(add_top, text="Добавить профиль", font=font(18, True), text_color=TEXT).pack(side="left", padx=12)

    add_tabs = ctk.CTkTabview(add_view, fg_color=PANEL, segmented_button_selected_color=HOVER,
                              segmented_button_selected_hover_color="#555555", text_color=TEXT)
    add_tabs.pack(fill="both", expand=True, padx=24, pady=(0, 14))

    # Tab A: Link / Subscription
    tab_link = add_tabs.add("Ссылка / подписка")
    ctk.CTkLabel(tab_link,
                 text="Вставь HTTPS-ссылку подписки (включая HWID), VLESS, Trojan, Hysteria2, Shadowsocks, "
                      "обёртку incy:// или ссылку obhod://.",
                 font=font(12), text_color=MUTED, wraplength=440, justify="left").pack(anchor="w", padx=8, pady=(6, 8))
    link_box = ctk.CTkTextbox(tab_link, height=180, font=font(11, mono=True), fg_color=PANEL2, wrap="char")
    link_box.pack(fill="both", expand=True, padx=8, pady=(0, 8))
    link_status = ctk.CTkLabel(tab_link, text="", font=font(12), text_color=MUTED, wraplength=440, justify="left")
    link_status.pack(anchor="w", padx=8, pady=(0, 8))

    def finish_link_import(profiles: list[dict]) -> None:
        try:
            for profile in profiles:
                core.add_server(profile)
        except Exception as exc:
            link_status.configure(text=str(exc), text_color=DANGER)
            link_import_btn.configure(state="normal")
            return
        link_box.delete("1.0", "end")
        link_status.configure(text=f"Импортировано профилей: {len(profiles)}", text_color=ACCENT)
        link_import_btn.configure(state="normal")
        refresh_server_menu()
        core.emit_log(f"Импортировано профилей: {len(profiles)}", "OK")
        show_view("profiles")

    def failed_link_import(message: str) -> None:
        link_status.configure(text=message, text_color=DANGER)
        link_import_btn.configure(state="normal")
        error_box(message)

    def do_link_import() -> None:
        text = link_box.get("1.0", "end").strip()
        if not text:
            return
        link_import_btn.configure(state="disabled")
        link_status.configure(text="Загрузка и проверка профилей…", text_color=MUTED)

        def work() -> None:
            from obhod_profiles import fetch_subscription, parse_profiles, unwrap_profile_link
            try:
                if text.startswith("obhod://"):
                    profiles = [core.import_link(text)]
                else:
                    resolved = unwrap_profile_link(text)
                    if resolved.lower().startswith("https://"):
                        profiles, meta = fetch_subscription(resolved)
                        entry = core.save_subscription(resolved, meta=meta)
                        for p in profiles:
                            opts = dict(p.get("profile_options") or {})
                            opts["subscription_url"] = resolved
                            if entry.get("name"):
                                opts["group"] = entry["name"]
                            p["profile_options"] = opts
                    else:
                        profiles = parse_profiles(resolved)
                ui(finish_link_import, profiles)
            except ValueError as exc:
                ui(failed_link_import, str(exc))
            except Exception:
                ui(failed_link_import, "Не удалось прочитать ссылку или загрузить подписку.")

        threading.Thread(target=work, daemon=True).start()

    link_import_btn = ctk.CTkButton(tab_link, text="Импортировать", height=38, corner_radius=4, fg_color=ACCENT,
                                    hover_color=TEXT, text_color=BG, font=font(13, True), command=do_link_import)
    link_import_btn.pack(fill="x", padx=8, pady=(0, 8))

    # Tab B: File (.conf / .ovpn / .json / .txt)
    tab_file = add_tabs.add("Файл")
    ctk.CTkLabel(tab_file,
                 text="Поддерживаются конфиги AmneziaWG (.conf), OpenVPN (.ovpn), sing-box (.json) "
                      "и текстовые списки VPN-ссылок (.txt).",
                 font=font(12), text_color=MUTED, wraplength=440, justify="left").pack(anchor="w", padx=8, pady=(12, 16))
    file_status = ctk.CTkLabel(tab_file, text="", font=font(12), text_color=MUTED, wraplength=440, justify="left")
    file_status.pack(anchor="w", padx=8, pady=(0, 12))

    def do_file_import() -> None:
        path = filedialog.askopenfilename(parent=root, title="Файл VPN-профиля",
                                          filetypes=[("VPN-профили", "*.conf *.ovpn *.json *.txt"), ("Все файлы", "*.*")])
        if not path:
            return
        try:
            p = Path(path)
            if p.suffix.lower() in (".conf", ".ovpn"):
                if busy["v"] or core.is_obhod_on():
                    error_box("Отключи текущий VPN перед импортом.")
                    return
                importer = core.import_ovpn if p.suffix.lower() == ".ovpn" else core.import_awg
                record = importer(p, make_active=True)
                refresh_server_menu()
                core.emit_log(f"Профиль {core.native_protocol(record)} импортирован", "OK")
                file_status.configure(text=f"Импортирован: {record['name']}", text_color=ACCENT)
                show_view("profiles")
                return
            if p.stat().st_size > 2 * 1024 * 1024:
                raise ValueError("Файл слишком большой.")
            try:
                profiles = [core.import_file(p)]
            except (ValueError, KeyError):
                from obhod_profiles import parse_profiles
                profiles = parse_profiles(p.read_text(encoding="utf-8-sig"))
            for profile in profiles:
                core.add_server(profile)
            refresh_server_menu()
            core.emit_log(f"Импортировано профилей из файла: {len(profiles)}", "OK")
            show_view("profiles")
        except Exception as exc:
            file_status.configure(text=str(exc), text_color=DANGER)
            error_box(exc)

    ctk.CTkButton(tab_file, text="Выбрать файл (.conf / .ovpn / .json / .txt)…", height=42, corner_radius=4,
                  fg_color=ACCENT, hover_color=TEXT, text_color=BG, font=font(13, True),
                  command=do_file_import).pack(fill="x", padx=8, pady=8)

    # Tab C: VPS (SSH)
    tab_vps = add_tabs.add("Адрес VPS (SSH)")
    vps_scroll = ctk.CTkScrollableFrame(tab_vps, fg_color="transparent")
    vps_scroll.pack(fill="both", expand=True)
    ctk.CTkLabel(vps_scroll,
                 text="Свежая VM на Debian/Ubuntu. Приложение зайдёт по SSH, установит sing-box, "
                      "сгенерирует ключи и добавит сервер. Если OBHOD уже стоит — заберёт его параметры.",
                 font=font(11), text_color=MUTED, wraplength=440, justify="left").pack(anchor="w", padx=6, pady=(4, 8))
    vps_form = ctk.CTkFrame(vps_scroll, fg_color=PANEL2, corner_radius=6)
    vps_form.pack(fill="x", padx=4, pady=4)
    vps_form.grid_columnconfigure(1, weight=1)
    vps_entries: dict = {}

    def vps_field(row: int, label: str, key: str, default: str = "", show: str = ""):
        ctk.CTkLabel(vps_form, text=label, font=font(12), text_color=MUTED).grid(
            row=row, column=0, sticky="w", padx=(10, 8), pady=4)
        entry = ctk.CTkEntry(vps_form, font=font(12), show=show, fg_color=PANEL, border_color=LINE)
        entry.insert(0, default)
        entry.grid(row=row, column=1, sticky="ew", padx=(0, 10), pady=4)
        vps_entries[key] = entry
        return entry

    vps_field(0, "Название", "name", "")
    vps_field(1, "IP / хост VM", "host", "")
    vps_field(2, "SSH-порт", "port", "22")
    vps_field(3, "Пользователь", "user", "root")
    vps_field(4, "Пароль", "password", "", show="•")
    vps_key_entry = vps_field(5, "…или ключ SSH", "key", "")

    def browse_ssh_key() -> None:
        path = filedialog.askopenfilename(parent=root, title="Приватный ключ SSH",
                                          initialdir=str(Path.home() / ".ssh"))
        if path:
            vps_key_entry.delete(0, "end")
            vps_key_entry.insert(0, path)

    small_btn(vps_form, "…", browse_ssh_key, width=34, height=28).grid(row=5, column=2, padx=(0, 10))
    vps_field(6, "Порт Hysteria2 (UDP)", "hy2", "2080")
    vps_field(7, "Порт Shadowsocks (TCP)", "ss", "8388")

    vps_opts = ctk.CTkFrame(vps_scroll, fg_color="transparent")
    vps_opts.pack(fill="x", padx=6, pady=4)
    reuse_var = ctk.BooleanVar(value=True)
    key_var = ctk.BooleanVar(value=True)
    activate_var = ctk.BooleanVar(value=True)
    ctk.CTkCheckBox(vps_opts, text="Если OBHOD уже стоит — подключить без переустановки",
                    variable=reuse_var, font=font(12)).pack(anchor="w", pady=2)
    ctk.CTkCheckBox(vps_opts, text="Установить ключ доступа (дальше — вход без пароля)",
                    variable=key_var, font=font(12)).pack(anchor="w", pady=2)
    ctk.CTkCheckBox(vps_opts, text="Сразу сделать сервер активным",
                    variable=activate_var, font=font(12)).pack(anchor="w", pady=2)

    vps_log = ctk.CTkTextbox(vps_scroll, height=96, font=font(10, mono=True), fg_color="#070707",
                             text_color="#d1d1d1", wrap="word")
    vps_log.pack(fill="x", padx=4, pady=(6, 6))
    vps_log.configure(state="disabled")
    vps_running = {"v": False}

    def vps_dlog(msg: str, level: str = "INFO") -> None:
        core.emit_log(f"[VM] {msg}", level)

        def put() -> None:
            vps_log.configure(state="normal")
            vps_log.insert("end", f"{time.strftime('%H:%M:%S')}  {msg}\n")
            vps_log.see("end")
            vps_log.configure(state="disabled")

        ui(put)

    def start_vps_provision() -> None:
        if vps_running["v"]:
            return
        host = vps_entries["host"].get().strip()
        try:
            port = int(vps_entries["port"].get() or 22)
            hy2_port = int(vps_entries["hy2"].get() or 2080)
            ss_port = int(vps_entries["ss"].get() or 8388)
        except ValueError:
            error_box("Порты должны быть числами")
            return
        if not host:
            error_box("Укажите IP или хост VM")
            return
        if not vps_entries["password"].get() and not vps_entries["key"].get().strip():
            error_box("Нужен пароль root или путь к SSH-ключу")
            return
        name = vps_entries["name"].get().strip() or host
        import obhod_provision as prov

        vps_running["v"] = True
        vps_go_btn.configure(state="disabled", text="Установка…")
        prov_obj = prov.Provisioner(host, port, vps_entries["user"].get(), vps_entries["password"].get(),
                                    vps_entries["key"].get(), log=vps_dlog)

        def work() -> None:
            try:
                server = prov_obj.provision(name, hy2_port, ss_port, reuse_existing=reuse_var.get(),
                                            install_key=key_var.get())
                prov.verify_reachable(server, vps_dlog)
                added = core.add_server(server, make_active=False)
                vps_dlog(f"Сервер «{added['name']}» добавлен", "OK")

                def done() -> None:
                    vps_running["v"] = False
                    vps_go_btn.configure(state="normal", text="Установить и добавить")
                    refresh_server_menu()
                    if activate_var.get():
                        switch_server(added["id"])
                    info_box(f"Сервер «{added['name']}» готов.")
                    show_view("profiles")

                ui(done)
            except Exception as exc:
                vps_dlog(f"Ошибка: {exc}", "ERROR")

                def failed(err=str(exc)) -> None:
                    vps_running["v"] = False
                    vps_go_btn.configure(state="normal", text="Повторить")
                    error_box(err)

                ui(failed)

        threading.Thread(target=work, daemon=True).start()

    vps_go_btn = ctk.CTkButton(vps_scroll, text="Установить и добавить", height=38, corner_radius=4, fg_color=ACCENT,
                               hover_color=TEXT, text_color=BG, font=font(13, True), command=start_vps_provision)
    vps_go_btn.pack(fill="x", padx=4, pady=(2, 8))

    # ════════════════════ VIEW 4: SETTINGS (all settings in one tab) ════════════════════
    settings_view = views["settings"]
    set_top = ctk.CTkFrame(settings_view, fg_color="transparent")
    set_top.pack(fill="x", padx=24, pady=(14, 6))
    small_btn(set_top, "← Главная", lambda: show_view("home"), width=96, height=32).pack(side="left")
    ctk.CTkLabel(set_top, text="Настройки", font=font(18, True), text_color=TEXT).pack(side="left", padx=12)

    settings_tabs = ctk.CTkTabview(settings_view, fg_color=PANEL, segmented_button_selected_color=HOVER,
                                   segmented_button_selected_hover_color="#555555", text_color=TEXT)
    settings_tabs.pack(fill="both", expand=True, padx=24, pady=(0, 8))

    # ── Settings Tab 1: Общие (Kill Switch, Autostart, Network) ──
    tab_gen = settings_tabs.add("Общие")
    gen_scroll = ctk.CTkScrollableFrame(tab_gen, fg_color="transparent")
    gen_scroll.pack(fill="both", expand=True)

    ks_var = ctk.BooleanVar(value=False)
    autostart_var = ctk.BooleanVar(value=False)

    ks_box = ctk.CTkFrame(gen_scroll, fg_color=PANEL2, corner_radius=4, border_width=1, border_color=LINE)
    ks_box.pack(fill="x", pady=(4, 8), padx=2)
    ks_row = ctk.CTkFrame(ks_box, fg_color="transparent")
    ks_row.pack(fill="x", padx=12, pady=(10, 4))
    ctk.CTkLabel(ks_row, text="Kill Switch", font=font(13, True), text_color=TEXT).pack(side="left")
    ctk.CTkSwitch(ks_row, text="", variable=ks_var, progress_color=ACCENT, fg_color=OFF).pack(side="right")
    ctk.CTkLabel(ks_box,
                 text="Блокирует прямой выход в интернет при активном VPN или его обрыве. "
                      "Локальная сеть (LAN / роутер / локальные сервисы) остаётся доступной.",
                 font=font(11), text_color=MUTED, wraplength=440, justify="left").pack(anchor="w", padx=12, pady=(0, 10))

    auto_box = ctk.CTkFrame(gen_scroll, fg_color=PANEL2, corner_radius=4, border_width=1, border_color=LINE)
    auto_box.pack(fill="x", pady=(0, 8), padx=2)
    auto_row = ctk.CTkFrame(auto_box, fg_color="transparent")
    auto_row.pack(fill="x", padx=12, pady=(10, 4))
    ctk.CTkLabel(auto_row, text="Автозапуск с системой", font=font(13, True), text_color=TEXT).pack(side="left")
    ctk.CTkSwitch(auto_row, text="", variable=autostart_var, progress_color=ACCENT, fg_color=OFF).pack(side="right")
    ctk.CTkLabel(auto_box, text="Запускать OBHOD автоматически при входе в систему.",
                 font=font(11), text_color=MUTED, anchor="w").pack(anchor="w", padx=12, pady=(0, 10))

    net_box = ctk.CTkFrame(gen_scroll, fg_color=PANEL2, corner_radius=4, border_width=1, border_color=LINE)
    net_box.pack(fill="x", pady=(0, 8), padx=2)
    net_grid = ctk.CTkFrame(net_box, fg_color="transparent")
    net_grid.pack(fill="x", padx=12, pady=10)
    net_grid.grid_columnconfigure(1, weight=1)
    ctk.CTkLabel(net_grid, text="Выбор сервера", font=font(12), text_color=MUTED).grid(
        row=0, column=0, sticky="w", pady=5, padx=(0, 10))
    server_sel_labels = {v: k for k, v in core.SERVER_SELECTION_MODES.items()}
    server_sel_menu = ctk.CTkOptionMenu(net_grid, values=list(core.SERVER_SELECTION_MODES.values()), font=font(12),
                                        fg_color=LINE, button_color="#3e3e3e")
    server_sel_menu.grid(row=0, column=1, sticky="ew", pady=5)
    ctk.CTkLabel(net_grid, text="Транспорт (OBHOD)", font=font(12), text_color=MUTED).grid(
        row=1, column=0, sticky="w", pady=5, padx=(0, 10))
    transport_labels = {v: k for k, v in core.TRANSPORTS.items()}
    transport_menu = ctk.CTkOptionMenu(net_grid, values=list(core.TRANSPORTS.values()), font=font(12),
                                       fg_color=LINE, button_color="#3e3e3e")
    transport_menu.grid(row=1, column=1, sticky="ew", pady=5)
    ctk.CTkLabel(net_grid, text="DNS (DoH через VPN)", font=font(12), text_color=MUTED).grid(
        row=2, column=0, sticky="w", pady=5, padx=(0, 10))
    doh_entry = ctk.CTkEntry(net_grid, font=font(12), fg_color=PANEL, border_color=LINE)
    doh_entry.grid(row=2, column=1, sticky="ew", pady=5)
    ctk.CTkLabel(net_grid, text="MTU туннеля", font=font(12), text_color=MUTED).grid(
        row=3, column=0, sticky="w", pady=5, padx=(0, 10))
    mtu_entry = ctk.CTkEntry(net_grid, font=font(12), fg_color=PANEL, border_color=LINE)
    mtu_entry.grid(row=3, column=1, sticky="ew", pady=5)

    # ── helper: app picker widget ──
    def app_picker(parent, key: str):
        state: list[list[str]] = []
        icon_cache: dict[str, object] = {}

        holder = ctk.CTkFrame(parent, fg_color="transparent")
        holder.pack(fill="both", expand=True, pady=(4, 0))
        top = ctk.CTkFrame(holder, fg_color="transparent")
        top.pack(fill="x", pady=(0, 6))
        scroll = ctk.CTkScrollableFrame(holder, fg_color=PANEL2, corner_radius=4)
        scroll.pack(fill="both", expand=True)

        def icon_for(path: str):
            if not path:
                return None
            if path not in icon_cache:
                image = app_icons.load_icon(path, 20)
                icon_cache[path] = ctk.CTkImage(light_image=image, dark_image=image, size=(20, 20)) if image else None
            return icon_cache[path]

        def redraw() -> None:
            for widget in scroll.winfo_children():
                widget.destroy()
            if not state:
                ctk.CTkLabel(scroll, text="Пока пусто. Выбери .exe или впиши имя процесса.",
                             font=font(11), text_color=MUTED).pack(pady=16)
                return
            for index, (name, path) in enumerate(list(state)):
                row = ctk.CTkFrame(scroll, fg_color="transparent")
                row.pack(fill="x", pady=2, padx=2)
                icon = icon_for(path)
                if icon is not None:
                    ctk.CTkLabel(row, text="", image=icon, width=26).pack(side="left", padx=(4, 6))
                else:
                    ctk.CTkLabel(row, text=(name[:1] or "?").upper(), width=26, height=26, fg_color=PANEL,
                                 corner_radius=4, font=font(11, True), text_color=ACCENT).pack(side="left", padx=(4, 6))
                col = ctk.CTkFrame(row, fg_color="transparent")
                col.pack(side="left", fill="x", expand=True)
                ctk.CTkLabel(col, text=name, anchor="w", font=font(12, True), text_color=TEXT).pack(anchor="w")
                if path:
                    ctk.CTkLabel(col, text=path, anchor="w", font=font(10), text_color=MUTED).pack(anchor="w")
                ctk.CTkButton(row, text="✕", width=28, height=26, fg_color="transparent", hover_color=HOVER,
                              text_color=MUTED, font=font(12), command=lambda i=index: remove(i)).pack(side="right", padx=4)

        def add(value: str, path: str = "") -> None:
            raw = value.strip()
            if not raw:
                return
            if not path and ("\\" in raw or "/" in raw) and Path(raw).is_file():
                path = raw
            try:
                parsed = core.parse_list(key, Path(path).name if path else raw)
            except ValueError as exc:
                error_box(exc)
                return
            for name in parsed:
                existing = next((item for item in state if item[0].lower() == name.lower()), None)
                if existing is not None:
                    if path:
                        existing[1] = path
                    continue
                state.append([name, path])
            redraw()

        def remove(index: int) -> None:
            state.pop(index)
            redraw()

        def choose() -> None:
            types = [("Программы", "*.exe"), ("Все файлы", "*.*")] if sys.platform == "win32" else [("Все файлы", "*.*")]
            path = filedialog.askopenfilename(parent=root, title="Выберите программу", filetypes=types)
            if path:
                add(Path(path).name, path)

        ctk.CTkButton(top, text="Выбрать .exe…", height=30, corner_radius=4, fg_color=ACCENT,
                      hover_color=TEXT, text_color=BG, font=font(12, True), command=choose).pack(side="left")
        entry = ctk.CTkEntry(top, placeholder_text="chrome.exe, discord.exe…",
                             height=30, font=font(12), fg_color=PANEL2, border_color=LINE)
        entry.pack(side="left", fill="x", expand=True, padx=6)
        entry.bind("<Return>", lambda _e: (add(entry.get()), entry.delete(0, "end")))
        small_btn(top, "Добавить", lambda: (add(entry.get()), entry.delete(0, "end")), width=84).pack(side="left")

        def load(names: list[str], paths: dict[str, str]) -> None:
            state[:] = [[n, paths.get(n, "")] for n in names]
            redraw()

        def reset() -> None:
            state.clear()
            redraw()

        return SimpleNamespace(
            load=load,
            names=lambda: [n for n, _p in state],
            paths=lambda: {n: p for n, p in state if p},
            reset=reset,
        )

    # ── Settings Tab 2: VPN+ (приложения и адреса ЧЕРЕЗ VPN) ──
    tab_vpn_plus = settings_tabs.add("VPN+")
    plus_sub = ctk.CTkTabview(tab_vpn_plus, fg_color=PANEL, segmented_button_selected_color=HOVER,
                              segmented_button_selected_hover_color="#555555", text_color=TEXT)
    plus_sub.pack(fill="both", expand=True)
    pickers: dict = {}
    t_plus_apps = plus_sub.add("Приложения")
    ctk.CTkLabel(t_plus_apps, text=core.LIST_HINTS["proxy_apps"], font=font(11), text_color=MUTED,
                 wraplength=440, justify="left").pack(anchor="w", pady=(2, 4))
    pickers["proxy_apps"] = app_picker(t_plus_apps, "proxy_apps")
    t_plus_addrs = plus_sub.add("Адреса")
    ctk.CTkLabel(t_plus_addrs, text=core.LIST_HINTS["proxy_domains"], font=font(11), text_color=MUTED,
                 wraplength=440, justify="left").pack(anchor="w", pady=(2, 4))
    vpn_plus_addr_box = ctk.CTkTextbox(t_plus_addrs, font=font(12, mono=True), fg_color=PANEL2, wrap="none")
    vpn_plus_addr_box.pack(fill="both", expand=True)

    # ── Settings Tab 3: VPN- (приложения и адреса В ОБХОД VPN) ──
    tab_vpn_minus = settings_tabs.add("VPN-")
    minus_sub = ctk.CTkTabview(tab_vpn_minus, fg_color=PANEL, segmented_button_selected_color=HOVER,
                               segmented_button_selected_hover_color="#555555", text_color=TEXT)
    minus_sub.pack(fill="both", expand=True)
    t_minus_apps = minus_sub.add("Приложения")
    ctk.CTkLabel(t_minus_apps, text=core.LIST_HINTS["direct_apps"], font=font(11), text_color=MUTED,
                 wraplength=440, justify="left").pack(anchor="w", pady=(2, 4))
    pickers["direct_apps"] = app_picker(t_minus_apps, "direct_apps")
    t_minus_addrs = minus_sub.add("Адреса")
    ctk.CTkLabel(t_minus_addrs, text=core.LIST_HINTS["always_direct_domains"], font=font(11), text_color=MUTED,
                 wraplength=440, justify="left").pack(anchor="w", pady=(2, 4))
    vpn_minus_addr_box = ctk.CTkTextbox(t_minus_addrs, font=font(12, mono=True), fg_color=PANEL2, wrap="none")
    vpn_minus_addr_box.pack(fill="both", expand=True)

    # ── Settings Tab 4: Логи и диагностика ──
    tab_logs = settings_tabs.add("Логи")
    log_scroll = ctk.CTkScrollableFrame(tab_logs, fg_color="transparent")
    log_scroll.pack(fill="both", expand=True)

    log_enabled_var = ctk.BooleanVar(value=True)
    log_level_labels = {v: k for k, v in core.LOG_LEVELS.items()}

    log_card = ctk.CTkFrame(log_scroll, fg_color=PANEL2, corner_radius=4, border_width=1, border_color=LINE)
    log_card.pack(fill="x", pady=(4, 8), padx=2)
    log_en_row = ctk.CTkFrame(log_card, fg_color="transparent")
    log_en_row.pack(fill="x", padx=12, pady=(10, 6))
    ctk.CTkLabel(log_en_row, text="Записывать логи в файл", font=font(13, True), text_color=TEXT).pack(side="left")
    ctk.CTkSwitch(log_en_row, text="", variable=log_enabled_var, progress_color=ACCENT, fg_color=OFF).pack(side="right")

    log_grid = ctk.CTkFrame(log_card, fg_color="transparent")
    log_grid.pack(fill="x", padx=12, pady=(0, 10))
    log_grid.grid_columnconfigure(1, weight=1)

    ctk.CTkLabel(log_grid, text="Уровень", font=font(12), text_color=MUTED).grid(
        row=0, column=0, sticky="w", pady=5, padx=(0, 10))
    log_level_menu = ctk.CTkOptionMenu(log_grid, values=list(core.LOG_LEVELS.values()), font=font(12),
                                       fg_color=LINE, button_color="#3e3e3e")
    log_level_menu.grid(row=0, column=1, columnspan=2, sticky="ew", pady=5)

    ctk.CTkLabel(log_grid, text="Папка логов", font=font(12), text_color=MUTED).grid(
        row=1, column=0, sticky="w", pady=5, padx=(0, 10))
    log_dir_entry = ctk.CTkEntry(log_grid, font=font(11, mono=True), fg_color=PANEL, border_color=LINE)
    log_dir_entry.grid(row=1, column=1, sticky="ew", pady=5, padx=(0, 6))

    def pick_log_dir() -> None:
        chosen = filedialog.askdirectory(parent=root, title="Папка для файлов логов")
        if chosen:
            log_dir_entry.delete(0, "end")
            log_dir_entry.insert(0, chosen)

    def open_log_dir() -> None:
        target = obhod_log.resolve_log_dir(log_dir_entry.get(), P.app_dir())
        if hasattr(P, "open_folder"):
            P.open_folder(target)

    log_dir_btns = ctk.CTkFrame(log_grid, fg_color="transparent")
    log_dir_btns.grid(row=1, column=2, sticky="e", pady=5)
    small_btn(log_dir_btns, "Выбрать…", pick_log_dir, width=78, height=28).pack(side="left", padx=(0, 4))
    small_btn(log_dir_btns, "Открыть", open_log_dir, width=70, height=28).pack(side="left")

    ctk.CTkLabel(
        log_card,
        text="• Базовый — ошибки, подключения и вердикты диагностики.\n"
             "• Стандартный — события туннеля + автодиагностика при сбоях и потерях >25%.\n"
             "• Диагностика — всё + debug ядра и каждый замер пинга/джиттера.",
        font=font(11), text_color=MUTED, justify="left", wraplength=440,
    ).pack(anchor="w", padx=12, pady=(0, 10))

    # Diagnostics runner card
    diag_card = ctk.CTkFrame(log_scroll, fg_color=PANEL2, corner_radius=4, border_width=1, border_color=LINE)
    diag_card.pack(fill="both", expand=True, pady=(0, 4), padx=2)
    diag_head = ctk.CTkFrame(diag_card, fg_color="transparent")
    diag_head.pack(fill="x", padx=12, pady=(10, 6))
    ctk.CTkLabel(diag_head, text="Диагностика: VPN или провайдер?", font=font(13, True), text_color=TEXT).pack(side="left")
    diag_box = ctk.CTkTextbox(diag_card, height=130, font=font(11, mono=True), fg_color=PANEL, wrap="word")
    diag_box.pack(fill="both", expand=True, padx=12, pady=(0, 10))
    diag_box.insert("1.0", "Нажми «Запустить диагностику», чтобы проверить шлюз, DNS, сервер VPN и внешнюю сеть.")
    diag_box.configure(state="disabled")

    def run_diag_now() -> None:
        diag_btn.configure(state="disabled", text="Проверка…")
        diag_box.configure(state="normal")
        diag_box.delete("1.0", "end")
        diag_box.insert("1.0", "Выполняется 4-этапная диагностика сети…\n")
        diag_box.configure(state="disabled")

        def work() -> None:
            res = _run_and_log_diagnostics("Ручной запуск")

            def show_res() -> None:
                diag_btn.configure(state="normal", text="Запустить диагностику")
                diag_box.configure(state="normal")
                diag_box.delete("1.0", "end")
                diag_box.insert("1.0", "\n".join(res["summary_lines"]))
                diag_box.configure(state="disabled")

            ui(show_res)

        threading.Thread(target=work, daemon=True).start()

    diag_btn = small_btn(diag_head, "Запустить диагностику", run_diag_now,
                         color=ACCENT, hover=TEXT, text_color=BG, width=164, height=30)
    diag_btn.pack(side="right")

    # ── Settings bottom bar ──
    set_footer = ctk.CTkFrame(settings_view, fg_color="transparent")
    set_footer.pack(fill="x", padx=24, pady=(0, 14))

    def load_settings_into_ui(*, force: bool = True) -> None:
        if not force and settings_cache["loaded"]:
            return
        settings_cache["loaded"] = True
        lists = core.get_lists()
        opts = core.get_options()
        stored_paths = core.get_app_paths()
        ks_var.set(bool(opts.get("kill_switch")))
        if settings_cache["autostart"] is not None:
            autostart_var.set(bool(settings_cache["autostart"]))
        else:
            autostart_var.set(bool(opts.get("autostart")))
            if hasattr(P, "get_autostart"):
                def _bg_autostart() -> None:
                    try:
                        val = bool(P.get_autostart())
                        settings_cache["autostart"] = val
                        ui(lambda: autostart_var.set(val))
                    except Exception:
                        pass
                threading.Thread(target=_bg_autostart, daemon=True).start()
        server_sel_menu.set(core.SERVER_SELECTION_MODES[opts.get("server_selection", "manual")])
        transport_menu.set(core.TRANSPORTS[opts["transport"]])
        doh_entry.delete(0, "end")
        doh_entry.insert(0, str(opts["doh_server"]))
        mtu_entry.delete(0, "end")
        mtu_entry.insert(0, str(opts["mtu"]))
        log_enabled_var.set(bool(opts.get("log_enabled", True)))
        log_level_menu.set(core.LOG_LEVELS[opts.get("log_level", "standard")])
        log_dir_entry.delete(0, "end")
        log_dir_entry.insert(0, str(obhod_log.resolve_log_dir(opts.get("log_dir", ""), P.app_dir())))
        vpn_plus_addr_box.delete("1.0", "end")
        vpn_plus_addr_box.insert("1.0", "\n".join(lists.get("proxy_domains", []) + lists.get("proxy_cidr", [])))
        vpn_minus_addr_box.delete("1.0", "end")
        vpn_minus_addr_box.insert("1.0", "\n".join(lists.get("always_direct_domains", []) + lists.get("always_direct_cidr", [])))
        for key, picker in pickers.items():
            picker.load(lists[key], stored_paths)

    def save_settings_ui() -> None:
        try:
            existing_lists = core.get_lists()
            plus_domains, plus_cidr = core.parse_mixed_addresses(vpn_plus_addr_box.get("1.0", "end"), "Адреса VPN+")
            minus_domains, minus_cidr = core.parse_mixed_addresses(vpn_minus_addr_box.get("1.0", "end"), "Адреса VPN-")
            new_lists = dict(existing_lists)
            new_lists["proxy_domains"] = plus_domains
            new_lists["proxy_cidr"] = plus_cidr
            new_lists["always_direct_domains"] = minus_domains
            new_lists["always_direct_cidr"] = minus_cidr
            new_lists.update({key: picker.names() for key, picker in pickers.items()})
            default_dir = str(obhod_log.default_log_dir(P.app_dir()))
            raw_dir = log_dir_entry.get().strip()
            stored_dir = "" if raw_dir == default_dir else raw_dir
            new_options = core.validate_options(
                transport_labels[transport_menu.get()],
                doh_entry.get(),
                mtu_entry.get(),
                kill_switch=ks_var.get(),
                autostart=autostart_var.get(),
                log_enabled=log_enabled_var.get(),
                log_level=log_level_labels[log_level_menu.get()],
                log_dir=stored_dir,
                server_selection=server_sel_labels[server_sel_menu.get()],
            )
        except ValueError as exc:
            error_box(exc)
            return

        app_paths: dict[str, str] = {}
        for picker in pickers.values():
            app_paths.update(picker.paths())
        old_lists, old_options = core.get_lists(), core.get_options()
        old_paths = core.get_app_paths()
        core.save_lists_and_options(new_lists, new_options, app_paths)

        # Validate sing-box config if an active sing-box profile exists
        srv = core.active_server_or_none()
        if srv and not core.native_protocol(srv):
            try:
                path = core.write_config()
                ok, detail = core.check_config(path)
            except Exception as exc:
                ok, detail = False, str(exc)
            if not ok:
                core.save_lists_and_options(old_lists, old_options, old_paths)
                core.write_config()
                error_box(f"sing-box отклонил конфигурацию, изменения отменены:\n{detail}")
                return

        # Apply Windows autostart
        settings_cache["autostart"] = new_options["autostart"]
        settings_cache["loaded"] = False
        if hasattr(P, "set_autostart"):
            try:
                P.set_autostart(new_options["autostart"])
            except Exception as exc:
                core.emit_log(f"Ошибка настройки автозапуска: {exc}", "WARN")

        # Apply or remove Kill Switch immediately if VPN is currently running
        if hasattr(P, "disable_kill_switch") and not new_options["kill_switch"]:
            P.disable_kill_switch()

        core.emit_log("Настройки сохранены", "OK")
        show_view("home")
        if core.is_obhod_on() and not busy["v"] and srv:
            def work() -> None:
                ui(set_busy, True)
                ui(set_connecting_ui, "Применение новых настроек…")
                try:
                    ok2, msg = core.restart_if_running() or (True, "")
                    ui(reset_monitor)
                    ui(set_ui, ok2, msg if ok2 else "Ошибка применения")
                    if not ok2:
                        wanted_on["v"] = False
                        ui(error_box, msg)
                finally:
                    ui(set_busy, False)

            threading.Thread(target=work, daemon=True).start()

    def reset_settings_ui() -> None:
        if not messagebox.askyesno(core.APP_NAME, "Вернуть все настройки и списки к значениям по умолчанию?", parent=root):
            return
        ks_var.set(False)
        autostart_var.set(False)
        transport_menu.set(core.TRANSPORTS[core.DEFAULT_OPTIONS["transport"]])
        doh_entry.delete(0, "end")
        doh_entry.insert(0, core.DEFAULT_OPTIONS["doh_server"])
        mtu_entry.delete(0, "end")
        mtu_entry.insert(0, str(core.DEFAULT_OPTIONS["mtu"]))
        log_enabled_var.set(True)
        log_level_menu.set(core.LOG_LEVELS[core.DEFAULT_OPTIONS["log_level"]])
        log_dir_entry.delete(0, "end")
        log_dir_entry.insert(0, str(obhod_log.default_log_dir(P.app_dir())))
        vpn_plus_addr_box.delete("1.0", "end")
        vpn_plus_addr_box.insert("1.0", "\n".join(core.DEFAULT_LISTS["proxy_domains"] + core.DEFAULT_LISTS["proxy_cidr"]))
        vpn_minus_addr_box.delete("1.0", "end")
        vpn_minus_addr_box.insert("1.0", "\n".join(core.DEFAULT_LISTS["always_direct_domains"] + core.DEFAULT_LISTS["always_direct_cidr"]))
        for picker in pickers.values():
            picker.reset()

    ctk.CTkButton(set_footer, text="Сохранить и применить", height=38, corner_radius=4, fg_color=ACCENT,
                  hover_color=TEXT, text_color=BG, font=font(13, True), command=save_settings_ui).pack(
        side="left", expand=True, fill="x", padx=(0, 6))
    small_btn(set_footer, "По умолчанию", reset_settings_ui, width=124, height=38).pack(side="left")

    # ════════════════════ startup ════════════════════

    show_view("home", animate=False)
    refresh_server_menu()
    apply_mode_ui()
    if writable_runtime:
        root.after(400, lambda: load_settings_into_ui(force=False))
        root.after(450, lambda: render_profiles_list(force=False))
    wanted_on["v"] = writable_runtime and core.is_obhod_on()
    if not wanted_on["v"] and hasattr(P, "disable_kill_switch"):
        P.disable_kill_switch()
    set_ui(wanted_on["v"])
    srv = core.active_server_or_none()
    core.emit_log(f"Состояние · {'туннель включён' if wanted_on['v'] else 'туннель выключен'} · "
                  f"{srv['name'] if srv else 'нет сервера'} · режим {current_mode['v']}", "INFO")

    def poll() -> None:
        if busy["v"]:
            root.after(5000, poll)
            return
        from obhod_openvpn import is_ready as openvpn_ready, is_running as openvpn_running
        if openvpn_running():
            if not openvpn_ready():
                set_connecting_ui("OpenVPN восстанавливает соединение…")
                connect_btn.configure(text="Отключить")
            elif status_lbl.cget("text") != "Подключено":
                set_ui(True, "OpenVPN подключён")
            root.after(5000, poll)
            return
        on = core.is_obhod_on()
        if wanted_on["v"] and not on:
            now = time.monotonic()
            if now - reconnect["last"] >= 8:
                reconnect["last"] = now
                reconnect["n"] += 1
                if reconnect["n"] <= 5:
                    busy["v"] = True
                    core.emit_log(f"Автопереподключение · попытка {reconnect['n']}/5", "WARN")

                    def work() -> None:
                        ui(set_busy, True)
                        ui(set_connecting_ui, f"Переподключение · попытка {reconnect['n']}/5…")
                        try:
                            ok, msg = core.start_obhod()
                            if ok:
                                reconnect["n"] = 0
                                ui(reset_monitor)
                                ui(set_ui, True, msg)
                            elif reconnect["n"] >= 5:
                                wanted_on["v"] = False
                                if core.get_options().get("log_level") in ("standard", "diagnostic"):
                                    _run_and_log_diagnostics("Туннель упал")
                                ui(set_ui, False, "Туннель упал")
                        except Exception:
                            core.emit_log("Ошибка автопереподключения", "ERROR")
                            if reconnect["n"] >= 5:
                                wanted_on["v"] = False
                                ui(set_ui, False, "Туннель упал")
                        finally:
                            ui(set_busy, False)

                    threading.Thread(target=work, daemon=True).start()
                else:
                    wanted_on["v"] = False
                    set_ui(False, "Туннель упал")
        elif on != bool(switch.get()):
            set_ui(on)
            if on:
                reconnect["n"] = 0
        elif on:
            reconnect["n"] = 0
        root.after(5000, poll)

    if writable_runtime:
        root.after(5000, poll)

    def finish_exit() -> None:
        if tray:
            tray.stop()
        core.set_log_sink(None)
        root.destroy()

    def on_exit() -> None:
        if root.state() != "normal" and root.state() != "zoomed":
            root.deiconify()
        if busy["v"]:
            messagebox.showwarning(core.APP_NAME, "Дождитесь завершения текущей операции.", parent=root)
            return
        if not writable_runtime or not core.is_obhod_on():
            if hasattr(P, "disable_kill_switch"):
                P.disable_kill_switch()
            finish_exit()
            return
        from obhod_openvpn import is_running as openvpn_running
        managed_openvpn = openvpn_running()
        if managed_openvpn:
            answer = messagebox.askyesno(
                core.APP_NAME,
                "Отключить OpenVPN и выйти? Чтобы оставить туннель, сверни OBHOD в трей.",
                parent=root,
            )
        else:
            answer = messagebox.askyesnocancel(
                core.APP_NAME,
                "Обход сейчас включён.\n\nДа — выключить VPN и закрыть.\n"
                "Нет — оставить VPN включённым и закрыть окно.\nОтмена — вернуться в приложение.",
                parent=root,
            )
        if answer is True:
            wanted_on["v"] = False
            set_busy(True)
            set_disconnecting_ui("Отключение перед закрытием…")

            def stop_then_close() -> None:
                try:
                    core.stop_obhod()
                except Exception as exc:
                    ui(set_busy, False)
                    ui(set_ui, core.is_obhod_on())
                    ui(error_box, exc)
                    return
                ui(finish_exit)

            threading.Thread(target=stop_then_close, daemon=True).start()
        elif answer is False and not managed_openvpn:
            finish_exit()

    tray = Tray(root, on_exit) if sys.platform == "win32" else None

    def on_close() -> None:
        if tray and tray.hide():
            return
        on_exit()

    def on_minimize(event) -> None:
        if event.widget is root and root.state() == "iconic" and tray:
            tray.hide()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.bind("<Unmap>", on_minimize, add="+")

    if smoke:
        def verify_window():
            try:
                assert root.winfo_viewable() and connect_btn.winfo_viewable() and graph.winfo_viewable()
                history.extend([17, 26, None, 18])
                paint_monitor()
                assert len(graph.find_all()) > 4
                assert terminal_box.winfo_viewable()
                toggle_log()
                root.update_idletasks()
                assert not terminal_frame.winfo_viewable()
                toggle_log()
                root.update_idletasks()
                assert terminal_box.winfo_viewable()
                show_view("profiles", animate=False)
                root.update_idletasks()
                assert views["profiles"].winfo_viewable()
                show_view("add_profile", animate=False)
                root.update_idletasks()
                assert views["add_profile"].winfo_viewable()
                show_view("settings", animate=False)
                root.update_idletasks()
                assert views["settings"].winfo_viewable()
                show_view("home", animate=False)
                root.update_idletasks()
                assert views["home"].winfo_viewable()
                print("GUI smoke OK: compact home with open journal, instant tabs")
            finally:
                finish_exit()

        root.after(1100, verify_window)
    root.mainloop()
