import ctypes
try:
    from ctypes import wintypes as W
except ImportError:
    W = None
import sys
try:
    import tkinter as tk
except ImportError:
    tk = None
import unittest
from unittest.mock import patch

import obhod_shell as shell


@unittest.skipUnless(sys.platform == "win32", "requires Windows")
class CaptionTests(unittest.TestCase):
    def test_colors_use_tk_wrapper_and_keep_native_styles(self):
        if sys.getwindowsversion().build < 22000:
            self.skipTest("custom caption colors require Windows 11")
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.attributes("-alpha", 0)
        root.update_idletasks()
        user = ctypes.WinDLL("user32")
        user.GetAncestor.argtypes = (W.HWND, W.UINT)
        user.GetAncestor.restype = W.HWND
        user.GetWindowLongW.argtypes = (W.HWND, ctypes.c_int)
        user.GetWindowLongW.restype = W.LONG
        hwnd = user.GetAncestor(root.winfo_id(), 2)
        self.assertNotEqual(hwnd, root.winfo_id())
        style = user.GetWindowLongW(hwnd, -16)
        self.assertEqual(style & 0x00CB0000, 0x00CB0000)  # caption, system menu, min/max

        # Caption/text color attributes are set-only. Record real DWM calls.
        applied = {}
        refreshed = []
        api = shell._api

        def capture(dll, name, *signature):
            native = api(dll, name, *signature)
            if name == "SetWindowPos":
                def refresh(*args):
                    result = native(*args)
                    refreshed.append((args[0], args[-1], result))
                    return result

                return refresh
            if name != "DwmSetWindowAttribute":
                return native

            def record(target, attr, data, size):
                result = native(target, attr, data, size)
                applied[attr] = (target, ctypes.cast(data, ctypes.POINTER(W.DWORD))[0], result)
                return result

            return record

        with patch.object(shell, "_api", capture):
            self.assertTrue(shell.apply_caption(root, "#123456", "#eeddcc"))
        self.assertEqual(applied[35], (hwnd, 0x563412, 0))
        self.assertEqual(applied[36], (hwnd, 0xCCDDEE, 0))
        self.assertEqual(refreshed, [(hwnd, 0x37, 1)])
        self.assertEqual(user.GetWindowLongW(hwnd, -16), style)

    def test_invalid_color_is_nonfatal(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        self.assertFalse(shell.apply_caption(root, "not-a-color", "white"))


class UnsupportedTests(unittest.TestCase):
    def test_other_platform_is_noop_without_touching_tk(self):
        with patch.object(shell.sys, "platform", "linux"):
            self.assertFalse(shell.apply_caption(None, "black", "white"))
            tray = shell.Tray(None, lambda: self.fail("unexpected exit"))
            self.assertFalse(tray.hide())
            tray.stop()


@unittest.skipUnless(sys.platform == "win32", "requires Windows")
class TrayTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.root.attributes("-alpha", 0)
        self.root.update_idletasks()
        self.events = []
        self.tray = shell.Tray(self.root, lambda: self.events.append("exit"),
                               lambda: self.events.append("open"))
        self.addCleanup(self.tray.stop)

    def poll(self):
        done = []
        self.root.after(150, lambda: done.append(True))
        while not done:
            self.root.tk.dooneevent(0)

    def hide(self):
        self.assertTrue(self.tray.hide())  # real Shell_NotifyIcon registration
        native = self.tray._icon
        assert native is not None
        return native

    def select(self, native, event):
        send = shell._api(ctypes.WinDLL("user32"), "SendMessageW", ctypes.c_ssize_t,
                          W.HWND, W.UINT, W.WPARAM, W.LPARAM)
        send(native.hwnd, shell._TRAY_MESSAGE, 0, (1 << 16) | event)

    def test_registration_failure_does_not_withdraw(self):
        native = shell._WindowsIcon(self.tray._actions)
        self.tray._icon = native
        with patch.object(native, "_notify", return_value=0) as notify:
            self.assertFalse(self.tray.hide())
            self.assertEqual(notify.call_args.args[0], shell._NIM_ADD)
        self.assertEqual(self.root.state(), "normal")
        self.assertTrue(self.tray.hide())  # retry once Explorer is available

    def test_native_icon_activates_and_exits_via_tk_poll(self):
        native = self.hide()
        self.assertEqual(self.root.state(), "withdrawn")
        default = shell._api(ctypes.WinDLL("user32"), "GetMenuDefaultItem", W.UINT,
                             W.HMENU, W.UINT, W.UINT)
        self.assertEqual(default(native.menu, 0, 0), shell._OPEN)
        self.select(native, 0x400)  # NIN_SELECT
        self.assertEqual(self.events, [])
        self.poll()
        self.assertEqual(self.events, ["open"])
        self.assertEqual(self.root.state(), "normal")

        with patch.object(native, "_popup", return_value=shell._EXIT) as popup:
            native.post(native.hwnd, shell._TRAY_MESSAGE, 0, (1 << 16) | 0x7B)
            self.poll()
            popup.assert_called_once()
        self.assertEqual(self.events, ["open", "exit"])

    def test_stop_cancels_pending_actions_and_removes_icon(self):
        native = self.hide()
        self.select(native, 0x401)  # NIN_KEYSELECT
        self.tray.stop()
        self.tray.stop()
        self.poll()
        self.assertEqual(self.events, [])
        self.assertFalse(native.hwnd)
        self.assertFalse(self.tray.hide())

    def test_taskbar_recreation_readds_missing_icon(self):
        native = self.hide()
        self.assertTrue(native._send(shell._NIM_DELETE))
        native.post(native.hwnd, native.taskbar_created, 0, 0)
        self.poll()
        self.assertTrue(native._send(shell._NIM_MODIFY))  # Explorer sees it again
        self.assertEqual(self.root.state(), "withdrawn")

    def test_lost_icon_restores_hidden_window_if_readd_fails(self):
        native = self.hide()
        native.post(native.hwnd, native.taskbar_created, 0, 0)
        with patch.object(native, "ensure", return_value=False):
            self.poll()
        self.assertEqual(self.root.state(), "normal")
        self.assertEqual(self.events, ["open"])
