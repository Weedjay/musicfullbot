"""Native interactive widgets with a small, decorative artwork layer."""
import time
import tkinter as tk

import customtkinter as ctk

from .theme import CYAN, TEXT, MUTED
from .banner import MusicBanner
from .selectors import SearchableOptionMenu


class SoftButton(ctk.CTkButton):
    """Interpolate hover paint without changing the configured base color."""

    def __init__(self, *args, **kwargs):
        self._animation_job = None
        self._display_color = None
        self._soft_hovered = False
        self._soft_destroyed = False
        self._soft_ready = False
        super().__init__(*args, **kwargs)
        self._soft_ready = True

    def _resolved_base(self):
        return self._apply_appearance_mode(self._bg_color if self._fg_color == 'transparent' else self._fg_color)

    def _paint(self, color):
        if self._soft_destroyed:
            return
        self._canvas.itemconfig('inner_parts', outline=color, fill=color)
        for label in (self._text_label, self._image_label):
            if label is not None:
                label.configure(bg=color)
        self._display_color = color

    def _animate_to(self, color):
        if self._soft_destroyed:
            return
        if self._animation_job is not None:
            self.after_cancel(self._animation_job)
            self._animation_job = None
        source = self.winfo_rgb(self._display_color or self._resolved_base())
        destination = self.winfo_rgb(color)
        started = time.monotonic()

        def step():
            self._animation_job = None
            if self._soft_destroyed:
                return
            if self._state != 'normal':
                self._paint(self._resolved_base())
                return
            fraction = min(1.0, (time.monotonic() - started) / 0.120)
            eased = 1 - (1 - fraction) ** 3
            channels = [round((a + (b - a) * eased) / 257) for a, b in zip(source, destination)]
            self._paint('#' + ''.join(f'{channel:02x}' for channel in channels))
            if fraction < 1:
                self._animation_job = self.after(15, step)

        step()

    def _on_enter(self, event=None):
        if self._hover and self._state == 'normal':
            self._soft_hovered = True
            color = self._hover_color or self._fg_color
            if color == 'transparent':
                color = self._bg_color
            self._animate_to(self._apply_appearance_mode(color))

    def _on_leave(self, event=None):
        self._soft_hovered = False
        self._click_animation_running = False
        if self._state == 'normal':
            self._animate_to(self._resolved_base())
        else:
            self.stop_animation()

    def _clicked(self, event=None):
        # CTk's stock click schedules an untracked hover callback. Keep this
        # widget's visual callbacks exclusively in the cancellable animation.
        if self._state == 'normal' and self._command is not None:
            self._command()

    def _draw(self, no_color_updates=False):
        super()._draw(no_color_updates=no_color_updates)
        if self._soft_ready and self._display_color and (self._animation_job is not None or self._soft_hovered):
            self._paint(self._display_color)

    def configure(self, require_redraw=False, **kwargs):
        reset = self._soft_ready and any(key in kwargs for key in ('state', 'fg_color', 'bg_color', 'hover_color', 'hover'))
        if reset:
            self.stop_animation()
        result = super().configure(require_redraw=require_redraw, **kwargs)
        if reset:
            self._display_color = self._resolved_base()
        return result

    def stop_animation(self):
        if self._animation_job is not None:
            self.after_cancel(self._animation_job)
            self._animation_job = None
        self._soft_hovered = False
        self._click_animation_running = False
        if self._soft_ready and not self._soft_destroyed:
            self._paint(self._resolved_base())

    def destroy(self):
        self.stop_animation()
        self._soft_destroyed = True
        super().destroy()


class ActionButton(SoftButton):
    """Primary action with two native text sizes and a compact presentation."""

    def __init__(self, *args, subtitle='', subtitle_color=None, **kwargs):
        self._subtitle = subtitle
        self._subtitle_color = subtitle_color
        self._subtitle_label = None
        self._compact = False
        self._expanded_height = kwargs.setdefault('height', 66)
        kwargs.setdefault('font', ('Segoe UI', 14, 'bold'))
        kwargs.setdefault('compound', 'left')
        super().__init__(*args, **kwargs)
        self._subtitle_label = tk.Label(self, text=subtitle, bd=0, highlightthickness=0,
                                        padx=0, pady=0, takefocus=0)
        # Every visible part routes through the same disabled-aware command;
        # the label is visual content, not an independent clickable action.
        self._subtitle_label.bind('<Enter>', self._on_enter)
        self._subtitle_label.bind('<Leave>', self._on_leave)
        self._subtitle_label.bind('<Button-1>', self._clicked)
        self._sync_action_layout()

    def _sync_action_layout(self):
        if self._subtitle_label is None or self._soft_destroyed:
            return
        show_subtitle = bool(self._subtitle) and not self._compact
        padding = (0, self._apply_widget_scaling(16) if show_subtitle else 0)
        for label in (self._text_label, self._image_label):
            if label is not None:
                label.grid_configure(pady=padding)
        color = self._subtitle_color if self._subtitle_color is not None else self._text_color
        if self._state != 'normal':
            color = self._text_color_disabled
        background = self._display_color if (self._animation_job is not None or self._soft_hovered) else self._resolved_base()
        self._subtitle_label.configure(text=self._subtitle, fg=self._apply_appearance_mode(color),
                                        bg=background or self._resolved_base(),
                                        font=self._apply_font_scaling(('Segoe UI', 10, 'normal')),
                                        cursor=self.cget('cursor'))
        if show_subtitle:
            self._subtitle_label.place(relx=0.5, rely=0.77, anchor='center')
            self._subtitle_label.lift()
        else:
            self._subtitle_label.place_forget()

    def _create_grid(self):
        super()._create_grid()
        self._sync_action_layout()

    def _draw(self, no_color_updates=False):
        super()._draw(no_color_updates=no_color_updates)
        self._sync_action_layout()

    def _paint(self, color):
        super()._paint(color)
        if self._subtitle_label is not None and not self._soft_destroyed:
            self._subtitle_label.configure(bg=color)

    def configure(self, require_redraw=False, **kwargs):
        if 'subtitle' in kwargs:
            self._subtitle = kwargs.pop('subtitle')
        if 'subtitle_color' in kwargs:
            self._subtitle_color = kwargs.pop('subtitle_color')
        if 'height' in kwargs and not self._compact:
            self._expanded_height = kwargs['height']
        result = super().configure(require_redraw=require_redraw, **kwargs)
        self._sync_action_layout()
        return result

    def cget(self, attribute_name):
        if attribute_name == 'subtitle':
            return self._subtitle
        if attribute_name == 'subtitle_color':
            return self._subtitle_color
        return super().cget(attribute_name)

    def set_compact(self, compact):
        compact = bool(compact)
        if compact == self._compact:
            return
        self._compact = compact
        # Bypass our height bookkeeping so the expanded height survives.
        super().configure(height=48 if compact else self._expanded_height)
        self._sync_action_layout()
