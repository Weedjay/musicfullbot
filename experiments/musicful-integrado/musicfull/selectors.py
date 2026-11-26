"""Compact searchable selectors with a virtual, themed option list."""
import math
import sys
import ctypes
from ctypes import wintypes
import tkinter as tk
from tkinter import font as tkfont
import unicodedata

import customtkinter as ctk


_SURFACE = '#101E29'
_BORDER = '#2B4653'
_TEXT = '#EAF5F2'
_MUTED = '#91AAB8'
_MINT = '#54E7BF'
_HOVER = '#1A303C'
_SELECTED = '#143C35'


class _MonitorInfo(ctypes.Structure):
    """One native type: ctypes retains every POINTER target type globally."""
    _fields_ = [('size', wintypes.DWORD), ('monitor', wintypes.RECT),
                ('work', wintypes.RECT), ('flags', wintypes.DWORD)]


def _move_windows_toplevel(window, left, top, width, height):
    """Move Tk's native wrapper in absolute screen coordinates, including negatives."""
    import ctypes
    from ctypes import wintypes

    # Use our own function objects: other UI modules may also load user32.
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND,
                                    ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.SetWindowPos.restype = wintypes.BOOL
    # winfo_id identifies Tk's client child. GA_ROOT resolves the wrapper that
    # Windows positions as the top-level popup; moving the child would offset it
    # within that wrapper instead of positioning the popup on the other monitor.
    wrapper = user32.GetAncestor(window.winfo_id(), 2)  # GA_ROOT
    if not wrapper:
        return False
    return bool(user32.SetWindowPos(wrapper, None, left, top, width, height, 0x0014))


class _SearchEntry(ctk.CTkEntry):
    def event_generate(self, sequence, **kwargs):
        # Keep the normal Entry API available to keyboard checks and callers.
        return self._entry.event_generate(sequence, **kwargs)


class _QuietButton(ctk.CTkButton):
    def _clicked(self, event=None):
        # The popup may be destroyed by the command; leave no click timer behind.
        if self._state == 'normal' and self._command is not None:
            self._command()


class _VirtualOptionList(tk.Canvas):
    """Draw only visible rows while retaining a small Listbox-compatible API."""

    def __init__(self, master, *, row_height, font, subfont, scale, choose, committed):
        super().__init__(master, bg=_SURFACE, bd=0, highlightthickness=0,
                         takefocus=True, yscrollincrement=row_height)
        self._row_height = row_height
        self._row_font = tkfont.Font(root=self, font=font)
        self._sub_font = tkfont.Font(root=self, font=subfont)
        self._scale = scale
        self._choose = choose
        self._committed = committed
        self._items = []
        self._selected_index = None
        self._hover_index = None
        self._visible_rows = 0
        self._planned_height = 0
        self.bind('<Configure>', self._draw_rows)
        self.bind('<Motion>', self._hover_row)
        self.bind('<Leave>', self._leave)
        self.bind('<ButtonRelease-1>', self._click_row)
        self.bind('<MouseWheel>', self._wheel)
        self.bind('<Button-4>', lambda event: self._scroll(-1))
        self.bind('<Button-5>', lambda event: self._scroll(1))
        self.bind('<Up>', lambda event: self.move_selection(-1))
        self.bind('<Down>', lambda event: self.move_selection(1))
        self.bind('<Prior>', lambda event: self.move_selection(-8))
        self.bind('<Next>', lambda event: self.move_selection(8))
        self.bind('<Home>', lambda event: self.move_selection(-len(self._items)))
        self.bind('<End>', lambda event: self.move_selection(len(self._items)))

    def set_values(self, values, preferred=None):
        self._items = list(values)
        self._hover_index = None
        self._selected_index = self._items.index(preferred) if preferred in self._items else (0 if self._items else None)
        self.configure(scrollregion=(0, 0, 1, max(1, len(self._items) * self._row_height)))
        self.yview_moveto(0)
        if self._selected_index is not None and self.winfo_height() > 1:
            self.see(self._selected_index)
        self._draw_rows()

    def size(self):
        return len(self._items)

    def get(self, first, last=None):
        if isinstance(first, (tuple, list)):
            first = first[0]
        if first == 'end':
            first = len(self._items) - 1
        if last is None:
            return self._items[int(first)]
        last = len(self._items) - 1 if last == 'end' else int(last)
        return tuple(self._items[int(first):last + 1])

    def curselection(self):
        return () if self._selected_index is None else (self._selected_index,)

    def selection_clear(self, first=0, last='end'):
        self._selected_index = None
        self._draw_rows()

    def selection_set(self, index, last=None):
        if self._items:
            index = len(self._items) - 1 if index == 'end' else int(index)
            self._selected_index = max(0, min(len(self._items) - 1, index))
            self._draw_rows()

    select_set = selection_set

    def activate(self, index):
        self.selection_set(index)

    def see(self, index):
        if not self._items:
            return
        index = len(self._items) - 1 if index == 'end' else int(index)
        top = self.canvasy(0)
        viewport = max(1, self._planned_height, self.winfo_height())
        bottom = top + viewport
        row_top, row_bottom = index * self._row_height, (index + 1) * self._row_height
        extent = max(1, len(self._items) * self._row_height)
        if row_top < top:
            self.yview_moveto(row_top / extent)
        elif row_bottom > bottom:
            self.yview_moveto(max(0, row_bottom - viewport) / extent)
        self._draw_rows()

    def yview(self, *args):
        result = super().yview(*args)
        if args:
            self._draw_rows()
        return result

    def yview_moveto(self, fraction):
        result = super().yview_moveto(fraction)
        self._draw_rows()
        return result

    def yview_scroll(self, number, what):
        result = super().yview_scroll(number, what)
        self._draw_rows()
        return result

    def _scroll(self, rows):
        self.yview_scroll(rows, 'units')
        return 'break'

    def _wheel(self, event):
        return self._scroll(-int(event.delta / 120) or (-1 if event.delta > 0 else 1))

    def move_selection(self, amount):
        if self._items:
            current = self._selected_index if self._selected_index is not None else 0
            self._selected_index = max(0, min(len(self._items) - 1, current + amount))
            self.see(self._selected_index)
        return 'break'

    def _index_at(self, event):
        index = int(self.canvasy(event.y) // self._row_height)
        return index if 0 <= index < len(self._items) else None

    def _hover_row(self, event):
        index = self._index_at(event)
        if index != self._hover_index:
            self._hover_index = index
            self._draw_rows()

    def _leave(self, event):
        self._hover_index = None
        self._draw_rows()

    def _click_row(self, event):
        index = self._index_at(event)
        if index is not None:
            self._selected_index = index
            self._choose()
        return 'break'

    def _fit_text(self, text, font, width):
        if font.measure(text) <= width:
            return text
        low, high = 0, len(text)
        while low < high:
            middle = (low + high + 1) // 2
            if font.measure(text[:middle] + '…') <= width:
                low = middle
            else:
                high = middle - 1
        return text[:low].rstrip() + '…'

    def _rounded_row(self, left, top, right, bottom, color):
        radius = self._scale(9)
        points = (left + radius, top, right - radius, top, right, top,
                  right, top + radius, right, bottom - radius, right, bottom,
                  right - radius, bottom, left + radius, bottom, left, bottom,
                  left, bottom - radius, left, top + radius, left, top)
        self.create_polygon(points, smooth=True, splinesteps=18, fill=color, outline='', tags='rows')

    def _draw_rows(self, event=None):
        self.delete('rows')
        width, height = max(1, self.winfo_width()), max(1, self.winfo_height())
        if not self._items:
            self._visible_rows = 0
            self.create_text(width / 2, max(self._scale(30), height / 2 - self._scale(8)),
                             text='Nenhuma opção encontrada', font=self._row_font,
                             fill=_TEXT, tags='rows')
            self.create_text(width / 2, max(self._scale(52), height / 2 + self._scale(15)),
                             text='Experimente buscar outro nome.', font=self._sub_font,
                             fill=_MUTED, tags='rows')
            return
        first = max(0, int(self.canvasy(0) // self._row_height))
        last = min(len(self._items), first + math.ceil(height / self._row_height) + 1)
        self._visible_rows = last - first
        for index in range(first, last):
            value = self._items[index]
            top = index * self._row_height + self._scale(2)
            bottom = (index + 1) * self._row_height - self._scale(2)
            focused = index == self._selected_index
            checked = value == self._committed()
            if focused or checked or index == self._hover_index:
                color = _SELECTED if focused else ('#122C2B' if checked else _HOVER)
                self._rounded_row(self._scale(2), top, width - self._scale(3), bottom, color)
            left = self._scale(16)
            middle = (top + bottom) / 2
            # A small native waveform keeps rows visually tied to the music UI.
            for offset, bar_height in enumerate((7, 13, 9)):
                x = left + self._scale(offset * 4)
                self.create_line(x, middle - self._scale(bar_height / 2), x,
                                 middle + self._scale(bar_height / 2),
                                 fill=_MINT if checked else '#658491', width=self._scale(2), tags='rows')
            text_left = self._scale(41)
            title, separator, detail = value.partition(' · ')
            available = max(1, width - text_left - self._scale(40))
            if separator:
                self.create_text(text_left, middle - self._scale(7), anchor='w',
                                 text=self._fit_text(title, self._row_font, available),
                                 fill=_TEXT, font=self._row_font, tags='rows')
                self.create_text(text_left, middle + self._scale(10), anchor='w',
                                 text=self._fit_text(detail, self._sub_font, available),
                                 fill=_MINT if checked else _MUTED, font=self._sub_font, tags='rows')
            else:
                self.create_text(text_left, middle, anchor='w',
                                 text=self._fit_text(value, self._row_font, available),
                                 fill=_TEXT, font=self._row_font, tags='rows')
            if checked:
                x = width - self._scale(23)
                self.create_line(x - self._scale(5), middle, x - self._scale(1), middle + self._scale(4),
                                 x + self._scale(6), middle - self._scale(5), fill=_MINT,
                                 width=self._scale(2), capstyle='round', joinstyle='round', tags='rows')


class SearchableOptionMenu(ctk.CTkOptionMenu):
    """The CTk option-menu API with a compact, searchable and virtual popup."""

    def __init__(self, *args, **kwargs):
        values = list(kwargs.pop('values', ['']))
        self._popup = self._search_entry = self._option_list = None
        self._results_label = self._scrollbar = None
        self._filtered_values = self._search_values = []
        self._popup_width = 0
        super().__init__(*args, values=[], **kwargs)
        self._values = values
        self._index_values()
        if self._variable is None:
            self.set(values[0] if values else '')

    @staticmethod
    def _search_key(text):
        return ''.join(character for character in unicodedata.normalize('NFKD', text.casefold())
                       if not unicodedata.combining(character))

    def _index_values(self):
        self._search_values = [(value, self._search_key(value)) for value in self._values]

    def configure(self, require_redraw=False, **kwargs):
        values = kwargs.pop('values', None)
        if values is not None:
            self._values = list(values)
            self._index_values()
        result = super().configure(require_redraw=require_redraw, **kwargs)
        if self._state == 'disabled':
            self.close_dropdown()
        elif self._popup is not None:
            self._filter_options()
        return result

    def _px(self, logical):
        return max(1, round(self._apply_widget_scaling(logical)))

    def _screen_bounds(self):
        if sys.platform.startswith('win'):
            try:
                user32 = ctypes.windll.user32
                user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
                user32.MonitorFromWindow.restype = wintypes.HANDLE
                user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MonitorInfo)]
                user32.GetMonitorInfoW.restype = wintypes.BOOL
                info = _MonitorInfo()
                info.size = ctypes.sizeof(info)
                monitor = user32.MonitorFromWindow(self.winfo_id(), 2)
                if user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                    rect = info.work
                    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top
            except (AttributeError, OSError, ValueError):
                pass
        return self.winfo_vrootx(), self.winfo_vrooty(), self.winfo_vrootwidth(), self.winfo_vrootheight()

    def _open_dropdown_menu(self):
        if self._state == 'disabled' or not self._values:
            return
        if self._popup is not None:
            self.close_dropdown()
            return
        popup = self._popup = tk.Toplevel(self)
        popup.withdraw()
        popup.overrideredirect(True)
        popup.transient(self.winfo_toplevel())
        transparent = '#010203'
        popup.configure(bg=transparent, bd=0)
        if sys.platform.startswith('win'):
            try:
                popup.wm_attributes('-transparentcolor', transparent)
            except tk.TclError:
                popup.configure(bg=_SURFACE)
        body = ctk.CTkFrame(popup, fg_color=_SURFACE, corner_radius=14,
                            border_width=1, border_color=_BORDER)
        body.pack(fill='both', expand=True)
        header = ctk.CTkFrame(body, fg_color='transparent', corner_radius=0)
        header.pack(fill='x', padx=16, pady=(10, 5))
        ctk.CTkLabel(header, text='SELECIONAR OPÇÃO', text_color=_MUTED,
                     font=('Segoe UI', 10, 'bold'), anchor='w', height=18).pack(side='left', fill='x', expand=True)
        close = _QuietButton(header, text='×', command=self.close_dropdown, width=25, height=25,
                             font=('Segoe UI', 17), fg_color='transparent', hover_color=_HOVER,
                             text_color=_MUTED, border_width=0, corner_radius=8)
        close.pack(side='right')
        search_bar = ctk.CTkFrame(body, fg_color='#0A1620', border_width=1,
                                 border_color='#2A4552', corner_radius=10, height=38)
        search_bar.pack(fill='x', padx=13, pady=(0, 9))
        search_bar.pack_propagate(False)
        icon = tk.Canvas(search_bar, bg='#0A1620', width=self._px(23), height=self._px(23),
                         bd=0, highlightthickness=0)
        icon.pack(side='left', padx=(self._px(10), 0))
        icon.create_oval(self._px(4), self._px(3), self._px(14), self._px(13), outline=_MUTED, width=self._px(1.5))
        icon.create_line(self._px(13), self._px(12), self._px(19), self._px(18), fill=_MUTED, width=self._px(1.5))
        self._search_entry = _SearchEntry(search_bar, placeholder_text='Buscar por nome…',
                                          placeholder_text_color='#7995A4', font=('Segoe UI', 12),
                                          fg_color='#0A1620', text_color=_TEXT, border_width=0,
                                          corner_radius=0, height=31)
        self._search_entry.pack(side='left', fill='both', expand=True, padx=(1, 9), pady=2)
        list_frame = ctk.CTkFrame(body, fg_color='transparent', corner_radius=0)
        list_frame.pack(fill='both', expand=True, padx=9)
        self._scrollbar = ctk.CTkScrollbar(list_frame, width=9, fg_color=_SURFACE,
                                          button_color='#304F5A', button_hover_color='#507581')
        self._option_list = _VirtualOptionList(
            list_frame, row_height=self._px(43), font=self._apply_font_scaling(('Segoe UI', 12)),
            subfont=self._apply_font_scaling(('Segoe UI', 10)), scale=self._px,
            choose=self._accept_popup_selection, committed=self.get)
        self._option_list.pack(side='left', fill='both', expand=True)
        self._option_list.configure(yscrollcommand=self._scrollbar.set)
        self._scrollbar.configure(command=self._option_list.yview)
        footer = ctk.CTkFrame(body, fg_color='transparent', corner_radius=0, height=31)
        footer.pack(fill='x', padx=16, pady=(3, 7))
        self._results_label = ctk.CTkLabel(footer, text='', text_color=_MUTED,
                                           font=('Segoe UI', 10), anchor='w', height=23)
        self._results_label.pack(side='left', fill='x', expand=True)
        ctk.CTkLabel(footer, text='↑ ↓  navegar    ↵  escolher', text_color='#657F8E',
                     font=('Segoe UI', 9), height=23).pack(side='right')
        self._search_entry.bind('<KeyRelease>', self._filter_options)
        self._search_entry.bind('<Down>', lambda event: self._navigate(1))
        self._search_entry.bind('<Up>', lambda event: self._navigate(-1))
        self._search_entry.bind('<Return>', self._accept_popup_selection)
        self._option_list.bind('<Return>', self._accept_popup_selection)
        popup.bind('<Escape>', lambda event: self.close_dropdown())
        popup.bind('<KeyPress>', self._route_typing, add='+')
        popup.bind('<ButtonPress-1>', self._dismiss_outside)
        popup.bind('<Destroy>', self._popup_destroyed, add='+')
        self._filter_options()
        popup.deiconify()
        popup.update_idletasks()
        selection = self._option_list.curselection()
        if selection:
            self._option_list.see(selection[0])
        popup.lift()
        popup.grab_set()
        self._option_list.focus_force()

    def _route_typing(self, event):
        if self._popup is None or event.widget is self._search_entry._entry:
            return
        if event.state & 0x2000C:  # Ctrl + both Tk/Windows Alt modifier masks.
            return
        if event.char and event.char.isprintable():
            self._search_entry.focus_force()
            self._search_entry.insert('end', event.char)
            self._filter_options()
            return 'break'

    def _position_popup(self):
        if self._popup is None:
            return
        screen_left, screen_top, screen_width, screen_height = self._screen_bounds()
        margin = self._px(8)
        width = min(max(self._px(360), min(self.winfo_width(), self._px(560))), screen_width - 2 * margin)
        count = len(self._filtered_values)
        rows = min(8, max(2 if count == 0 else 1, count))
        height = min(self._px(127) + rows * self._px(43), screen_height - 2 * margin)
        self._option_list._planned_height = max(self._px(43), height - self._px(127))
        self._popup_width = width
        left = max(screen_left + margin, min(self.winfo_rootx(), screen_left + screen_width - width - margin))
        below = self.winfo_rooty() + self.winfo_height() + self._px(5)
        above = self.winfo_rooty() - height - self._px(5)
        top = below if below + height <= screen_top + screen_height - margin else above
        top = max(screen_top + margin, min(top, screen_top + screen_height - height - margin))
        self._popup.geometry(f'{width}x{height}{left:+d}{top:+d}')
        # Tk interprets negative geometry offsets from the screen's right edge.
        # On a monitor left of the primary screen, use native absolute position.
        if sys.platform.startswith('win') and (left < 0 or top < 0):
            try:
                self._popup.update_idletasks()
                _move_windows_toplevel(self._popup, left, top, width, height)
            except (AttributeError, OSError, ValueError):
                pass

    def _filter_options(self, event=None):
        if self._popup is None:
            return
        if event is not None and event.keysym in ('Up', 'Down', 'Return', 'Escape', 'Next', 'Prior', 'Home', 'End'):
            return
        terms = self._search_key(self._search_entry.get()).split()
        self._filtered_values = [value for value, key in self._search_values if all(term in key for term in terms)]
        self._option_list.set_values(self._filtered_values, preferred=self.get())
        self._results_label.configure(text=f'{len(self._filtered_values):,} opções'.replace(',', '.'))
        if len(self._filtered_values) > 8:
            self._scrollbar.pack(side='right', fill='y', padx=(2, 0))
        else:
            self._scrollbar.pack_forget()
        self._position_popup()
        self._popup.update_idletasks()
        selection = self._option_list.curselection()
        if selection:
            self._option_list.see(selection[0])

    def _navigate(self, amount):
        if self._option_list is not None:
            self._option_list.focus_set()
            self._option_list.move_selection(amount)
        return 'break'

    def _focus_options(self, event=None):
        return self._navigate(1)

    def _accept_popup_selection(self, event=None):
        if self._popup is None:
            return 'break'
        selection = self._option_list.curselection()
        if selection and self._state != 'disabled':
            value = self._filtered_values[selection[0]]
            self.close_dropdown()
            self._dropdown_callback(value)
        return 'break'

    def _dismiss_outside(self, event):
        popup = self._popup
        if popup is not None and not (
                popup.winfo_rootx() <= event.x_root < popup.winfo_rootx() + popup.winfo_width()
                and popup.winfo_rooty() <= event.y_root < popup.winfo_rooty() + popup.winfo_height()):
            self.close_dropdown()
            return 'break'

    def _popup_destroyed(self, event):
        if event.widget is self._popup:
            # CTk child widgets register their native Toplevel in both DPI
            # dictionaries. A tk.Toplevel has no CTk destroy hook to remove it.
            ctk.ScalingTracker.window_widgets_dict.pop(event.widget, None)
            ctk.ScalingTracker.window_dpi_scaling_dict.pop(event.widget, None)
            self._clear_popup_references()

    def _clear_popup_references(self):
        self._popup = self._search_entry = self._option_list = None
        self._results_label = self._scrollbar = None
        self._filtered_values = []

    def close_dropdown(self):
        popup = self._popup
        if popup is not None:
            try:
                popup.grab_release()
                popup.destroy()
            except tk.TclError:
                pass
            finally:
                self._clear_popup_references()

    def destroy(self):
        self.close_dropdown()
        super().destroy()
