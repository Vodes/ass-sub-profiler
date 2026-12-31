"""Keeps a window below the cursor while it is dragged to a monitor with another scale.

Windows suggests a position and size for the new scale. winit, which Pyzed uses, picks
its own position instead. That can put most of the window back on the old monitor, so
the scale changes again and the window grows and loses the cursor.

Known as https://github.com/rust-windowing/winit/issues/4600 and still in winit 0.30.13.
https://github.com/rust-windowing/winit/pull/4341 fixes it for Windows 11, so this file
can be removed once Pyzed uses a version of winit with that change.
"""

from __future__ import annotations

import sys

__all__ = ["follow_suggested_position"]

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    WM_WINDOWPOSCHANGING = 0x0046
    WM_NCDESTROY = 0x0082
    WM_DPICHANGED = 0x02E0

    class WindowPos(ctypes.Structure):
        _fields_ = (
            ("hwnd", wintypes.HWND),
            ("insert_after", wintypes.HWND),
            ("x", ctypes.c_int),
            ("y", ctypes.c_int),
            ("width", ctypes.c_int),
            ("height", ctypes.c_int),
            ("flags", wintypes.UINT),
        )

    # Own instances, the argument types of `ctypes.windll` are shared with other libraries.
    user32 = ctypes.WinDLL("user32")
    comctl32 = ctypes.WinDLL("comctl32")
    kernel32 = ctypes.WinDLL("kernel32")

    EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    SubclassProc = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, ctypes.c_size_t, ctypes.c_size_t
    )
    user32.EnumThreadWindows.argtypes = [wintypes.DWORD, EnumProc, wintypes.LPARAM]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    comctl32.SetWindowSubclass.argtypes = [wintypes.HWND, SubclassProc, ctypes.c_size_t, ctypes.c_size_t]
    comctl32.RemoveWindowSubclass.argtypes = [wintypes.HWND, SubclassProc, ctypes.c_size_t]
    comctl32.DefSubclassProc.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    comctl32.DefSubclassProc.restype = ctypes.c_ssize_t

    # The suggestions being applied, the innermost last.
    suggested: list[wintypes.RECT] = []

    @SubclassProc
    def handle_message(hwnd: int, message: int, wparam: int, lparam: int, _id: int, _data: int) -> int:
        if message == WM_DPICHANGED:
            suggested.append(wintypes.RECT.from_buffer_copy(wintypes.RECT.from_address(lparam)))
            try:
                return comctl32.DefSubclassProc(hwnd, message, wparam, lparam)
            finally:
                suggested.pop()
        if message == WM_WINDOWPOSCHANGING and suggested:
            rect = suggested[-1]
            position = WindowPos.from_address(lparam)
            position.x, position.y = rect.left, rect.top
            position.width, position.height = rect.right - rect.left, rect.bottom - rect.top
        elif message == WM_NCDESTROY:
            comctl32.RemoveWindowSubclass(hwnd, handle_message, 1)
        return comctl32.DefSubclassProc(hwnd, message, wparam, lparam)


def follow_suggested_position(title: str) -> None:
    """Has to be called on the thread of the window with this title. Only does something on Windows."""
    if sys.platform == "win32":

        @EnumProc
        def install(hwnd: int, _: int) -> bool:
            text = ctypes.create_unicode_buffer(len(title) + 2)
            user32.GetWindowTextW(hwnd, text, len(text))
            if text.value == title:
                comctl32.SetWindowSubclass(hwnd, handle_message, 1, 0)
            return True

        user32.EnumThreadWindows(kernel32.GetCurrentThreadId(), install, 0)
