"""Native three-stage setup frontend. Installation is delegated to callbacks."""
import argparse
import ctypes
from ctypes import wintypes
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import tkinter as tk
from tkinter import filedialog
from types import SimpleNamespace

import customtkinter as ctk
from PIL import ImageTk

from .art import ACCENT, ACCENT_TEXT, ON_ACCENT, BG, BORDER, INPUT, HOVER, MUTED, PANEL, TEXT, asset_path, icon, original_logo, sidebar_background
from .engine.protocol import APP_VERSION


FONT = 'Segoe UI'
_FONT_ATTEMPTED = False


def _load_private_font():
    global FONT, _FONT_ATTEMPTED
    if _FONT_ATTEMPTED:
        return FONT
    _FONT_ATTEMPTED = True
    if sys.platform == 'win32':
        try:
            gdi = ctypes.WinDLL('gdi32', use_last_error=True)
            gdi.AddFontResourceExW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
            gdi.AddFontResourceExW.restype = ctypes.c_int
            if sum(gdi.AddFontResourceExW(str(path), 0x10, None)
                   for path in asset_path('fonts').glob('*.ttf')) > 0:
                FONT = 'Manrope'
        except (AttributeError, OSError):
            pass
    return FONT


class _MonitorInfo(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('monitor', wintypes.RECT),
                ('work', wintypes.RECT), ('flags', wintypes.DWORD)]


class _Button(ctk.CTkButton):
    def _clicked(self, event=None):
        # A callback can destroy the installer; do not leave a CTk click timer.
        if self._state == 'normal' and self._command is not None:
            self._command()


def _progress_step_states(stage):
    """States in reference order: files, configuration, shortcuts.

    Inno performs shortcuts before configuration. Preparing, cancellation and
    rollback do not prove that any of these installation operations completed.
    """
    return {
        'copying': ('active', 'pending', 'pending'),
        'shortcuts': ('complete', 'pending', 'active'),
        'configuring': ('complete', 'active', 'complete'),
        'finalizing': ('complete', 'complete', 'complete'),
        'completed': ('complete', 'complete', 'complete'),
    }.get(str(stage).strip().casefold(), ('pending', 'pending', 'pending'))


def _centered_position(work_area, size):
    """Return physical screen coordinates, including negative monitor origins."""
    left, top, width, height = work_area
    window_width, window_height = size
    return (left + max(0, (width - window_width) // 2),
            top + max(0, (height - window_height) // 2))


def _dragged_position(anchor, pointer):
    """Move in physical pixels; dragging never computes a new window size."""
    pointer_x, pointer_y, left, top = anchor
    return (int(left + pointer[0] - pointer_x), int(top + pointer[1] - pointer_y))


class InstallerWindow(ctk.CTk):
    """Callbacks run on the Tk thread; the controller marshals worker events.

    on_install(path, desktop), on_cancel(), on_finish(open_app), on_browse().
    The optional browse callback returns a new path, or None to keep the path.
    Percentages accepted by show_progress are real values from 0 through 100.
    """
    WIDTH, HEIGHT = 1000, 720

    def __init__(self, default_path, *, on_install=None, on_cancel=None,
                 on_finish=None, on_browse=None, version=None):
        version = version or '.'.join(APP_VERSION.split('.')[:2])
        _load_private_font()
        ctk.set_appearance_mode('light')
        super().__init__(fg_color=BG)
        self.withdraw()
        self.version = version
        self._on_install, self._on_cancel = on_install, on_cancel
        self._on_finish, self._on_browse = on_finish, on_browse
        self._destroyed = False
        self._busy = False
        self.current_step = None
        self._sidebar_size = None
        self._log_path = None
        self._photos = {}
        self._hwnd = None
        self._drag_anchor = None
        self.title(f'Instalar MusicFull Bot {version}')
        self.resizable(False, False)
        self.protocol('WM_DELETE_WINDOW', self._cancel_requested)
        if asset_path('musicfull.ico').is_file():
            self.iconbitmap(str(asset_path('musicfull.ico')))
        work = self._work_area()
        requested = ctk.ScalingTracker.widget_scaling
        dpi = max(.5, ctk.ScalingTracker.get_widget_scaling(self) / requested)
        fit = min(1.0, (work[2] - 36) / (self.WIDTH * dpi * requested),
                  (work[3] - 36) / (self.HEIGHT * dpi * requested))
        self.requested_widget_scale = requested
        self.effective_widget_scale = requested * max(.35, fit)
        ctk.set_widget_scaling(self.effective_widget_scale)
        ctk.set_window_scaling(self.effective_widget_scale)
        self.geometry(f'{self.WIDTH}x{self.HEIGHT}')
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._build_header()
        self.content = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        self.content.grid(row=1, column=0, sticky='nsew')
        self.content.grid_rowconfigure(0, weight=1)
        self.content.grid_columnconfigure(0, weight=36, uniform='installer')
        self.content.grid_columnconfigure(1, weight=64, uniform='installer')
        self.sidebar = tk.Canvas(self.content, bg=BG, bd=0, highlightthickness=0, width=1)
        self.sidebar.grid(row=0, column=0, sticky='nsew')
        self.sidebar.bind('<Configure>', self._draw_sidebar)
        self.right = ctk.CTkFrame(self.content, fg_color='#FFFFFF', corner_radius=0,
                                  border_width=0)
        self.right.grid(row=0, column=1, sticky='nsew')
        self.right.grid_columnconfigure(0, weight=1)
        self.right.grid_rowconfigure(0, weight=1)
        self.pages = {}
        for name in ('welcome', 'progress', 'done'):
            page = ctk.CTkScrollableFrame(self.right, fg_color='transparent', corner_radius=0,
                                         scrollbar_button_color='#88BA4D', scrollbar_button_hover_color='#5D9630',
                                         border_width=0)
            self.pages[name] = page
        self.destination = ctk.StringVar(value=str(default_path))
        self.desktop_shortcut = ctk.BooleanVar(value=True)
        self.open_app = ctk.BooleanVar(value=True)
        self._build_welcome()
        self._build_progress()
        self._build_done()
        self._build_footer()
        self.show_welcome()
        # Finish CTk initialization while hidden; its first mainloop must not
        # re-enter title-bar initialization after the controller has started.
        self.update()
        self._apply_native_chrome()
        # Changing native frame styles changes the client rectangle. Reapply the
        # intended client dimensions before positioning or revealing the window.
        self.geometry(f'{self.WIDTH}x{self.HEIGHT}')
        self.update_idletasks()
        self.deiconify()
        self._center_window(work)

    def _center_window(self, work_area):
        x, y = _centered_position(work_area, (self.winfo_width(), self.winfo_height()))
        if sys.platform == 'win32' and self._hwnd:
            user = ctypes.WinDLL('user32', use_last_error=True)
            user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                         ctypes.c_int, ctypes.c_int, wintypes.UINT]
            user.SetWindowPos.restype = wintypes.BOOL
            # The root is already mapped. Tk geometry treats a minus sign as a
            # right/bottom offset, whereas Win32 accepts absolute negatives.
            if not user.SetWindowPos(self._hwnd, None, x, y, 0, 0, 0x0015):
                raise ctypes.WinError(ctypes.get_last_error())
        else:
            # Portable fallback; keep the signed Tk geometry syntactically valid.
            self.geometry(f'{x:+d}{y:+d}')

    def _work_area(self):
        if sys.platform == 'win32':
            try:
                user = ctypes.WinDLL('user32', use_last_error=True)
                user.GetParent.argtypes, user.GetParent.restype = [wintypes.HWND], wintypes.HWND
                user.MonitorFromWindow.argtypes, user.MonitorFromWindow.restype = [wintypes.HWND, wintypes.DWORD], wintypes.HANDLE
                user.GetMonitorInfoW.argtypes, user.GetMonitorInfoW.restype = [wintypes.HANDLE, ctypes.POINTER(_MonitorInfo)], wintypes.BOOL
                self._hwnd = user.GetParent(self.winfo_id())
                info = _MonitorInfo(size=ctypes.sizeof(_MonitorInfo))
                if user.GetMonitorInfoW(user.MonitorFromWindow(self._hwnd, 2), ctypes.byref(info)):
                    rect = info.work
                    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top
            except (AttributeError, OSError, ValueError):
                pass
        return 0, 0, self.winfo_screenwidth(), self.winfo_screenheight()

    def _apply_native_chrome(self):
        if sys.platform != 'win32' or not self._hwnd:
            return
        user = ctypes.WinDLL('user32', use_last_error=True)
        get_style = user.GetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p) == 8 else user.GetWindowLongW
        set_style = user.SetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p) == 8 else user.SetWindowLongW
        get_style.argtypes, get_style.restype = [wintypes.HWND, ctypes.c_int], ctypes.c_ssize_t
        set_style.argtypes, set_style.restype = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t], ctypes.c_ssize_t
        set_style(self._hwnd, -16, (get_style(self._hwnd, -16) & ~0x00C50000) | 0x00080000)
        user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user.SetWindowPos(self._hwnd, None, 0, 0, 0, 0, 0x0037)
        try:
            dwm = ctypes.WinDLL('dwmapi')
            dwm.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
            for attribute, value in ((20, 0), (33, 2), (34, 0x00D4E6DC)):
                native = ctypes.c_int(value)
                dwm.DwmSetWindowAttribute(self._hwnd, attribute, ctypes.byref(native), ctypes.sizeof(native))
        except (AttributeError, OSError):
            pass

    def _build_header(self):
        self.header = ctk.CTkFrame(self, fg_color='#FFFFFF', corner_radius=0, height=48)
        self.header.grid(row=0, column=0, sticky='ew')
        self.header.grid_columnconfigure(1, weight=1)
        self.header.grid_propagate(False)
        self._photos['header'] = ctk.CTkImage(original_logo(64), size=(25, 25))
        logo = ctk.CTkLabel(self.header, text='', image=self._photos['header'], width=25)
        logo.grid(row=0, column=0, padx=(20, 12), pady=7)
        caption = ctk.CTkLabel(self.header, text=f'Instalar MusicFull Bot {self.version}',
                              font=(FONT, 13, 'bold'), anchor='w', text_color=TEXT)
        caption.grid(row=0, column=1, sticky='ew')
        self.close_button = _Button(self.header, text='×', width=40, height=32, font=(FONT, 24),
                                     fg_color='transparent', hover_color='#F9EDEC', text_color=TEXT,
                                     border_width=0, command=self._cancel_requested)
        self.close_button.grid(row=0, column=2, padx=(8, 10))
        ctk.CTkFrame(self, height=1, fg_color=BORDER, corner_radius=0).grid(row=0, column=0, sticky='sew')
        for widget in (self.header, logo, caption):
            widget.bind('<ButtonPress-1>', self._drag, add='+')
            widget.bind('<B1-Motion>', self._drag_motion, add='+')
            widget.bind('<ButtonRelease-1>', self._drag_end, add='+')
            widget.bind('<Double-Button-1>', lambda event: 'break', add='+')

    def _drag(self, event):
        if self._destroyed:
            return
        left, top = self.winfo_rootx(), self.winfo_rooty()
        if sys.platform == 'win32' and self._hwnd:
            user = ctypes.WinDLL('user32', use_last_error=True)
            user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            user.GetWindowRect.restype = wintypes.BOOL
            rect = wintypes.RECT()
            if user.GetWindowRect(self._hwnd, ctypes.byref(rect)):
                left, top = rect.left, rect.top
        self._drag_anchor = (event.x_root, event.y_root, left, top)

    def _drag_motion(self, event):
        if self._destroyed or self._drag_anchor is None:
            return
        x, y = _dragged_position(self._drag_anchor, (event.x_root, event.y_root))
        if sys.platform == 'win32' and self._hwnd:
            user = ctypes.WinDLL('user32', use_last_error=True)
            user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                         ctypes.c_int, ctypes.c_int, wintypes.UINT]
            user.SetWindowPos.restype = wintypes.BOOL
            # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE. Do not enter the
            # system move/size loop, which may Aero Snap a borderless window.
            if not user.SetWindowPos(self._hwnd, None, x, y, 0, 0, 0x0015):
                raise ctypes.WinError(ctypes.get_last_error())
        else:
            self.geometry(f'{x:+d}{y:+d}')

    def _drag_end(self, event=None):
        self._drag_anchor = None

    def _draw_sidebar(self, event=None):
        width, height = self.sidebar.winfo_width(), self.sidebar.winfo_height()
        if width < 2 or height < 2 or self._sidebar_size == (width, height):
            return
        self._sidebar_size = width, height
        scale = ctk.ScalingTracker.get_widget_scaling(self)
        self._sidebar_background = ImageTk.PhotoImage(sidebar_background(width, height), master=self.sidebar)
        self._sidebar_logo = ImageTk.PhotoImage(original_logo(round(172 * scale)), master=self.sidebar)
        canvas = self.sidebar
        canvas.delete('all')
        canvas.create_image(0, 0, anchor='nw', image=self._sidebar_background)
        center = width / 2
        logo_y = height * .28
        canvas.create_image(center, logo_y, image=self._sidebar_logo)
        name_y = logo_y + 120 * scale
        canvas.create_text(center, name_y, text='MusicFull', fill=TEXT, font=(FONT, -round(37*scale), 'bold'))
        canvas.create_text(center, name_y + 57*scale, text=f'Bot {self.version}', fill=ACCENT_TEXT, font=(FONT, -round(32*scale), 'bold'))
        canvas.create_line(center-25*scale, name_y+110*scale, center+25*scale, name_y+110*scale,
                           fill=ACCENT, width=max(1,round(2*scale)))
        canvas.create_text(center, name_y+143*scale, text='Seu estúdio automático', fill='#5C6C55',
                           font=(FONT, -round(14*scale), 'italic'))
        self._draw_step_chips()
        canvas.create_line(width-1, 0, width-1, height, fill=BORDER)

    def _draw_step_chips(self):
        if self.sidebar.winfo_width() < 2:
            return
        self.sidebar.delete('setup-step')
        scale = ctk.ScalingTracker.get_widget_scaling(self)
        chip_width, gap, chip_height = 88*scale, 8*scale, 27*scale
        start = (self.sidebar.winfo_width() - 3*chip_width - 2*gap) / 2
        y = self.sidebar.winfo_height() - 49*scale
        for index, (step, title) in enumerate((('welcome', '01  Preparar'),
                                                ('progress', '02  Instalar'), ('done', '03  Pronto'))):
            x = start + index*(chip_width+gap)
            radius = 7*scale
            points = (x+radius,y,x+chip_width-radius,y,x+chip_width,y,x+chip_width,y+radius,
                      x+chip_width,y+chip_height-radius,x+chip_width,y+chip_height,
                      x+chip_width-radius,y+chip_height,x+radius,y+chip_height,x,y+chip_height,
                      x,y+chip_height-radius,x,y+radius,x,y)
            selected = step == self.current_step
            self.sidebar.create_polygon(points, smooth=True, splinesteps=18,
                fill=ACCENT if selected else PANEL, outline='#A6DC55' if selected else BORDER,
                width=1, tags='setup-step')
            self.sidebar.create_text(x+chip_width/2,y+chip_height/2,text=title,
                fill=ON_ACCENT if selected else MUTED,font=(FONT,-round(9*scale),'bold' if selected else 'normal'),
                tags='setup-step')

    def _label(self, master, text, size=13, color=TEXT, bold=False, **kwargs):
        return ctk.CTkLabel(master, text=text, text_color=color, font=(FONT, size, 'bold' if bold else 'normal'), **kwargs)

    def _image(self, name, size):
        key = name, size
        if key not in self._photos:
            self._photos[key] = ctk.CTkImage(icon(name, size*2), size=(size, size))
        return self._photos[key]

    def _checkbox(self, parent, text, variable):
        return ctk.CTkCheckBox(parent, text=text, variable=variable, font=(FONT, 12), text_color=TEXT,
                              fg_color=ACCENT, hover_color='#A8ED33', checkmark_color='#203217',
                              border_color='#6A875A', border_width=2, checkbox_width=20, checkbox_height=20)

    def _build_welcome(self):
        page = self.pages['welcome']
        self._label(page, 'BEM-VINDO', 12, ACCENT_TEXT, True, anchor='w').pack(fill='x', padx=38, pady=(28, 5))
        self._label(page, 'Sua próxima criação\ncomeça aqui.', 31, bold=True, justify='left', anchor='w').pack(fill='x', padx=38, pady=(0, 5))
        self._label(page, 'Instale o MusicFull Bot e prepare seu estúdio.', 14, MUTED,
                     anchor='w', wraplength=500, justify='left').pack(fill='x', padx=38, pady=(0, 16))
        self.error_panel = ctk.CTkFrame(page, fg_color='#FFF3F1', border_color='#C6827C', border_width=1, corner_radius=10)
        self.error_text = self._label(self.error_panel, '', 11, '#9E3531', wraplength=460, justify='left', anchor='w')
        self.error_text.pack(fill='x', padx=12, pady=10)
        self.open_log_button = _Button(self.error_panel, text='Abrir log', height=28, width=95,
                                       command=self._open_log, fg_color='#F9E6E2', hover_color='#F3D5CF',
                                       font=(FONT, 11), text_color=TEXT)
        self.feature_group = ctk.CTkFrame(page, fg_color='transparent')
        self.feature_group.pack(fill='x', padx=38)
        for name, text in (('music', 'Geração automática'), ('sliders', 'Prompts por estilo'), ('download', 'Downloads organizados')):
            row = ctk.CTkFrame(self.feature_group, fg_color='transparent', height=40)
            row.pack(fill='x', pady=4)
            badge = ctk.CTkFrame(row, width=38, height=38, fg_color=PANEL, border_width=1, border_color='#DCE6D4', corner_radius=10)
            badge.pack(side='left')
            badge.pack_propagate(False)
            ctk.CTkLabel(badge, text='', image=self._image(name, 22)).pack(expand=True)
            self._label(row, text, 15).pack(side='left', padx=17)
        ctk.CTkFrame(page, height=1, fg_color=BORDER, corner_radius=0).pack(fill='x', padx=38, pady=(16, 10))
        self._label(page, 'Pasta de instalação', 12, bold=True, anchor='w',
                     image=self._image('folder', 18), compound='left', padx=4).pack(fill='x', padx=38)
        destination_row = ctk.CTkFrame(page, fg_color='transparent')
        destination_row.pack(fill='x', padx=38, pady=(6, 13))
        self.path_entry = ctk.CTkEntry(destination_row, textvariable=self.destination, font=(FONT, 12),
                                      fg_color='#FCFDFA', border_color='#A8BC98', border_width=1,
                                      text_color=TEXT, corner_radius=10, height=36)
        self.path_entry.pack(side='left', fill='x', expand=True, padx=(0, 10))
        self.browse_button = _Button(destination_row, text='Alterar', command=self._browse, width=94, height=36,
                                       fg_color=PANEL, hover_color='#F0F7E8', border_color='#A8BC98', border_width=1,
                                       corner_radius=10, font=(FONT, 12), text_color=TEXT)
        self.browse_button.pack(side='right')
        self.desktop_checkbox = self._checkbox(page, 'Criar atalho na área de trabalho', self.desktop_shortcut)
        self.desktop_checkbox.pack(anchor='w', padx=39, pady=(0, 20))

    def _build_progress(self):
        page = self.pages['progress']
        self._label(page, 'Preparando seu estúdio', 27, bold=True, anchor='w').pack(fill='x', padx=38, pady=(65, 18))
        self._label(page, 'Instalando o MusicFull Bot', 14, anchor='w').pack(fill='x', padx=38, pady=(0, 14))
        row = ctk.CTkFrame(page, fg_color='transparent')
        row.pack(fill='x', padx=38)
        self.progress_bar = ctk.CTkProgressBar(row, height=17, fg_color='#E9F0E1', progress_color=ACCENT,
                                              border_color='#9DBB7A', border_width=1, corner_radius=9)
        self.progress_bar.set(0)
        self.progress_bar.pack(side='left', fill='x', expand=True, padx=(0, 13))
        self.progress_percent = self._label(row, '—', 14, bold=True, width=45)
        self.progress_percent.pack(side='right')
        self.progress_message = self._label(page, '', 11, MUTED, anchor='w', wraplength=480, justify='left')
        self.progress_message.pack(fill='x', padx=38, pady=(9, 20))
        self.progress_steps = []
        for text in ('Arquivos copiados', 'Configurando o aplicativo', 'Criando atalhos'):
            row = ctk.CTkFrame(page, fg_color='transparent')
            row.pack(fill='x', padx=38, pady=7)
            state = self._label(row, '○', 24, '#66745F', width=25, height=28)
            state.pack(side='left', padx=(0, 13))
            label = self._label(row, text, 12, MUTED, anchor='w')
            label.pack(side='left')
            self.progress_steps.append((state, label))

    def _build_done(self):
        page = self.pages['done']
        self.done_icon = ctk.CTkLabel(page, text='', image=self._image('check', 68), height=78)
        self.done_icon.pack(pady=(77, 7))
        self._label(page, 'Tudo pronto!', 34, bold=True).pack(pady=(0, 3))
        self._label(page, 'O MusicFull Bot foi instalado.', 16, MUTED).pack(pady=(0, 25))
        self.open_checkbox = self._checkbox(page, 'Abrir o MusicFull Bot', self.open_app)
        self.open_checkbox.pack(pady=(0, 29))
        self.finish_button = _Button(page, text='Concluir', command=self._finish_requested, width=245, height=44,
                                      fg_color=ACCENT, hover_color='#A8ED33', text_color='#203217',
                                      font=(FONT, 15, 'bold'), corner_radius=11)
        self.finish_button.pack(pady=(0, 35))

    def _build_footer(self):
        self.footer = ctk.CTkFrame(self, fg_color='#FFFFFF', corner_radius=0, height=77)
        self.footer.grid(row=2, column=0, sticky='ew')
        self.footer.grid_propagate(False)
        self.footer.grid_columnconfigure(0, weight=1)
        self.footer.grid_rowconfigure(0, weight=1)
        self._label(self.footer, f'Versão {self.version}', 11, MUTED, anchor='w').grid(row=0, column=0, sticky='w', padx=30)
        self.cancel_button = _Button(self.footer, text='Cancelar', command=self._cancel_requested, width=135, height=42,
                                      fg_color='transparent', hover_color='#F0F7E8', border_width=1,
                                      border_color='#A8BC98', text_color=TEXT, corner_radius=11, font=(FONT, 13, 'bold'))
        self.install_button = _Button(self.footer, text='Instalar agora  →', command=self._install_requested, width=210, height=44,
                                       fg_color=ACCENT, hover_color='#A8ED33', text_color='#203217',
                                       corner_radius=11, font=(FONT, 14, 'bold'))
        self.cancel_button.grid(row=0, column=1, padx=(0, 16))
        self.install_button.grid(row=0, column=2, padx=(0, 25))
        ctk.CTkFrame(self.footer, fg_color=BORDER, corner_radius=0, height=1).grid(row=0, column=0, columnspan=3, sticky='new')

    def _show_page(self, name):
        if self.current_step != name:
            if self.current_step is not None:
                self.pages[self.current_step].grid_remove()
            self.pages[name].grid(row=0, column=0, sticky='nsew')
            self.current_step = name
            self._draw_step_chips()
        if name == 'welcome':
            self.cancel_button.grid(row=0, column=1, padx=(0, 16))
            self.install_button.grid(row=0, column=2, padx=(0, 25))
        elif name == 'progress':
            self.install_button.grid_remove()
            self.cancel_button.grid(row=0, column=2, padx=(0, 25))
        else:
            self.install_button.grid_remove()
            self.cancel_button.grid_remove()

    def show_welcome(self):
        self.progress_bar.stop()
        self.set_busy(False)
        self._show_page('welcome')

    def set_install_path(self, path):
        self.destination.set(str(path))

    def set_busy(self, busy):
        self._busy = bool(busy)
        state = 'disabled' if busy else 'normal'
        for widget in (self.path_entry, self.browse_button, self.desktop_checkbox, self.install_button):
            widget.configure(state=state)

    def show_progress(self, percent, stage='', message=''):
        self.set_busy(True)
        self._show_page('progress')
        self.error_panel.pack_forget()
        if percent is None:
            self.progress_bar.configure(mode='indeterminate')
            self.progress_bar.start()
            self.progress_percent.configure(text='—')
        else:
            value = float(percent)
            if not math.isfinite(value):
                raise ValueError('Percentual inválido para a instalação.')
            self.progress_bar.stop()
            self.progress_bar.configure(mode='determinate')
            self.progress_bar.set(max(0, min(100, value)) / 100)
            self.progress_percent.configure(text=f'{max(0, min(100, value)):.0f}%')
        self.progress_message.configure(text=message or stage)
        for state, (symbol, label) in zip(_progress_step_states(stage), self.progress_steps):
            symbol.configure(text={'complete': '✓', 'active': '◌', 'pending': '○'}[state],
                             text_color=ACCENT_TEXT if state != 'pending' else '#66745F')
            label.configure(text_color=TEXT if state != 'pending' else MUTED)

    def show_success(self):
        self.progress_bar.stop()
        self.set_busy(False)
        self._show_page('done')

    def show_error(self, message, log_path=None):
        self._show_notice('A instalação não foi concluída.\n' + str(message), log_path, error=True)

    def show_cancelled(self, message='A instalação foi cancelada.', log_path=None):
        """Return to the editable welcome screen after a confirmed cancellation."""
        self._show_notice(str(message), log_path, error=False)

    def _show_notice(self, message, log_path=None, *, error=False):
        self.show_welcome()
        self._log_path = Path(log_path) if log_path else None
        self.error_panel.configure(fg_color='#FFF3F1' if error else PANEL,
                                   border_color='#C6827C' if error else BORDER)
        self.error_text.configure(text=message, text_color='#9E3531' if error else TEXT)
        self.open_log_button.configure(fg_color='#F9E6E2' if error else '#F0F7E8',
                                       hover_color='#F3D5CF' if error else '#E3F0D6')
        self.error_panel.pack(fill='x', padx=38, pady=(0, 12), before=self.feature_group)
        self.open_log_button.pack(anchor='w', padx=12, pady=(0, 10)) if self._log_path else self.open_log_button.pack_forget()

    def _browse(self):
        path = self._on_browse() if self._on_browse else filedialog.askdirectory(
            parent=self, title='Pasta de instalação', initialdir=self.destination.get(), mustexist=False)
        if path:
            self.set_install_path(path)

    def _install_requested(self):
        if self._busy:
            return
        path, desktop = self.destination.get(), bool(self.desktop_shortcut.get())
        self.show_progress(None, 'checking', 'Preparando a instalação…')
        if self._on_install:
            self._on_install(path, desktop)

    def _cancel_requested(self):
        if self._on_cancel:
            self._on_cancel()
        else:
            self.destroy()

    def _finish_requested(self):
        if self._on_finish:
            self._on_finish(bool(self.open_app.get()))
        else:
            self.destroy()

    def _open_log(self):
        if self._log_path and self._log_path.is_file() and sys.platform == 'win32':
            os.startfile(self._log_path)

    def destroy(self):
        if self._destroyed:
            return
        self._destroyed = True
        self._drag_anchor = None
        if hasattr(self, 'progress_bar'):
            self.progress_bar.stop()
        super().destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scale', type=float, default=1.0)
    parser.add_argument('--preview', choices=('welcome', 'progress', 'done'), default='welcome')
    parser.add_argument('--self-test-report', type=Path)
    args = parser.parse_args()
    ctk.set_widget_scaling(args.scale)
    ctk.set_window_scaling(args.scale)
    calls = []
    with tempfile.TemporaryDirectory(prefix='musicfull-installer-ui-') as temporary:
        window = InstallerWindow(Path(temporary) / 'Programs/MusicFull Bot',
            on_install=lambda path, desktop: calls.append(('install', path, desktop)),
            on_cancel=lambda: calls.append(('cancel',)), on_finish=lambda opened: calls.append(('finish', opened)),
            on_browse=lambda: str(Path(temporary) / 'Chosen/MusicFull Bot'))
        errors = []
        window.report_callback_exception = lambda *error: errors.append(repr(error))
        if not args.self_test_report:
            if args.preview == 'progress':
                window.show_progress(68, 'configuring', 'Configurando o aplicativo')
            elif args.preview == 'done':
                window.show_success()
            window._on_cancel = window.destroy
            window._on_finish = lambda _: window.destroy()
            window.mainloop()
            return
        # QA only: let CTk's initial DPI/min-max callbacks finish before measuring.
        window.after(1200, window.quit)
        window.mainloop()
        sizes = []
        layouts = {}
        try:
            before_drag = (window.winfo_width(), window.winfo_height())
            drag_checks = []
            for delta_x, delta_y in ((48, 24), (-48, -24), (12, -20)):
                pointer = (window.winfo_rootx()+80, window.winfo_rooty()+20)
                window._drag(SimpleNamespace(x_root=pointer[0], y_root=pointer[1]))
                window._drag_motion(SimpleNamespace(x_root=pointer[0]+delta_x, y_root=pointer[1]+delta_y))
                window.update_idletasks()
                assert (window.winfo_width(), window.winfo_height()) == before_drag, 'Arrastar alterou o tamanho do instalador.'
                window._drag_end()
                assert window._drag_anchor is None
                drag_checks.append({'delta': [delta_x, delta_y], 'size': list(before_drag)})
            window._center_window(window._work_area())
            for state in ('welcome', 'progress', 'done'):
                if state == 'welcome':
                    window.show_welcome()
                elif state == 'progress':
                    window.show_progress(68, 'configuring', 'Configurando o aplicativo')
                    assert abs(window.progress_bar.get() - .68) < .001
                else:
                    window.show_success()
                window.update()
                sizes.append([window.winfo_width(), window.winfo_height()])
                assert window.current_step == state
                assert all(bool(page.grid_info()) == (name == state)
                           for name, page in window.pages.items())
                visible_controls = {'welcome': (window.path_entry, window.browse_button,
                                                window.desktop_checkbox, window.install_button),
                                    'progress': (window.progress_bar, window.cancel_button),
                                    'done': (window.open_checkbox, window.finish_button)}[state]
                controls = []
                for control in visible_controls:
                    bounds = [control.winfo_rootx() - window.winfo_rootx(),
                              control.winfo_rooty() - window.winfo_rooty(),
                              control.winfo_width(), control.winfo_height()]
                    assert control.winfo_ismapped(), (state, bounds)
                    assert bounds[0] >= 0 and bounds[1] >= 0, (state, bounds)
                    assert bounds[0] + bounds[2] <= window.winfo_width(), (state, bounds)
                    assert bounds[1] + bounds[3] <= window.winfo_height(), (state, bounds)
                    controls.append(bounds)
                layouts[state] = {'controls': controls,
                                  'sidebar_fraction': window.sidebar.winfo_width() / window.content.winfo_width()}
            assert sizes[0] == sizes[1] == sizes[2], sizes
            assert window.desktop_shortcut.get() and window.open_app.get()
            window.finish_button.invoke()
            assert calls[-1] == ('finish', True)
            window.open_app.set(False)
            window.finish_button.invoke()
            assert calls[-1] == ('finish', False)
            window.show_welcome()
            window.browse_button.invoke()
            assert 'Chosen' in window.destination.get()
            window.install_button.invoke()
            assert calls[-1][0] == 'install' and calls[-1][2] is True
            assert window.current_step == 'progress'
            window.show_error('Erro sintético local. Nenhuma instalação foi executada.')
            assert window.current_step == 'welcome'
            window.show_cancelled('Cancelamento sintético local. Nenhuma instalação foi executada.')
            assert window.current_step == 'welcome'
            assert 'não foi concluída' not in window.error_text.cget('text')
            window.cancel_button.invoke()
            assert calls[-1] == ('cancel',)
            assert not errors, errors
            result = {'success': True, 'requested_scale': args.scale,
                      'effective_scale': window.effective_widget_scale, 'sizes': sizes,
                      'work_area': window._work_area(), 'layouts': layouts,
                      'native_controls': True, 'real_installation': False,
                      'theme': 'white-neon', 'font_family': FONT,
                      'drag_size_preserved': True, 'drag_checks': drag_checks,
                      'callbacks_verified': True, 'callback_errors': errors,
                      'screenshots': 'Not captured by this self-test; use the computer-use tooling.'}
        finally:
            window.destroy()
        args.self_test_report.parent.mkdir(parents=True, exist_ok=True)
        args.self_test_report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
