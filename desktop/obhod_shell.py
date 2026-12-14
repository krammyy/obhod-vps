"""Optional Windows desktop shell integration; call the public API on Tk's thread."""

from __future__ import annotations

import ctypes as C
try:
    from ctypes import wintypes as W
except ImportError:
    W = None  # type: ignore[assignment]
from pathlib import Path
from queue import Empty, SimpleQueue
import sys
try:
    from tkinter import TclError
except ImportError:
    class TclError(Exception):  # type: ignore[no-redef]
        pass


def _api(dll, name, result, *args):
    func = getattr(dll, name)
    func.argtypes = args
    func.restype = result
    return func


def apply_caption(root, background, foreground):
    """Apply native caption colors or a system fallback; return whether either worked.

    Older Windows builds fall back to the matching light/dark system caption.
    Call again after changing the theme. No window styles or controls are replaced.
    """
    if sys.platform != "win32":
        return False
    try:
        rgb = [tuple(n >> 8 for n in root.winfo_rgb(color))
               for color in (background, foreground)]
        root.update_idletasks()  # realize Tk's outer window before resolving HWND
        user = C.WinDLL("user32")
        ancestor = _api(user, "GetAncestor", W.HWND, W.HWND, W.UINT)
        hwnd = ancestor(root.winfo_id(), 2)  # GA_ROOT, not GA_ROOTOWNER
        if not hwnd:
            return False
        set_attr = _api(C.WinDLL("dwmapi"), "DwmSetWindowAttribute", W.LONG,
                        W.HWND, W.DWORD, C.c_void_p, W.DWORD)

        def set_value(attr, n):
            value = W.DWORD(n)
            return set_attr(hwnd, attr, C.byref(value), C.sizeof(value)) >= 0

        r, g, b = rgb[0]
        dark = int(299 * r + 587 * g + 114 * b < 128000)
        mode = set_value(20, dark) or set_value(19, dark)
        colors = [set_value(attr, r | g << 8 | b << 16)
                  for attr, (r, g, b) in zip((35, 36), rgb)]
        if any(colors) or mode:
            refresh = _api(user, "SetWindowPos", W.BOOL, W.HWND, W.HWND,
                           *([C.c_int] * 4), W.UINT)
            # FRAMECHANGED without moving, resizing, activating or reordering.
            refresh(hwnd, None, 0, 0, 0, 0, 0x0037)
        return all(colors) or mode
    except (AttributeError, OSError, TclError):
        return False


_TRAY_MESSAGE = 0x8001  # WM_APP + 1
_ICON_ID = 1
_OPEN, _EXIT = 1, 2
_NIM_ADD, _NIM_MODIFY, _NIM_DELETE, _NIM_SETFOCUS, _NIM_SETVERSION = range(5)
_WNDPROC = getattr(C, "WINFUNCTYPE", C.CFUNCTYPE)(
    C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class _WindowClass(C.Structure):
    _fields_ = [("style", W.UINT), ("proc", _WNDPROC),
                ("cls_extra", C.c_int), ("wnd_extra", C.c_int),
                ("instance", W.HINSTANCE), ("icon", W.HICON),
                ("cursor", W.HANDLE), ("brush", W.HBRUSH),
                ("menu_name", W.LPCWSTR), ("name", W.LPCWSTR)]


class _NotifyIconData(C.Structure):
    _fields_ = [("size", W.DWORD), ("hwnd", W.HWND), ("id", W.UINT),
                ("flags", W.UINT), ("callback", W.UINT), ("icon", W.HICON),
                ("tip", W.WCHAR * 128), ("state", W.DWORD), ("state_mask", W.DWORD),
                ("info", W.WCHAR * 256), ("version", W.UINT),
                ("info_title", W.WCHAR * 64), ("info_flags", W.DWORD),
                ("guid", C.c_ubyte * 16), ("balloon_icon", W.HICON)]


class _WindowsIcon:
    """Hidden Win32 window pumped by Tk; its WndProc never calls Tk."""

    def __init__(self, actions):
        self.actions = actions
        user = C.WinDLL("user32", use_last_error=True)

        def bind(name, result, *args):
            return _api(user, name, result, *args)

        self._notify = _api(C.WinDLL("shell32"), "Shell_NotifyIconW", W.BOOL,
                            W.DWORD, C.POINTER(_NotifyIconData))
        self._default = bind("DefWindowProcW", C.c_ssize_t, W.HWND, W.UINT,
                             W.WPARAM, W.LPARAM)
        self.post = bind("PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
        self._foreground = bind("SetForegroundWindow", W.BOOL, W.HWND)
        self._track = bind("TrackPopupMenuEx", W.BOOL, W.HMENU, W.UINT,
                           C.c_int, C.c_int, W.HWND, C.c_void_p)
        self._cursor_pos = bind("GetCursorPos", W.BOOL, C.POINTER(W.POINT))
        self._destroy_window = bind("DestroyWindow", W.BOOL, W.HWND)
        self._destroy_menu = bind("DestroyMenu", W.BOOL, W.HMENU)
        self._destroy_icon = bind("DestroyIcon", W.BOOL, W.HICON)
        self._unregister_class = bind("UnregisterClassW", W.BOOL, W.LPCWSTR, W.HINSTANCE)
        get_module = _api(C.WinDLL("kernel32"), "GetModuleHandleW", W.HMODULE, W.LPCWSTR)
        self._instance = get_module(None)
        self._class_name = f"ObhodTray_{id(self):x}"
        self._proc = _WNDPROC(self._window_proc)  # keep alive through DestroyWindow
        self._class_registered = False
        self._file_icon = self.hwnd = self.menu = None
        self._registered = self._in_menu = False
        self._data = _NotifyIconData()

        try:
            self.taskbar_created = bind("RegisterWindowMessageW", W.UINT, W.LPCWSTR)(
                "TaskbarCreated")
            cls = _WindowClass(proc=self._proc, instance=self._instance, name=self._class_name)
            register = bind("RegisterClassW", W.WORD, C.POINTER(_WindowClass))
            if not self.taskbar_created or not register(C.byref(cls)):
                raise C.WinError(C.get_last_error())
            self._class_registered = True
            create = bind("CreateWindowExW", W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR,
                          W.DWORD, *([C.c_int] * 4), W.HWND, W.HMENU, W.HINSTANCE, C.c_void_p)
            # A hidden top-level window receives TaskbarCreated; HWND_MESSAGE doesn't.
            self.hwnd = create(0, self._class_name, "OBHOD", 0, 0, 0, 0, 0,
                               None, None, self._instance, None)
            if not self.hwnd:
                raise C.WinError(C.get_last_error())
            # Explorer may run at lower integrity than this elevated application.
            allow = bind("ChangeWindowMessageFilterEx", W.BOOL, W.HWND, W.UINT,
                         W.DWORD, C.c_void_p)
            allow(self.hwnd, self.taskbar_created, 1, None)  # MSGFLT_ALLOW, this HWND only

            self.menu = bind("CreatePopupMenu", W.HMENU)()
            append = bind("AppendMenuW", W.BOOL, W.HMENU, W.UINT, C.c_size_t, W.LPCWSTR)
            default = bind("SetMenuDefaultItem", W.BOOL, W.HMENU, W.UINT, W.UINT)
            if not (self.menu and append(self.menu, 0, _OPEN, "Открыть")
                    and append(self.menu, 0, _EXIT, "Выход") and default(self.menu, _OPEN, 0)):
                raise C.WinError(C.get_last_error())

            load = bind("LoadImageW", W.HANDLE, W.HINSTANCE, W.LPCWSTR, W.UINT,
                        C.c_int, C.c_int, W.UINT)
            metric = bind("GetSystemMetrics", C.c_int, C.c_int)
            self._file_icon = load(None, str(Path(__file__).with_name("obhod.ico")),
                                   1, metric(49), metric(50), 0x0010)  # ICON, LR_LOADFROMFILE
            shared = bind("LoadIconW", W.HICON, W.HINSTANCE, C.c_void_p)
            icon = self._file_icon or shared(None, 32512)  # IDI_APPLICATION
            if not icon:
                raise C.WinError(C.get_last_error())
            self._data = _NotifyIconData(
                size=C.sizeof(_NotifyIconData), hwnd=self.hwnd, id=_ICON_ID,
                flags=0x87,  # NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP
                callback=_TRAY_MESSAGE, icon=icon, tip="OBHOD", version=4,
            )
        except (AttributeError, OSError):
            self.close()
            raise

    def _send(self, action):
        return bool(self._notify(action, C.byref(self._data)))

    def ensure(self):
        if self._registered and self._send(_NIM_MODIFY):
            return True
        self._registered = self._send(_NIM_ADD)
        if self._registered and not self._send(_NIM_SETVERSION):
            self._send(_NIM_DELETE)
            self._registered = False
        return self._registered

    def close(self):
        if self._registered:
            self._send(_NIM_DELETE)
            self._registered = False
        if self.menu:
            self._destroy_menu(self.menu)
            self.menu = None
        if self.hwnd:
            self._destroy_window(self.hwnd)
            self.hwnd = None
        if self._class_registered:
            self._unregister_class(self._class_name, self._instance)
            self._class_registered = False
        if self._file_icon:
            self._destroy_icon(self._file_icon)
            self._file_icon = None

    def _popup(self, hwnd, packed_point):
        x = C.c_short(packed_point & 0xFFFF).value
        y = C.c_short((packed_point >> 16) & 0xFFFF).value
        if (x, y) == (-1, -1):
            point = W.POINT()
            if not self._cursor_pos(C.byref(point)):
                return 0
            x, y = point.x, point.y
        self._foreground(hwnd)
        # TPM_RETURNCMD | TPM_NONOTIFY | TPM_RIGHTBUTTON; no WM_COMMAND dispatch.
        command = self._track(self.menu, 0x0182, x, y, hwnd, None)
        self.post(hwnd, 0, 0, 0)  # WM_NULL lets subsequent popup invocations dismiss normally
        if not command:
            self._send(_NIM_SETFOCUS)
        return command

    def _window_proc(self, hwnd, message, wparam, lparam):
        if message == self.taskbar_created:
            if self._registered:
                self.actions.put("refresh")
            return 0
        if message == _TRAY_MESSAGE:
            event = lparam & 0xFFFF  # version 4 notification code
            icon_id = (lparam >> 16) & 0xFFFF
            if self._registered and icon_id == _ICON_ID and not self._in_menu:
                if event in (0x0400, 0x0401):  # NIN_SELECT, NIN_KEYSELECT
                    self.actions.put(_OPEN)
                elif event == 0x007B:  # WM_CONTEXTMENU
                    self._in_menu = True
                    try:
                        command = self._popup(hwnd, wparam)
                        if command in (_OPEN, _EXIT):
                            self.actions.put(command)
                    finally:
                        self._in_menu = False
            return 0
        return self._default(hwnd, message, wparam, lparam)


class Tray:
    """Lazily add a tray icon before withdrawing the root.

    Open deiconifies and lifts the root, then calls the optional ``on_restore``.
    Exit calls ``on_exit``; the owner should call ``stop()`` before destroying Tk.
    The owner also supplies any minimize/close bindings.
    """

    def __init__(self, root, on_exit, on_restore=None):
        self._root = root
        self._on_exit = on_exit
        self._on_restore = on_restore
        self._actions = SimpleQueue()
        self._icon = None
        self._timer = None
        self._stopped = self._hidden = False

    def hide(self) -> bool:
        """Withdraw only after Explorer confirms the icon is ready."""
        if self._stopped or sys.platform != "win32":
            return False
        try:
            if self._icon is None:
                self._icon = _WindowsIcon(self._actions)
            if not self._icon.ensure():
                return False
            if self._timer is None:
                self._timer = self._root.after(50, self._poll)
            self._root.withdraw()
        except (AttributeError, OSError, TclError):
            return False
        self._hidden = True
        return True

    def _restore(self):
        self._hidden = False
        self._root.deiconify()
        self._root.lift()
        if self._on_restore is not None:
            self._on_restore()

    def _poll(self):
        self._timer = None
        try:
            while not self._stopped:
                try:
                    action = self._actions.get_nowait()
                except Empty:
                    break
                if action == _OPEN:
                    self._restore()
                elif action == _EXIT:
                    self._on_exit()
                elif action == "refresh" and self._icon is not None:
                    if not self._icon.ensure() and self._hidden:
                        self._restore()
        finally:
            if not self._stopped and self._timer is None:
                self._timer = self._root.after(50, self._poll)

    def stop(self):
        """Cancel polling and remove the native icon; safe to call twice."""
        self._stopped = True
        if self._timer is not None:
            try:
                self._root.after_cancel(self._timer)
            except TclError:
                pass
            self._timer = None
        if self._icon is not None:
            self._icon.close()
            self._icon = None
