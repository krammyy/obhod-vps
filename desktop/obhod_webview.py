# -*- coding: utf-8 -*-
"""OBHOD v3.0 Desktop UI powered by pywebview."""
from __future__ import annotations

from collections import deque
import inspect
import json
import os
from pathlib import Path
import shutil
import sys
import threading
import time
import webbrowser

import obhod_core as core
import obhod_failover as failover
import obhod_log
import obhod_net as net
import obhod_profiles as profiles
import obhod_updater as updater


def _ui_dir() -> Path:
    base = core.resource_dir() / "ui"
    if (base / "index.html").is_file():
        return base
    return Path(__file__).resolve().parent / "ui"


class ObhodBridge:
    """JS <-> Python API exposed via window.pywebview.api."""

    def __init__(self) -> None:
        self._window = None
        self._logs: deque[dict] = deque(maxlen=400)
        self._history: deque[int | None] = deque(maxlen=28)
        self._latencies: dict[str, int | None] = {}
        self._failover = failover.PerVpnFailoverManager()
        self._stop_evt = threading.Event()
        self._lock = threading.Lock()
        self._tunnel_lock = threading.Lock()
        self._log_seq = 0
        self._fullscreen = False
        self._exit_ip: str | None = None
        self._exit_loc: str | None = None
        self._exit_dirty = True
        self._exit_probing = False
        self._session_started_at: float | None = None
        self._session_rx = 0
        self._session_tx = 0
        self._last_net_raw: tuple[int, int] | None = None
        self._pending_deeplinks: list[dict] = []
        self._host_fail_counts: dict[str, int] = {}
        self._last_host_switch: dict[str, float] = {}
        self._last_ip_sync: dict[str, float] = {}
        self._last_all_ping: float = -1e9
        self._last_active_ping: float = -1e9
        self._ping_refresh_busy = False
        self._update_lock = threading.Lock()
        self._update_state: dict = {
            "phase": "idle",
            "progress": 0,
            "downloaded": 0,
            "total": 0,
            "version": "",
            "message": "",
            "error": "",
            "url": "",
            "done": False,
        }
        self._last_update_info: dict | None = None
        self._quit_for_update = None
        core.set_log_sink(self._on_log)
        core.emit_log(f"OBHOD v{core.APP_VERSION} запущен", "INFO")

    def _trigger_exit_ip_refresh(self, delay: float = 0.0) -> None:
        with self._lock:
            self._exit_dirty = True
            if self._exit_probing:
                return
            self._exit_probing = True

        def _worker() -> None:
            try:
                if delay > 0:
                    time.sleep(delay)
                ip_val, loc_val = net.probe_exit_ip(timeout_s=2.5)
                with self._lock:
                    if ip_val:
                        self._exit_ip = ip_val
                        self._exit_loc = loc_val
                    self._exit_dirty = False
            finally:
                with self._lock:
                    self._exit_probing = False

        threading.Thread(target=_worker, daemon=True).start()

    def _sync_session_state(self, any_enabled: bool) -> None:
        now = time.time()
        rx_now, tx_now = net.get_net_bytes()
        with self._lock:
            if any_enabled:
                if self._session_started_at is None:
                    self._session_started_at = now
                    self._session_rx = 0
                    self._session_tx = 0
                    self._last_net_raw = (rx_now, tx_now)
            else:
                self._session_started_at = None
                self._session_rx = 0
                self._session_tx = 0
                self._last_net_raw = None

    def _update_session_traffic(self) -> None:
        with self._lock:
            active = self._session_started_at is not None
        if not active:
            return
        rx_now, tx_now = net.get_net_bytes()
        with self._lock:
            if self._session_started_at is None:
                return
            if self._last_net_raw is not None:
                prev_rx, prev_tx = self._last_net_raw
                drx = rx_now - prev_rx if rx_now >= prev_rx else 0
                dtx = tx_now - prev_tx if tx_now >= prev_tx else 0
                # Guard against interface switch jumps (>500 MB in 2.5s)
                if drx < 500 * 1024 * 1024:
                    self._session_rx += drx
                if dtx < 500 * 1024 * 1024:
                    self._session_tx += dtx
            self._last_net_raw = (rx_now, tx_now)

    def attach(self, window) -> None:
        self._window = window
        self._sync_session_state(any(s.get("enabled") for s in core.list_servers()))
        self._trigger_exit_ip_refresh(delay=0.2)
        threading.Thread(target=self._telemetry_loop, daemon=True).start()
        threading.Thread(target=self._auto_refresh_subscriptions, daemon=True).start()
        if sys.platform != "win32":
            threading.Thread(target=self._dom_sync_loop, daemon=True).start()

    def _process_pending_deeplinks(self) -> None:
        """Move queued obhod:// links into pending confirmation list (never auto-execute without user consent)."""
        items = core.consume_pending_deep_links()
        if not items:
            return
        added = 0
        with self._lock:
            existing_urls = {str(x.get("url") or "") for x in self._pending_deeplinks}
            for item in items:
                u = str(item.get("url") or "").strip()
                if u.startswith("https://") and u not in existing_urls:
                    self._pending_deeplinks.append(item)
                    existing_urls.add(u)
                    added += 1
        if added:
            core.emit_log("Получена ссылка obhod:// — требуется подтверждение пользователя", "INFO")

    def confirm_deeplink(self, url: str) -> dict:
        target = None
        with self._lock:
            for idx, item in enumerate(self._pending_deeplinks):
                if str(item.get("url") or "") == url:
                    target = self._pending_deeplinks.pop(idx)
                    break
        if target is None:
            return {"ok": False, "error": "Ссылка уже обработана или отменена"}
        try:
            if target.get("theme"):
                self.set_theme(target["theme"])
            sub_url = str(target.get("url") or "").strip()
            count, entry = core.refresh_subscription(sub_url, enable_auto_if_none=True)
            core.emit_log(f"Подписка «{entry.get('name', sub_url)}» добавлена по ссылке obhod:// ({count} серверов)", "OK")
            if target.get("connect") or any(s.get("enabled") for s in core.list_servers()):
                with self._tunnel_lock:
                    core.start_multi_obhod(active_overrides=self._failover.overrides())
                    net.reset_tunnel_probe()
                    self._sync_session_state(any(s.get("enabled") for s in core.list_servers()))
            return {"ok": True, "count": count, "subscription": entry}
        except Exception as exc:
            core.emit_log(f"Ошибка добавления подписки по obhod://: {exc}", "ERR")
            return {"ok": False, "error": str(exc)}

    def dismiss_deeplink(self, url: str) -> dict:
        with self._lock:
            self._pending_deeplinks = [x for x in self._pending_deeplinks if str(x.get("url") or "") != url]
        core.emit_log("Импорт по ссылке obhod:// отменён пользователем", "INFO")
        return {"ok": True}

    def _auto_refresh_subscriptions(self) -> None:
        if self._stop_evt.wait(1.5):
            return
        try:
            core.apply_bootstrap_if_present()
        except Exception:
            pass
        try:
            self._process_pending_deeplinks()
        except Exception:
            pass
        while not self._stop_evt.is_set():
            now = int(time.time())
            for sub in core.get_subscriptions():
                if self._stop_evt.is_set():
                    return
                url = str(sub.get("url") or "")
                if not url.startswith("https://"):
                    continue
                iv_min = sub.get("update_interval_minutes")
                if iv_min is not None:
                    interval_sec = max(300, int(iv_min) * 60)
                else:
                    hours = max(1, int(sub.get("auto_update_hours") or 24))
                    interval_sec = hours * 3600
                updated = int(sub.get("updated_at") or 0)
                if now - updated >= interval_sec:
                    try:
                        self.refresh_subscription(url)
                    except Exception:
                        pass
            if self._stop_evt.wait(300.0):
                return

    def shutdown(self) -> None:
        self._stop_evt.set()

    def _on_log(self, level: str, message: str) -> None:
        with self._lock:
            self._log_seq += 1
            self._logs.append({
                "time": time.strftime("%H:%M:%S"),
                "level": level,
                "msg": message,
            })

    def _telemetry_loop(self) -> None:
        while not self._stop_evt.is_set():
            try:
                self._process_pending_deeplinks()
            except Exception:
                pass
            try:
                try:
                    tunnel_on = bool(core.is_obhod_on())
                except Exception:
                    tunnel_on = False
                if not tunnel_on:
                    self._stop_evt.wait(2.5)
                    continue

                try:
                    rtt, host = net.probe_tunnel_http(timeout_ms=2200)
                except Exception:
                    rtt, host = None, "1.1.1.1"
                with self._lock:
                    self._history.append(rtt)
                    need_exit = self._exit_dirty or self._exit_ip is None
                self._update_session_traffic()
                if need_exit:
                    self._trigger_exit_ip_refresh()
                opts = core.get_options()
                if opts.get("log_level") == "diagnostic":
                    core.emit_log(f"HTTPS {host}:443 RTT={'—' if rtt is None else str(rtt) + ' мс'}", "NET")

                # Multi-IP failover & automatic IP discovery for enabled OBHOD VPS servers
                now_mono = time.monotonic()
                all_servers_now = core.list_servers()
                enabled_obhod = [s for s in all_servers_now if s.get("enabled") and core.is_obhod_vps(s)]
                changed_any = False
                for srv in enabled_obhod:
                    sid = str(srv.get("id") or "")
                    hosts = core.server_hosts(srv)
                    if len(hosts) > 1:
                        if rtt is None:
                            try:
                                hrtt = failover.measure_server_latency(srv, timeout=1.5)
                            except Exception:
                                hrtt = None
                            with self._lock:
                                self._latencies[sid] = hrtt
                            if hrtt is None:
                                self._host_fail_counts[sid] = self._host_fail_counts.get(sid, 0) + 1
                                if (
                                    self._host_fail_counts[sid] >= 2
                                    and now_mono - self._last_host_switch.get(sid, -1e9) >= 15.0
                                ):
                                    old_host = str(srv.get("host") or "")
                                    new_host, new_rtt = core.switch_server_host(sid, exclude_host=old_host, timeout=1.8)
                                    if new_host and new_host != old_host:
                                        self._host_fail_counts[sid] = 0
                                        self._last_host_switch[sid] = now_mono
                                        changed_any = True
                                        with self._lock:
                                            self._latencies[sid] = new_rtt
                                            self._exit_dirty = True
                                        core.emit_log(
                                            f"Отвал IP {old_host} · переключение «{srv['name']}» → {new_host} ({new_rtt} мс)",
                                            "WARN",
                                        )
                            else:
                                self._host_fail_counts[sid] = 0
                        else:
                            self._host_fail_counts[sid] = 0
                    sync_interval = 30.0 if self._last_ip_sync.get(sid, 0.0) > 0 else 5.0
                    if now_mono - abs(self._last_ip_sync.get(sid, -1e9)) >= sync_interval:
                        ok_sync, synced_hosts, added_ips, removed_ips = core.sync_server_ips(srv, timeout=3.0)
                        # Positive timestamp = last success (wait 30s); negative = last failure (retry in 5s)
                        self._last_ip_sync[sid] = now_mono if ok_sync else -now_mono
                        if ok_sync and (added_ips or removed_ips):
                            parts = []
                            if added_ips:
                                parts.append(f"+{', '.join(added_ips)}")
                            if removed_ips:
                                parts.append(f"-{', '.join(removed_ips)}")
                            core.emit_log(
                                f"Автообнаружение IP «{srv['name']}»: {'; '.join(parts)} (всего {len(synced_hosts)})",
                                "OK",
                            )
                            changed_any = True

                # Per-VPN failover checks: probe backups only when the active tunnel actually fails
                self._failover.threshold = int(opts.get("failover_threshold", 3))
                self._failover.auto_return = bool(opts.get("auto_return", True))
                if rtt is None:
                    enabled_with_bak = [
                        s for s in all_servers_now
                        if s.get("enabled") and s.get("backup_id") and not core.native_protocol(s)
                    ]
                    for srv in enabled_with_bak:
                        try:
                            srtt = failover.measure_server_latency(srv, timeout=1.5)
                        except Exception:
                            srtt = None
                        with self._lock:
                            self._latencies[srv["id"]] = srtt
                        changed, active_bak = self._failover.record(
                            srv["id"], srtt, backup_id=str(srv.get("backup_id") or "")
                        )
                        if changed:
                            changed_any = True
                            if active_bak:
                                core.emit_log(f"Failover «{srv['name']}»: переключение на резерв", "WARN")
                            else:
                                core.emit_log(f"Failover «{srv['name']}»: основной VPN восстановлен", "OK")
                if changed_any:
                    with self._tunnel_lock:
                        try:
                            core.start_multi_obhod(active_overrides=self._failover.overrides())
                        except Exception as exc:
                            core.emit_log(f"Ошибка переключения маршрута: {exc}", "ERROR")
            except Exception as exc:
                core.emit_log(f"Ошибка телеметрии: {exc}", "WARN")

            self._stop_evt.wait(2.5)

    def _telemetry_snapshot(self) -> dict:
        with self._lock:
            hist = list(self._history)
            exit_ip = self._exit_ip
            exit_loc = self._exit_loc
            started = self._session_started_at
            rx = self._session_rx
            tx = self._session_tx
        st = net.analyze(hist)
        return {
            "history": hist,
            "current": st.current,
            "avg": st.avg,
            "jitter": st.jitter,
            "loss": st.loss,
            "status": st.status,
            "exit_ip": exit_ip or "",
            "exit_loc": exit_loc or "",
            "session_started_at": started,
            "rx_bytes": rx,
            "tx_bytes": tx,
        }

    def get_live_tick(self, last_log_seq: int = -1) -> dict:
        with self._lock:
            seq = self._log_seq
            logs = list(self._logs) if seq != last_log_seq else None
            latencies = dict(self._latencies)
            pending_dl = list(self._pending_deeplinks)
        enabled_map = {}
        if sys.platform != "win32":
            try:
                import obhod_ipc as ipc
                legacy_map = ipc.legacy_state_map()
                for s in core.list_servers():
                    sid = str(s.get("id") or "")
                    if not sid:
                        continue
                    live = ipc.live_enabled_for_server(s, legacy_map)
                    enabled_map[sid] = live if live is not None else bool(s.get("enabled", False))
            except Exception:
                enabled_map = {}
        res = {
            "telemetry": self._telemetry_snapshot(),
            "overrides": self._failover.overrides(),
            "latencies": latencies,
            "enabled_map": enabled_map,
            "log_seq": seq,
            "pending_deeplinks": pending_dl,
        }
        prev_em = getattr(self, "_last_enabled_map", None)
        if enabled_map != prev_em:
            self._last_enabled_map = dict(enabled_map)
        if logs is not None:
            res["logs"] = logs
        return res

    def _live_enabled_map(self) -> dict[str, bool]:
        out: dict[str, bool] = {}
        if sys.platform == "win32":
            return out
        try:
            import obhod_ipc as ipc
            legacy_map = ipc.legacy_state_map()
            for s in core.list_servers():
                sid = str(s.get("id") or "")
                if not sid:
                    continue
                live = ipc.live_enabled_for_server(s, legacy_map)
                out[sid] = live if live is not None else bool(s.get("enabled", False))
        except Exception:
            pass
        return out

    def _dom_sync_loop(self) -> None:
        """Push live systemd VPN states directly to the UI whenever they change."""
        last_pushed: dict[str, bool] | None = None
        while self._window is not None:
            time.sleep(1.0)
            try:
                cur = self._live_enabled_map()
                if not cur:
                    continue
                if cur != last_pushed:
                    import json as _json
                    payload = _json.dumps(cur)
                    dom = self._window.evaluate_js(
                        "(function(m){"
                        "const ok = typeof window.applyLiveEnabledMap === 'function';"
                        "if (ok) window.applyLiveEnabledMap(m);"
                        "const off = document.querySelector('[data-vpn-id=\"s6e516874\"] [data-role=\"status\"]');"
                        "const sw = document.querySelector('[data-toggle=\"s6e516874\"]');"
                        "const hdr = document.getElementById('headerSummary');"
                        "return {ok: ok, href: String(location.href), "
                        "office_badge: off ? off.textContent.trim() : null, "
                        "office_on: sw ? sw.dataset.on : null, "
                        "header: hdr ? hdr.textContent.trim() : null};"
                        "})(" + payload + ")"
                    )
                    if isinstance(dom, dict) and dom.get("ok"):
                        last_pushed = dict(cur)
                        print(f"OBHOD DOM synced: {dom}", flush=True)
            except Exception as exc:
                print(f"OBHOD _dom_sync_loop err: {exc}", flush=True)

    def get_state(self) -> dict:
        opts = core.get_options()
        P = core.plat
        log_dir = str(obhod_log.resolve_log_dir(opts.get("log_dir", ""), P.app_dir())) if P else ""
        with self._lock:
            latencies_snap = dict(self._latencies)
        legacy_map = None
        if sys.platform != "win32":
            try:
                import obhod_ipc as ipc
                legacy_map = ipc.legacy_state_map()
            except Exception:
                legacy_map = None
        vpns = []
        for s in core.list_servers():
            enabled = bool(s.get("enabled", False))
            if legacy_map is not None:
                try:
                    live = ipc.live_enabled_for_server(s, legacy_map)
                    if live is not None:
                        enabled = live
                except Exception:
                    pass
            raw_cfg = s.get("raw_config") or ""
            if not raw_cfg and core.native_protocol(s):
                try:
                    raw_cfg = core.native_path(s).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    raw_cfg = ""
            is_native = bool(core.native_protocol(s))
            is_split_tunnel = False
            if is_native and raw_cfg and "awg_id" in s:
                try:
                    import obhod_awg
                    is_split_tunnel = not obhod_awg._is_full_tunnel_allowed_ips(raw_cfg)
                except Exception:
                    pass
            vpns.append({
                "id": s.get("id", ""),
                "name": s.get("name", ""),
                "proto": core.vpn_protocol_label(s),
                "host": s.get("host", ""),
                "hosts": core.server_hosts(s),
                "enabled": enabled,
                "backup_id": str(s.get("backup_id") or ""),
                "mode": s.get("vpn_mode") or "all",
                "rules": list(s.get("vpn_rules") or []),
                "raw_config": raw_cfg,
                "rtt": latencies_snap.get(s.get("id", "")),
                "kill_switch": bool(s.get("kill_switch", False)),
                "kill_switch_scope": core._normalize_ks_scope(s.get("kill_switch_scope")),
                "kill_switch_rules": list(s.get("kill_switch_rules") or []),
                "kill_switch_strict_when_off": bool(s.get("kill_switch_strict_when_off", False)),
                "sub_url": str((s.get("profile_options") or {}).get("subscription_url") or s.get("auto_select_group") or ""),
                "group": str((s.get("profile_options") or {}).get("group") or ""),
                "is_auto": bool(core.is_auto_select(s)),
                "is_native": is_native,
                "is_split_tunnel": is_split_tunnel,
            })
        with self._lock:
            logs = list(self._logs)
            seq = self._log_seq
            pending_dl = list(self._pending_deeplinks)
        return {
            "version": core.APP_VERSION,
            "frameless": False,
            "vpns": vpns,
            "subscriptions": core.get_subscriptions(),
            "custom_groups": core.get_custom_groups(),
            "options": opts,
            "log_dir": log_dir,
            "telemetry": self._telemetry_snapshot(),
            "logs": logs,
            "log_seq": seq,
            "overrides": self._failover.overrides(),
            "pending_deeplinks": pending_dl,
        }

    def set_theme(self, theme: str) -> dict:
        opts = core.get_options()
        raw = "classic" if theme == "graphite" else theme
        chosen = raw if raw in ("dark", "light", "classic") else "dark"
        opts["theme"] = chosen
        core.save_lists_and_options(core.get_lists(), opts)
        _apply_win_caption_theme(self._window, chosen)
        return {"ok": True}

    def toggle_fullscreen(self) -> dict:
        if self._window is not None:
            self._window.toggle_fullscreen()
            self._fullscreen = not self._fullscreen
        return {"fullscreen": self._fullscreen}

    def window_minimize(self) -> dict:
        if self._window is not None:
            self._window.minimize()
        return {"ok": True}

    def window_maximize(self) -> dict:
        if self._window is not None:
            if self._fullscreen:
                self._window.restore()
                self._fullscreen = False
            else:
                self._window.maximize()
                self._fullscreen = True
        return {"ok": True}

    def window_close(self) -> dict:
        if self._window is not None:
            if getattr(self, "_on_close_btn", None):
                self._on_close_btn()
            else:
                self._window.destroy()
        return {"ok": True}

    def toggle_vpn(self, vpn_id: str, enabled: bool) -> dict:
        with self._tunnel_lock:
            try:
                # If headless obhod-daemon is active on Linux, route toggles through it
                # so GUI, widget, and systemd units stay perfectly synchronized.
                if sys.platform != "win32":
                    try:
                        import obhod_ipc as ipc
                        if ipc.socket_path().exists():
                            resp = ipc.send_request("profile.toggle", {"id": vpn_id, "enabled": bool(enabled)}, timeout=25.0)
                            if not resp.get("ok"):
                                return {"ok": False, "error": resp.get("error") or "Ошибка IPC", "enabled": not bool(enabled)}
                            any_on = any(s.get("enabled") for s in core.list_servers())
                            self._sync_session_state(any_on)
                            self._trigger_exit_ip_refresh(delay=0.4)
                            return {"ok": True, "message": "OK", "enabled": bool(enabled), "overrides": self._failover.overrides()}
                    except Exception:
                        pass
                core.update_vpn(vpn_id, enabled=bool(enabled))
                ok, msg = core.start_multi_obhod(active_overrides=self._failover.overrides())
                net.reset_tunnel_probe()
                if not ok:
                    core.update_vpn(vpn_id, enabled=not bool(enabled))
                    return {"ok": False, "error": msg, "enabled": not bool(enabled)}
                any_on = any(s.get("enabled") for s in core.list_servers())
                self._sync_session_state(any_on)
                self._trigger_exit_ip_refresh(delay=0.4)
                return {
                    "ok": True,
                    "message": msg,
                    "enabled": bool(enabled),
                    "overrides": self._failover.overrides(),
                }
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

    def set_backup(self, vpn_id: str, backup_id: str) -> dict:
        try:
            core.update_vpn(vpn_id, backup_id=backup_id or "")
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def toggle_failover_test(self, vpn_id: str) -> dict:
        with self._tunnel_lock:
            srv = next((s for s in core.list_servers() if s.get("id") == vpn_id), None)
            if not srv or not srv.get("backup_id"):
                return {"ok": False, "message": "Сначала выбери резервный VPN"}
            now_bak = self._failover.force_toggle(vpn_id, str(srv["backup_id"]))
            if srv.get("enabled"):
                core.start_multi_obhod(active_overrides=self._failover.overrides())
            msg = f"«{srv['name']}» переключён на резерв" if now_bak else f"«{srv['name']}» возвращён на основной"
            core.emit_log(msg, "WARN" if now_bak else "OK")
            return {"ok": True, "message": msg, "overrides": self._failover.overrides()}

    def delete_vpn(self, vpn_id: str) -> dict:
        with self._tunnel_lock:
            try:
                srv = next((s for s in core.list_servers() if s.get("id") == vpn_id), None)
                was_on = bool(srv and srv.get("enabled"))
                core.remove_server(vpn_id)
                for other in core.list_servers():
                    if other.get("backup_id") == vpn_id:
                        core.update_vpn(other["id"], backup_id="")
                if was_on:
                    core.start_multi_obhod(active_overrides=self._failover.overrides())
                return {"ok": True}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

    def save_vpn(self, payload: dict) -> dict:
        try:
            vpn_id = payload.get("id")
            name = str(payload.get("name") or "").strip()
            raw_cfg = str(payload.get("config") or "").strip()
            mode = str(payload.get("mode") or "all")
            if mode not in core.VPN_ROUTING_MODES:
                raise ValueError("Режим трафика должен быть all, except или only")
            rules_raw = str(payload.get("rules") or "")
            rules_list = [r.strip() for r in rules_raw.splitlines() if r.strip()] if mode != "all" else []
            ks_enabled = bool(payload.get("kill_switch", False))
            ks_scope = core._normalize_ks_scope(payload.get("kill_switch_scope"))
            ks_rules_raw = str(payload.get("kill_switch_rules") or "")
            ks_rules_list = [r.strip() for r in ks_rules_raw.splitlines() if r.strip()] if ks_scope == "only" else []
            ks_strict = bool(payload.get("kill_switch_strict_when_off", False))
            if rules_list:
                core.parse_vpn_rules(rules_list)
            if ks_rules_list:
                core.parse_vpn_rules(ks_rules_list)

            if vpn_id:
                srv = next((s for s in core.list_servers() if s.get("id") == vpn_id), None)
                if srv is None:
                    return {"ok": False, "error": "VPN не найден"}
                prev_strict = bool(srv.get("kill_switch") and srv.get("kill_switch_strict_when_off"))
                migrated_wg = False
                unlink_after_update: Path | None = None
                if "awg_id" in srv:
                    import obhod_awg
                    cfg_text = raw_cfg
                    old_native_path = None
                    try:
                        old_native_path = core.native_path(srv)
                    except Exception:
                        old_native_path = None
                    if not cfg_text and old_native_path and old_native_path.is_file():
                        try:
                            cfg_text = old_native_path.read_text(encoding="utf-8-sig")
                        except OSError:
                            cfg_text = ""
                    low_cfg = cfg_text.lower()
                    if cfg_text and "[interface]" in low_cfg and "[peer]" in low_cfg and not obhod_awg.is_amneziawg_obfuscated(cfg_text):
                        parsed_wg = profiles.parse_wireguard_conf(cfg_text, name=name or srv["name"])
                        data = core.load_servers()
                        target = next((s for s in data["servers"] if s.get("id") == vpn_id), None)
                        if target is not None:
                            target.pop("awg_id", None)
                            target["outbound"] = parsed_wg["outbound"]
                            target["host"] = parsed_wg["host"]
                            target["raw_config"] = cfg_text
                            target["name"] = (name or target.get("name") or parsed_wg["name"]).strip()[:40]
                            core.validate_server(target)
                            core.save_servers(data)
                            unlink_after_update = old_native_path
                            raw_cfg = cfg_text
                            migrated_wg = True
                elif (
                    (srv.get("outbound") or {}).get("type") == "wireguard"
                    and raw_cfg
                    and raw_cfg != str(srv.get("raw_config") or "").strip()
                ):
                    import obhod_awg
                    if obhod_awg.is_amneziawg_obfuscated(raw_cfg):
                        return {"ok": False, "error": "Для AmneziaWG с обфускацией добавьте профиль как новый .conf"}
                    parsed_wg = profiles.parse_wireguard_conf(raw_cfg, name=name or srv["name"])
                    data = core.load_servers()
                    target = next((s for s in data["servers"] if s.get("id") == vpn_id), None)
                    if target is not None:
                        target["outbound"] = parsed_wg["outbound"]
                        target["host"] = parsed_wg["host"]
                        target["raw_config"] = raw_cfg
                        target["name"] = (name or target.get("name") or parsed_wg["name"]).strip()[:40]
                        core.validate_server(target)
                        core.save_servers(data)
                if not migrated_wg and raw_cfg and core.native_protocol(srv):
                    core.save_native_config(srv, raw_cfg)
                core.update_vpn(
                    vpn_id,
                    name=name or srv["name"],
                    vpn_mode=mode,
                    vpn_rules=rules_list,
                    raw_config=raw_cfg,
                    kill_switch=ks_enabled,
                    kill_switch_scope=ks_scope,
                    kill_switch_rules=ks_rules_list,
                    kill_switch_strict_when_off=ks_strict,
                )
                if unlink_after_update is not None:
                    try:
                        unlink_after_update.unlink(missing_ok=True)
                    except OSError:
                        pass
                if srv.get("enabled") or (ks_enabled and ks_strict) or prev_strict:
                    with self._tunnel_lock:
                        ok, msg = core.start_multi_obhod(active_overrides=self._failover.overrides())
                        net.reset_tunnel_probe()
                    if not ok:
                        return {"ok": False, "error": msg}
                return {"ok": True}

            if payload.get("proto") == "VPS":
                vps_host = str(payload.get("vps_host") or "").strip()
                vps_port = int(payload.get("vps_port") or 22)
                vps_user = str(payload.get("vps_user") or "root").strip() or "root"
                vps_pass = str(payload.get("vps_pass") or "")
                if not vps_host:
                    return {"ok": False, "error": "Укажи IP или домен VPS-сервера"}
                if not vps_pass:
                    return {"ok": False, "error": "Укажи пароль SSH для подключения к VPS"}
                import obhod_provision as prov
                server_rec = prov.Provisioner(
                    vps_host, port=vps_port, user=vps_user, password=vps_pass, log=core.emit_log
                ).provision(name or vps_host)
                added = [core.add_server(server_rec)]
            else:
                if not raw_cfg:
                    return {"ok": False, "error": "Вставь ссылку, подписку или конфиг VPN"}

                added = []
                low = raw_cfg.lower()
                if low.startswith("obhod://"):
                    rec = core.import_link(raw_cfg)
                    rec["raw_config"] = raw_cfg
                    added = [core.add_server(rec)]
                elif "[interface]" in low and "[peer]" in low:
                    import obhod_awg
                    if not obhod_awg.is_amneziawg_obfuscated(raw_cfg):
                        rec = profiles.parse_wireguard_conf(raw_cfg, name=name)
                        added = [core.add_server(rec)]
                    else:
                        import tempfile
                        with tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False, encoding="utf-8") as tmp:
                            tmp.write(raw_cfg)
                            tmp_path = Path(tmp.name)
                        try:
                            added = [core.import_awg(tmp_path)]
                        finally:
                            tmp_path.unlink(missing_ok=True)
                elif "remote " in low and ("<ca>" in low or "dev tun" in low or "dev tap" in low):
                    import tempfile
                    with tempfile.NamedTemporaryFile("w", suffix=".ovpn", delete=False, encoding="utf-8") as tmp:
                        tmp.write(raw_cfg)
                        tmp_path = Path(tmp.name)
                    try:
                        added = [core.import_ovpn(tmp_path)]
                    finally:
                        tmp_path.unlink(missing_ok=True)
                else:
                    resolved = profiles.unwrap_profile_link(raw_cfg)
                    if resolved.lower().startswith("https://"):
                        count, entry = core.refresh_subscription(
                            resolved,
                            default_mode=mode,
                            default_rules=rules_list,
                            default_ks=ks_enabled,
                            default_ks_scope=ks_scope,
                            default_ks_rules=ks_rules_list,
                            default_ks_strict=ks_strict,
                            enable_auto_if_none=True,
                        )
                        if any(s.get("enabled") for s in core.list_servers()):
                            def _bg_start_sub() -> None:
                                with self._tunnel_lock:
                                    core.start_multi_obhod(active_overrides=self._failover.overrides())
                                    net.reset_tunnel_probe()
                                self._sync_session_state(True)
                                self._trigger_exit_ip_refresh(delay=0.5)
                            threading.Thread(target=_bg_start_sub, daemon=True).start()
                        core.emit_log(f"Подписка «{entry.get('name', resolved)}»: загружено {count} серверов", "OK")
                        return {"ok": True, "count": count, "subscription": entry}
                    else:
                        for p in profiles.parse_profiles(resolved):
                            p["raw_config"] = raw_cfg
                            added.append(core.add_server(p))

            had_any_enabled = any(s.get("enabled") for s in core.list_servers())
            should_auto_start = False
            for idx, rec in enumerate(added):
                enable_this = idx == 0 and not had_any_enabled
                if enable_this:
                    should_auto_start = True
                eff_mode = mode
                eff_rules = rules_list
                if mode == "all" and not rules_list and rec.get("vpn_mode") == "only" and rec.get("vpn_rules"):
                    eff_mode = "only"
                    eff_rules = list(rec["vpn_rules"])
                core.update_vpn(
                    rec["id"],
                    name=(name if name and len(added) == 1 else rec["name"]),
                    vpn_mode=eff_mode,
                    vpn_rules=eff_rules,
                    enabled=enable_this,
                    kill_switch=ks_enabled,
                    kill_switch_scope=ks_scope,
                    kill_switch_rules=ks_rules_list,
                    kill_switch_strict_when_off=ks_strict,
                )
            if should_auto_start:
                def _bg_start_new() -> None:
                    with self._tunnel_lock:
                        core.start_multi_obhod(active_overrides=self._failover.overrides())
                        net.reset_tunnel_probe()
                    self._sync_session_state(True)
                    self._trigger_exit_ip_refresh(delay=0.5)
                threading.Thread(target=_bg_start_new, daemon=True).start()
            return {"ok": True, "count": len(added)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def pick_vpn_file(self) -> dict:
        if self._window is None:
            return {"error": "Окно не готово"}
        import webview
        files = self._window.create_file_dialog(
            webview.OPEN_DIALOG,
            file_types=("VPN конфиги (*.conf;*.ovpn;*.txt;*.json)", "Все файлы (*.*)"),
        )
        if not files:
            return {}
        p = Path(files[0])
        return {"name": p.stem, "content": p.read_text(encoding="utf-8-sig", errors="replace")}

    def pick_app_file(self) -> dict:
        if self._window is None:
            return {}
        import webview
        ftypes = ("Приложения (*.exe)", "Все файлы (*.*)") if sys.platform == "win32" else ("Все файлы (*.*)",)
        files = self._window.create_file_dialog(webview.OPEN_DIALOG, file_types=ftypes)
        if not files:
            return {}
        return {"app": core.normalize_process(str(files[0]))}

    def list_apps(self) -> list[dict]:
        return core.list_system_apps()

    def pick_log_dir(self) -> dict:
        if self._window is None:
            return {}
        import webview
        dirs = self._window.create_file_dialog(webview.FOLDER_DIALOG)
        return {"path": str(dirs[0])} if dirs else {}

    def open_log_dir(self, raw_dir: str = "") -> dict:
        P = core.plat
        if P and hasattr(P, "open_folder"):
            P.open_folder(obhod_log.resolve_log_dir(raw_dir, P.app_dir()))
        return {"ok": True}

    def clear_logs(self) -> dict:
        with self._lock:
            self._logs.clear()
            self._log_seq += 1
        return {"ok": True, "log_seq": self._log_seq}

    def save_settings(self, payload: dict) -> dict:
        try:
            opts = core.get_options()
            prev_autostart = bool(opts.get("autostart", False))
            lvl = "diagnostic" if payload.get("diagnostic") else "standard"
            validated = core.validate_options(
                opts.get("transport", "auto"),
                str(payload.get("doh_server") or "1.1.1.1"),
                str(payload.get("mtu") or "1400"),
                kill_switch=bool(payload.get("kill_switch")),
                autostart=bool(payload.get("autostart")),
                log_enabled=True,
                log_level=lvl,
                log_dir=str(payload.get("log_dir") or "").strip(),
                browser_privacy=bool(payload.get("browser_privacy", opts.get("browser_privacy", True))),
            )
            validated["auto_return"] = bool(payload.get("auto_return", True))
            validated["auto_update"] = bool(payload.get("auto_update", True))
            validated["theme"] = opts.get("theme", "dark")
            try:
                validated["failover_threshold"] = max(1, min(10, int(payload.get("failover_threshold") or 3)))
            except (TypeError, ValueError):
                validated["failover_threshold"] = 3
            core.save_lists_and_options(core.get_lists(), validated)
            if (
                validated["autostart"] != prev_autostart
                and core.plat
                and hasattr(core.plat, "set_autostart")
            ):
                want_auto = validated["autostart"]

                def _apply_autostart() -> None:
                    try:
                        core.plat.set_autostart(want_auto)
                    except Exception as exc:
                        core.emit_log(f"Ошибка автозапуска: {exc}", "WARN")

                threading.Thread(target=_apply_autostart, daemon=True).start()
            P = core.plat
            log_dir = str(obhod_log.resolve_log_dir(validated.get("log_dir", ""), P.app_dir())) if P else ""
            core.emit_log("Настройки сохранены", "OK")
            return {"ok": True, "options": validated, "log_dir": log_dir}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _start_bg_ping(self, servers: list[dict]) -> None:
        if not servers or self._ping_refresh_busy:
            return
        self._ping_refresh_busy = True

        def _run() -> None:
            try:
                res = failover.measure_all_servers(servers)
                if res:
                    with self._lock:
                        self._latencies.update(res)
            except Exception:
                pass
            finally:
                self._ping_refresh_busy = False

        threading.Thread(target=_run, daemon=True).start()

    def ping_all(self) -> dict:
        res = failover.measure_all_servers(core.list_servers())
        with self._lock:
            self._latencies.update(res)
        core.emit_log(f"Пинг обновлён для {len(res)} профилей", "INFO")
        return {"ok": True, "latencies": res}

    def ping_group(self, url: str) -> dict:
        members = [
            s for s in core.list_servers()
            if (s.get("profile_options") or {}).get("subscription_url") == url
            or s.get("auto_select_group") == url
        ]
        res = failover.measure_all_servers(members)
        with self._lock:
            self._latencies.update(res)
        core.emit_log(f"Пинг группы обновлён ({len(res)} профилей)", "INFO")
        return {"ok": True, "latencies": res}

    def _subscription_active_fingerprint(self, url: str) -> list[tuple]:
        fp: list[tuple] = []
        for s in core.list_servers():
            if not s.get("enabled"):
                continue
            if (s.get("profile_options") or {}).get("subscription_url") != url and s.get("auto_select_group") != url:
                continue
            native_hash = ""
            if core.native_protocol(s):
                try:
                    native_hash = core.native_path(s).read_text(encoding="utf-8-sig")
                except Exception:
                    native_hash = ""
            fp.append((
                str(s.get("id") or ""),
                str(s.get("host") or ""),
                json.dumps(s.get("outbound"), sort_keys=True) if s.get("outbound") else "",
                native_hash,
                str(s.get("vpn_mode") or "all"),
            ))
        return fp

    def refresh_subscription(self, url: str) -> dict:
        try:
            before_fp = self._subscription_active_fingerprint(url)
            count, entry = core.refresh_subscription(url)
            after_fp = self._subscription_active_fingerprint(url)
            any_on = bool(after_fp)
            if (any_on or before_fp) and before_fp != after_fp:
                with self._tunnel_lock:
                    core.start_multi_obhod(active_overrides=self._failover.overrides())
                    net.reset_tunnel_probe()
                    core.emit_log("Активный туннель перезапущен с обновлённой конфигурацией", "INFO")
            core.emit_log(f"Подписка «{entry.get('name', url)}» обновлена ({count} серверов)", "OK")
            return {"ok": True, "count": count, "subscription": entry}
        except Exception as exc:
            core.emit_log(f"Ошибка обновления подписки: {exc}", "ERR")
            return {"ok": False, "error": str(exc)}

    def delete_subscription(self, url: str) -> dict:
        with self._tunnel_lock:
            try:
                was_on = any(
                    s.get("enabled") for s in core.list_servers()
                    if (s.get("profile_options") or {}).get("subscription_url") == url
                    or s.get("auto_select_group") == url
                )
                core.remove_subscription(url, delete_servers=True)
                if was_on:
                    core.start_multi_obhod(active_overrides=self._failover.overrides())
                    net.reset_tunnel_probe()
                    self._sync_session_state(any(s.get("enabled") for s in core.list_servers()))
                    self._trigger_exit_ip_refresh(delay=0.4)
                core.emit_log("Подписка удалена", "INFO")
                return {"ok": True}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

    def save_custom_group(self, payload: dict) -> dict:
        with self._tunnel_lock:
            try:
                gid = payload.get("id")
                name = str(payload.get("name") or "").strip()
                auto_select = bool(payload.get("auto_select", True))
                member_ids = [str(x) for x in (payload.get("member_ids") or []) if x]
                entry = core.save_custom_group(gid, name, auto_select=auto_select, member_ids=member_ids)
                if any(s.get("enabled") for s in core.list_servers()):
                    core.start_multi_obhod(active_overrides=self._failover.overrides())
                    net.reset_tunnel_probe()
                core.emit_log(f"Группа «{entry['name']}» сохранена", "OK")
                return {"ok": True, "group": entry}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

    def delete_custom_group(self, group_id: str, delete_members: bool = False) -> dict:
        with self._tunnel_lock:
            try:
                was_on = any(
                    s.get("enabled") for s in core.list_servers()
                    if (s.get("profile_options") or {}).get("subscription_url") == group_id
                    or s.get("auto_select_group") == group_id
                )
                core.delete_custom_group(group_id, delete_members=bool(delete_members))
                if was_on:
                    core.start_multi_obhod(active_overrides=self._failover.overrides())
                    net.reset_tunnel_probe()
                    self._sync_session_state(any(s.get("enabled") for s in core.list_servers()))
                    self._trigger_exit_ip_refresh(delay=0.4)
                core.emit_log("Группа удалена", "INFO")
                return {"ok": True}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

    def check_updates(self) -> dict:
        res = updater.check_for_update()
        with self._update_lock:
            self._last_update_info = dict(res)
        return res

    def _set_update_state(self, **kwargs) -> None:
        with self._update_lock:
            self._update_state.update(kwargs)

    def get_update_progress(self) -> dict:
        with self._update_lock:
            return dict(self._update_state)

    def start_update_install(self, info: dict | None = None) -> dict:
        with self._update_lock:
            if self._update_state.get("phase") in ("downloading", "verifying", "installing", "restarting"):
                return {"ok": True, "already_running": True}
            target = dict(info) if isinstance(info, dict) and info.get("asset_url") else dict(self._last_update_info or {})
        asset_url = str(target.get("asset_url") or "")
        version = str(target.get("latest") or "").strip()
        asset_name = str(target.get("asset_name") or "").strip()
        sha256 = str(target.get("sha256") or "").strip()
        release_url = str(target.get("url") or "")
        try:
            expected_size = int(target.get("asset_size") or 0)
        except (TypeError, ValueError):
            expected_size = 0
        if not asset_url.startswith("https://"):
            return {"ok": False, "error": "Нет прямой ссылки на установщик в релизе"}
        if not target.get("auto_install", False):
            return {"ok": False, "error": target.get("manual_reason") or "Автоустановка недоступна на этой платформе", "url": release_url}

        self._set_update_state(
            phase="downloading",
            progress=0,
            downloaded=0,
            total=expected_size,
            version=version,
            message=f"Загрузка v{version}…",
            error="",
            url=release_url,
            done=False,
        )

        def _worker() -> None:
            import tempfile
            try:
                dest_dir = Path(tempfile.gettempdir()) / "obhod-updates"

                def _on_progress(downloaded: int, total: int) -> None:
                    pct = int(round((downloaded * 100.0) / total)) if total > 0 else 0
                    pct = max(0, min(100, pct))
                    dl_mb = downloaded / (1024 * 1024)
                    if total > 0:
                        tot_mb = total / (1024 * 1024)
                        msg = f"Загрузка v{version} · {dl_mb:.1f} / {tot_mb:.1f} МБ"
                    else:
                        msg = f"Загрузка v{version} · {dl_mb:.1f} МБ"
                    self._set_update_state(
                        phase="downloading",
                        progress=pct,
                        downloaded=downloaded,
                        total=total,
                        message=msg,
                    )

                installer = updater.download_update(
                    asset_url,
                    dest_dir,
                    filename=asset_name,
                    expected_sha256=sha256,
                    expected_size=expected_size,
                    on_progress=_on_progress,
                )
                self._set_update_state(
                    phase="verifying",
                    progress=100,
                    message="Проверка установщика…",
                )
                core.emit_log(f"Обновление v{version} загружено: {installer.name}", "OK")
                self._set_update_state(
                    phase="installing",
                    progress=100,
                    message=f"Установка v{version}…",
                )
                ok, msg = updater.install_and_restart(installer)
                if not ok:
                    self._set_update_state(phase="error", error=msg, message=msg, done=True)
                    core.emit_log(f"Ошибка обновления: {msg}", "ERROR")
                    return
                self._set_update_state(
                    phase="restarting",
                    progress=100,
                    message=f"Перезапуск на v{version}…",
                    done=True,
                )
                core.emit_log(f"Перезапуск для установки v{version}", "OK")
                time.sleep(0.9)
                quit_fn = self._quit_for_update
                if callable(quit_fn):
                    quit_fn()
            except Exception as exc:
                err_msg = str(exc) or "Не удалось загрузить обновление"
                self._set_update_state(phase="error", error=err_msg, message=err_msg, done=True)
                core.emit_log(f"Ошибка обновления: {err_msg}", "ERROR")

        threading.Thread(target=_worker, daemon=True).start()
        return {"ok": True}

    def open_url(self, url: str) -> dict:
        if str(url).startswith("https://"):
            webbrowser.open(url)
        return {"ok": True}


_THEME_BG = {
    "dark": "#000000",
    "light": "#f5f5f3",
    "classic": "#f5f5f3",
    "graphite": "#f5f5f3",
}
_TRANSPARENT_ICON_HANDLE = None
_APP_ICON_HANDLE = None


def _find_our_hwnd(window) -> int:
    """Locate the native Win32 HWND for our pywebview window (works even when title == '')."""
    if sys.platform != "win32":
        return 0
    try:
        native = getattr(window, "native", None)
        if native is not None and hasattr(native, "Handle"):
            handle = int(native.Handle.ToInt64())
            if handle:
                return handle
    except Exception:
        pass
    try:
        import ctypes
        import os
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        my_pid = os.getpid()
        found = [0]

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _enum_cb(hwnd, _lp):
            if not user32.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == my_pid and not user32.GetWindow(hwnd, 4):  # GW_OWNER == 4
                found[0] = int(hwnd)
                return False
            return True

        user32.EnumWindows(_enum_cb, 0)
        return found[0]
    except Exception:
        return 0


def _load_app_icon_handle() -> int:
    """Load real obhod.ico as a Win32 HICON for Taskbar / Alt+Tab."""
    global _APP_ICON_HANDLE
    if _APP_ICON_HANDLE:
        return _APP_ICON_HANDLE
    try:
        import ctypes
        from ctypes import wintypes

        ico = None
        if core.plat and hasattr(core.plat, "ensure_icon_file"):
            ico = core.plat.ensure_icon_file()
        if not ico or not Path(ico).is_file():
            cand = core.resource_dir() / "obhod.ico"
            if cand.is_file():
                ico = cand
        if not ico or not Path(ico).is_file():
            return 0
        user32 = ctypes.windll.user32
        user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE,
            wintypes.LPCWSTR,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        user32.LoadImageW.restype = wintypes.HANDLE
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x0010
        LR_DEFAULTSIZE = 0x0040
        hicon = user32.LoadImageW(None, str(ico), IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
        if hicon:
            _APP_ICON_HANDLE = int(hicon)
            return _APP_ICON_HANDLE
    except Exception:
        pass
    return 0


def _apply_win_caption_theme(window, theme: str, *, hide_icon: bool = False) -> None:
    """Keep native Windows frame (resize/snap/maximize) and apply seamless titlebar."""
    if sys.platform != "win32":
        return
    global _TRANSPARENT_ICON_HANDLE
    try:
        import ctypes
        from ctypes import wintypes

        hwnd = _find_our_hwnd(window)
        if not hwnd:
            return
        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi

        # Always assign the real OBHOD icon to ICON_BIG / GCLP_HICON so the
        # Windows Taskbar and Alt+Tab always display the crisp app icon.
        WM_SETICON = 0x0080
        GCLP_HICON = -14
        GCLP_HICONSM = -34
        SWP_FLAGS = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020
        app_hicon = _load_app_icon_handle()
        if app_hicon:
            user32.SendMessageW(hwnd, WM_SETICON, 1, app_hicon)  # ICON_BIG -> Taskbar / Alt+Tab
            try:
                user32.SetClassLongPtrW(hwnd, GCLP_HICON, app_hicon)
            except Exception:
                pass

        # Hide only the small titlebar caption icon using a transparent 16x16 icon
        if hide_icon:
            if not _TRANSPARENT_ICON_HANDLE:
                and_mask = (ctypes.c_ubyte * (16 * 16 // 8))(*([0xFF] * 32))
                xor_mask = (ctypes.c_ubyte * (16 * 16 * 4))()
                user32.CreateIcon.restype = wintypes.HANDLE
                _TRANSPARENT_ICON_HANDLE = user32.CreateIcon(None, 16, 16, 1, 32, and_mask, xor_mask)
            if _TRANSPARENT_ICON_HANDLE:
                user32.SendMessageW(hwnd, WM_SETICON, 0, _TRANSPARENT_ICON_HANDLE)  # ICON_SMALL -> titlebar
                try:
                    user32.SetClassLongPtrW(hwnd, GCLP_HICONSM, _TRANSPARENT_ICON_HANDLE)
                except Exception:
                    pass
                user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_FLAGS)

        # Match caption & text color to active theme (COLORREF = 0x00BBGGRR)
        is_light = theme in ("light", "classic", "graphite")
        dark_val = ctypes.c_int(0 if is_light else 1)
        if dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_val), ctypes.sizeof(dark_val)) != 0:
            dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(dark_val), ctypes.sizeof(dark_val))
        bg_hex = _THEME_BG.get(theme, "#000000").lstrip("#")
        r, g, b = int(bg_hex[0:2], 16), int(bg_hex[2:4], 16), int(bg_hex[4:6], 16)
        colorref = ctypes.c_int(r | (g << 8) | (b << 16))
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(colorref), ctypes.sizeof(colorref))
        txt = ctypes.c_int(0x00101215 if is_light else 0x00FFFFFF)
        dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(txt), ctypes.sizeof(txt))
    except Exception:
        pass


def _start_pystray(window, icon_path: Path, on_quit):
    try:
        import pystray
        from PIL import Image
    except ImportError:
        return None
    if not icon_path.is_file():
        return None
    img = Image.open(icon_path)

    def _show(_icon=None, _item=None):
        try:
            window.show()
            window.restore()
        except Exception:
            pass

    def _exit(icon, _item=None):
        icon.stop()
        on_quit()

    menu = pystray.Menu(
        pystray.MenuItem("Открыть OBHOD", _show, default=True),
        pystray.MenuItem("Выйти", _exit),
    )
    tray = pystray.Icon("OBHOD", img, "OBHOD", menu)
    tray.run_detached()
    return tray


def _attach_qt_tray(window, icon_path: Path, on_quit):
    """Create a native Qt6 system tray icon when pywebview runs on Qt/Linux."""
    try:
        from PySide6.QtGui import QAction, QIcon
        from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon
    except ImportError:
        return None
    app = QApplication.instance()
    if app is None:
        return None
    existing = getattr(app, "_obhod_tray", None)
    if existing is not None:
        existing.show()
        return existing
    app.setQuitOnLastWindowClosed(False)
    icon = QIcon(str(icon_path))
    if icon.isNull():
        fallback = Path(__file__).resolve().parent / "obhod-icon.png"
        icon = QIcon(str(fallback))
    tray = QSystemTrayIcon(icon, app)
    tray.setToolTip("OBHOD")
    menu = QMenu()
    act_open = QAction("Открыть OBHOD", menu)
    act_open.triggered.connect(lambda: (window.show(), window.restore()))
    act_quit = QAction("Выйти", menu)
    act_quit.triggered.connect(lambda: (tray.hide(), on_quit()))
    menu.addAction(act_open)
    menu.addSeparator()
    menu.addAction(act_quit)
    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: (window.show(), window.restore())
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick)
        else None
    )
    tray.show()
    app.aboutToQuit.connect(tray.hide)
    # Keep references alive on app
    app._obhod_tray = tray
    app._obhod_tray_menu = menu
    return tray


def _centered_geometry(default_w: int = 640, default_h: int = 820) -> tuple[int, int, int | None, int | None]:
    """Return (width, height, x, y) centered in the primary monitor work area."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            rect = wintypes.RECT()
            # SPI_GETWORKAREA = 0x0030 (excludes taskbar)
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
                work_w = max(640, rect.right - rect.left)
                work_h = max(620, rect.bottom - rect.top)
                w = min(default_w, work_w - 40)
                h = min(default_h, work_h - 48)
                x = rect.left + (work_w - w) // 2
                y = rect.top + (work_h - h) // 2
                return int(w), int(h), int(x), int(y)
        except Exception:
            pass
    return default_w, default_h, None, None


_WEBVIEW2_CLIENT_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


def _has_webview2_runtime() -> bool:
    """Return True if Microsoft Edge WebView2 Runtime is installed on Windows."""
    if sys.platform != "win32":
        return True
    try:
        import winreg
    except ImportError:
        return True
    subpaths = (
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{_WEBVIEW2_CLIENT_GUID}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{_WEBVIEW2_CLIENT_GUID}"),
        (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{_WEBVIEW2_CLIENT_GUID}"),
    )
    for root, subkey in subpaths:
        try:
            with winreg.OpenKey(root, subkey) as key:
                pv, _ = winreg.QueryValueEx(key, "pv")
                val = str(pv or "").strip()
                if val and val != "0.0.0.0":
                    return True
        except OSError:
            continue
    return False


def _is_basic_display_adapter() -> bool:
    """Detect Microsoft Basic Display Adapter on fresh Windows installs without GPU drivers."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class DISPLAY_DEVICEW(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("DeviceName", wintypes.WCHAR * 32),
                ("DeviceString", wintypes.WCHAR * 128),
                ("StateFlags", wintypes.DWORD),
                ("DeviceID", wintypes.WCHAR * 128),
                ("DeviceKey", wintypes.WCHAR * 128),
            ]

        user32 = ctypes.windll.user32
        dev = DISPLAY_DEVICEW()
        dev.cb = ctypes.sizeof(DISPLAY_DEVICEW)
        idx = 0
        while user32.EnumDisplayDevicesW(None, idx, ctypes.byref(dev), 0):
            idx += 1
            if dev.StateFlags & 0x00000004:  # DISPLAY_DEVICE_PRIMARY_DEVICE
                name = (dev.DeviceString or "").lower()
                return "basic display" in name or "базовый видеоадаптер" in name
    except Exception:
        pass
    return False


def _webview_storage_dir() -> Path | None:
    """Return a writable per-user directory for WebView2 data (%LOCALAPPDATA%\\OBHOD-VPS\\webview2)."""
    try:
        base = core.plat.app_dir() if core.plat and hasattr(core.plat, "app_dir") else Path.home() / ".obhod-vps"
        wv_dir = Path(base) / "webview2"
        wv_dir.mkdir(parents=True, exist_ok=True)
        return wv_dir
    except Exception:
        return None


def run_webview() -> None:
    if sys.platform == "win32" and not _has_webview2_runtime():
        core.emit_log("Microsoft Edge WebView2 Runtime не найден — запуск резервного интерфейса", "WARN")
        import obhod_gui
        obhod_gui.run_gui()
        return

    wv_dir = _webview_storage_dir()
    if sys.platform == "win32":
        if wv_dir is not None:
            os.environ["WEBVIEW2_USER_DATA_FOLDER"] = str(wv_dir)
        if _is_basic_display_adapter():
            existing_args = os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "").strip()
            if "--disable-gpu" not in existing_args:
                os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
                    f"{existing_args} --disable-gpu".strip()
                )

    import webview

    if sys.platform == "win32" and core.plat and hasattr(core.plat, "set_taskbar_identity"):
        try:
            core.plat.set_taskbar_identity()
        except Exception:
            pass

    ui_dir = _ui_dir()
    if sys.platform != "win32":
        # Clear QtWebEngine HTTP cache on launch so UI updates are never served stale.
        qt_cache = Path.home() / ".cache" / "obhod_app.py" / "QtWebEngine"
        if qt_cache.is_dir():
            shutil.rmtree(qt_cache, ignore_errors=True)
    logo_dst = ui_dir / "obhod-icon.png"
    logo_src = core.resource_dir() / "obhod-icon.png"
    if not logo_dst.is_file() and logo_src.is_file():
        try:
            shutil.copy2(logo_src, logo_dst)
        except OSError:
            pass
    icon_for_tray = core.resource_dir() / ("obhod.ico" if sys.platform == "win32" else "obhod-icon.png")
    if not icon_for_tray.is_file():
        icon_for_tray = logo_dst

    bridge = ObhodBridge()
    quitting = {"v": False}
    tray_holder: dict[str, object] = {"tray": None}

    init_theme = core.get_options().get("theme", "dark")
    # Keep native Windows frame (full resize/Aero Snap/maximize),
    # pass empty title on Windows and install a transparent caption icon + matching DWM color.
    win_title = "" if sys.platform == "win32" else core.APP_NAME
    win_w, win_h, win_x, win_y = _centered_geometry(640, 820)
    start_hidden = "--minimized" in sys.argv
    window = webview.create_window(
        win_title,
        url=str((ui_dir / "index.html").resolve()),
        js_api=bridge,
        width=win_w,
        height=win_h,
        x=win_x,
        y=win_y,
        min_size=(580, 620),
        resizable=True,
        hidden=start_hidden,
        background_color=_THEME_BG.get(init_theme, "#000000"),
    )

    def do_quit() -> None:
        if quitting["v"]:
            return
        quitting["v"] = True
        try:
            bridge._stop_evt.set()
        except Exception:
            pass
        if sys.platform == "win32":
            try:
                core.stop_obhod()
            except Exception:
                pass
        try:
            window.destroy()
        except Exception:
            pass

    bridge._quit_for_update = do_quit

    def on_closing():
        if quitting["v"] or tray_holder["tray"] is None:
            return True
        try:
            window.hide()
        except Exception:
            return True
        return False

    def on_started() -> None:
        if sys.platform == "win32":
            _apply_win_caption_theme(window, init_theme, hide_icon=True)
            threading.Timer(0.35, _apply_win_caption_theme, args=(window, init_theme), kwargs={"hide_icon": True}).start()
            tray_holder["tray"] = _start_pystray(window, icon_for_tray, do_quit)
        else:
            # pywebview invokes on_started from a worker thread; QTimer.singleShot
            # from a non-Qt thread is silently dropped. Dispatch via queued Signal
            # on the QApplication main thread so the StatusNotifierItem always appears.
            try:
                from PySide6.QtCore import QObject, Qt, Signal
                from PySide6.QtWidgets import QApplication

                app = QApplication.instance()
                if app is not None:
                    class _TrayBridge(QObject):
                        create_sig = Signal()

                    invoker = _TrayBridge()
                    invoker.moveToThread(app.thread())

                    def _create_on_main() -> None:
                        tray = _attach_qt_tray(window, icon_for_tray, do_quit)
                        tray_holder["tray"] = tray
                        if tray is not None:
                            core.emit_log("Иконка OBHOD добавлена в трей", "OK")

                    invoker.create_sig.connect(_create_on_main, Qt.ConnectionType.QueuedConnection)
                    app._obhod_tray_invoker = invoker
                    invoker.create_sig.emit()
                else:
                    tray_holder["tray"] = _start_pystray(window, icon_for_tray, do_quit)
            except ImportError:
                tray_holder["tray"] = _start_pystray(window, icon_for_tray, do_quit)

    window.events.closing += on_closing
    bridge.attach(window)
    start_kwargs: dict[str, object] = {"debug": False}
    try:
        sig_params = inspect.signature(webview.start).parameters
        if "http_server" in sig_params:
            start_kwargs["http_server"] = True
        if wv_dir is not None and "storage_path" in sig_params:
            start_kwargs["storage_path"] = str(wv_dir)
        if "private_mode" in sig_params:
            start_kwargs["private_mode"] = False
    except Exception:
        pass
    try:
        webview.start(on_started, **start_kwargs)
    finally:
        bridge.shutdown()
        t = tray_holder.get("tray")
        if t is not None and hasattr(t, "stop"):
            try:
                t.stop()
            except Exception:
                pass
