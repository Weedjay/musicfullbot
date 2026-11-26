"""Integrated desktop title bar, retaining native Windows window behavior."""
import ctypes
from ctypes import wintypes
import sys
import tkinter as tk
import customtkinter as ctk
from PIL import ImageTk
from .theme import BG, TEXT
from .widgets import SoftButton
from .chrome_art import (BAR_HEIGHT, BUTTON_WIDTH, BUTTON_HEIGHT, BUTTON_GAP,
                         RIGHT_INSET, CHROME_BG, control_icon, logo_frames, render_surface)


class _MonitorInfo(ctypes.Structure):
    _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT),
                ('rcWork', wintypes.RECT), ('dwFlags', wintypes.DWORD)]


def _maximized_outer_bounds(window, client, work):
    """Fill the work area with the client, placing native resize borders outside."""
    return (work.left - (client.left - window.left),
            work.top - (client.top - window.top),
            work.right + (window.right - client.right),
            work.bottom + (window.bottom - client.bottom))


class DesktopChrome(ctk.CTkFrame):
    def __init__(self, master, on_close, icon=None):
        super().__init__(master, height=BAR_HEIGHT, fg_color=CHROME_BG, bg_color=BG, corner_radius=0)
        self.window = master
        self._on_close = on_close
        self._native_job = None
        self._workarea_job = None
        self._redraw_job = None
        self._glow_job = None
        self._hwnd = None
        self._closed = False
        self._last_zoomed = None
        self._surface_size = None
        self._surface_image = None
        self._glow_step = 0
        self.grid_propagate(False)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.surface = tk.Canvas(self, bg=BG, bd=0, highlightthickness=0)
        self.surface.place(x=0, y=0, relwidth=1, relheight=1)
        self._surface_item = self.surface.create_image(0, 0, anchor='nw')
        self.surface.bind('<Configure>', self._schedule_redraw, add='+')
        source = (icon.cget('light_image') or icon.cget('dark_image')) if icon is not None else None
        self._logo_frames = tuple(ctk.CTkImage(frame, size=(38, 38)) for frame in logo_frames(source))
        self.icon_label = ctk.CTkLabel(self, text='', image=self._logo_frames[0] if self._logo_frames else icon,
                                      width=40, height=40, fg_color=CHROME_BG)
        self.icon_label.grid(row=0, column=0, padx=(12, 8))
        self.caption = ctk.CTkLabel(self, text='MusicFull Bot', anchor='w', text_color=TEXT,
                                    font=('Segoe UI', 14, 'bold'), height=28, fg_color=CHROME_BG)
        self.caption.grid(row=0, column=1, sticky='w')
        self._control_images = {name: ctk.CTkImage(control_icon(name, color), size=(18, 18))
                                for name, color in (('minimize', '#B7E7FF'), ('maximize', '#91F2DF'),
                                                    ('restore', '#91F2DF'), ('close', '#FFC5D3'))}
        common = dict(text='', width=BUTTON_WIDTH, height=BUTTON_HEIGHT, corner_radius=11,
                      border_width=1, bg_color=CHROME_BG)
        self.minimize_button = SoftButton(self, image=self._control_images['minimize'],
            fg_color='#0A1D2B', hover_color='#123A50', border_color='#286D91', command=self.minimize, **common)
        self.maximize_button = SoftButton(self, image=self._control_images['maximize'],
            fg_color='#0A211F', hover_color='#12443B', border_color='#197D70', command=self.toggle_maximize, **common)
        self.close_button = SoftButton(self, image=self._control_images['close'],
            fg_color='#201520', hover_color='#4B2133', border_color='#A3415B', command=self.close, **common)
        for index, button in enumerate((self.minimize_button, self.maximize_button, self.close_button)):
            button.grid(row=0, column=index + 2, padx=(0, RIGHT_INSET if index == 2 else BUTTON_GAP),
                        pady=(BAR_HEIGHT - BUTTON_HEIGHT) // 2)
        for widget in (self, self.surface, self.caption, self.icon_label):
            widget.bind('<ButtonPress-1>', self._drag, add='+')
            widget.bind('<Double-Button-1>', lambda event: self.toggle_maximize(), add='+')
        master.bind('<Map>', self._mapped, add='+')
        master.bind('<Configure>', self._configured, add='+')
        self._schedule_native_style()
        self._animate_logo()

    def _schedule_redraw(self, event=None):
        if not self._closed and self._redraw_job is None:
            self._redraw_job = self.after(25, self._redraw_surface)

    def _redraw_surface(self):
        self._redraw_job = None
        if self._closed:
            return
        width, height = self.surface.winfo_width(), self.surface.winfo_height()
        if width < 2 or height < 2:
            return
        scale = self._apply_widget_scaling(1)
        key = (width, height, scale)
        if key != self._surface_size:
            self._surface_size = key
            self._surface_image = ImageTk.PhotoImage(render_surface(width, height, scale), master=self.surface)
            self.surface.itemconfigure(self._surface_item, image=self._surface_image)

    def _animate_logo(self):
        self._glow_job = None
        if self._closed or not self._logo_frames:
            return
        visible = self.winfo_ismapped() and self.window.state() != 'iconic'
        if visible:
            self._glow_step = (self._glow_step + 1) % len(self._logo_frames)
            self.icon_label.configure(image=self._logo_frames[self._glow_step])
        self._glow_job = self.after(90 if visible else 400, self._animate_logo)

    @property
    def is_maximized(self):
        try:
            return self.window.state() == 'zoomed'
        except Exception:
            return False

    def _configured(self, event):
        if event.widget is self.window and not self._closed:
            zoomed = self.is_maximized
            if zoomed != self._last_zoomed:
                self._last_zoomed = zoomed
                self.maximize_button.configure(image=self._control_images['restore' if zoomed else 'maximize'])
            self._schedule_workarea()

    def _mapped(self, event):
        if event.widget is self.window and not self._closed:
            self._schedule_native_style()

    def _schedule_native_style(self):
        if self._native_job is None and not self._closed:
            self._native_job = self.after_idle(self._apply_native_style)

    def prepare(self):
        if self._native_job is not None:
            self.after_cancel(self._native_job)
            self._native_job = None
        self._apply_native_style()

    def _schedule_workarea(self):
        if not self._closed and self.is_maximized and self._workarea_job is None:
            self._workarea_job = self.after_idle(self._fit_native_workarea)

    def _fit_native_workarea(self):
        self._workarea_job = None
        if self._closed or not self.is_maximized or not self._hwnd or sys.platform != 'win32':
            return
        user = ctypes.WinDLL('user32', use_last_error=True)
        user.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user.MonitorFromWindow.restype = wintypes.HANDLE
        user.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MonitorInfo)]
        user.GetMonitorInfoW.restype = wintypes.BOOL
        user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user.GetWindowRect.restype = wintypes.BOOL
        user.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user.GetClientRect.restype = wintypes.BOOL
        user.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        user.ClientToScreen.restype = wintypes.BOOL
        user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user.SetWindowPos.restype = wintypes.BOOL
        monitor = user.MonitorFromWindow(self._hwnd, 2)
        details = _MonitorInfo(cbSize=ctypes.sizeof(_MonitorInfo))
        current = wintypes.RECT()
        client = wintypes.RECT()
        origin = wintypes.POINT()
        if not (monitor and user.GetMonitorInfoW(monitor, ctypes.byref(details))
                and user.GetWindowRect(self._hwnd, ctypes.byref(current))
                and user.GetClientRect(self._hwnd, ctypes.byref(client))
                and user.ClientToScreen(self._hwnd, ctypes.byref(origin))):
            return
        client_screen = wintypes.RECT(origin.x, origin.y,
            origin.x + client.right - client.left, origin.y + client.bottom - client.top)
        left, top, right, bottom = _maximized_outer_bounds(current, client_screen, details.rcWork)
        if (current.left, current.top, current.right, current.bottom) != (left, top, right, bottom):
            # Do not subclass Tk's native window procedure: clamp after its own
            # maximize processing, retaining the native maximized/restore state.
            # Fitting the outer window to rcWork leaves the invisible resize
            # frame INSIDE the monitor, exposing the desktop around the client.
            user.SetWindowPos(self._hwnd, None, left, top, right - left, bottom - top, 0x0004 | 0x0010)

    def _apply_native_style(self):
        self._native_job = None
        if self._closed or sys.platform != 'win32':
            return
        from ctypes import wintypes
        user = ctypes.WinDLL('user32', use_last_error=True)
        user.GetParent.argtypes = [wintypes.HWND]
        user.GetParent.restype = wintypes.HWND
        self._hwnd = user.GetParent(self.window.winfo_id())
        get_style = user.GetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p) == 8 else user.GetWindowLongW
        set_style = user.SetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p) == 8 else user.SetWindowLongW
        get_style.argtypes, get_style.restype = [wintypes.HWND, ctypes.c_int], ctypes.c_ssize_t
        set_style.argtypes, set_style.restype = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t], ctypes.c_ssize_t
        style = get_style(self._hwnd, -16)
        # Keep native resize handles, system menu, taskbar, Alt+F4 and min/max.
        desired = (style & ~0x00C00000) | 0x00040000 | 0x00080000 | 0x00020000 | 0x00010000
        if desired != style:
            set_style(self._hwnd, -16, desired)
            user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                         ctypes.c_int, ctypes.c_int, wintypes.UINT]
            user.SetWindowPos(self._hwnd, None, 0, 0, 0, 0, 0x0020 | 0x0001 | 0x0002 | 0x0004 | 0x0010)
        try:
            value = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(self._hwnd), 20,
                ctypes.byref(value), ctypes.sizeof(value))
        except (AttributeError, OSError):
            pass
        self._schedule_workarea()

    def _drag(self, event):
        if self._closed:
            return
        if sys.platform == 'win32' and self._hwnd:
            from ctypes import wintypes
            user = ctypes.windll.user32
            user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user.PostMessageW.restype = wintypes.BOOL
            user.ReleaseCapture()
            # Return to Tk before Windows enters its native move loop.
            point = ((int(event.y_root) & 0xFFFF) << 16) | (int(event.x_root) & 0xFFFF)
            user.PostMessageW(self._hwnd, 0x00A1, 2, point)  # native title-bar drag / Snap

    def minimize(self):
        if not self._closed:
            self.window.iconify()

    def toggle_maximize(self):
        if not self._closed:
            self.window.state('normal' if self.is_maximized else 'zoomed')
            self._schedule_native_style()

    def close(self):
        self._on_close()

    def stop(self):
        self._closed = True
        for name in ('_native_job', '_workarea_job', '_redraw_job', '_glow_job'):
            job = getattr(self, name)
            if job is not None:
                self.after_cancel(job)
                setattr(self, name, None)
        for button in (self.minimize_button, self.maximize_button, self.close_button):
            button.stop_animation()

    def destroy(self):
        self.stop()
        super().destroy()
