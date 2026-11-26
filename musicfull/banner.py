"""Decorative studio banner with native, responsive text and download badge."""
import math
import tkinter as tk
from tkinter import font as tkfont

import customtkinter as ctk
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageTk

from .theme import BG, CYAN, TEXT, MUTED
from .visual_assets import HERO_ASSET, artwork


class MusicBanner(ctk.CTkFrame):
    """A flowing musical illustration behind real Tk canvas typography.

    The supplied PNG contributes only the headphone illustration. Everything
    the user reads is rendered as native text, including both badge captions.
    """

    BASE_HEIGHT = 154

    def __init__(self, master, **kwargs):
        kwargs.setdefault('height', self.BASE_HEIGHT)
        kwargs.setdefault('fg_color', '#08141F')
        kwargs.setdefault('corner_radius', 14)
        super().__init__(master, **kwargs)
        self.pack_propagate(False)
        self.grid_propagate(False)
        self._page = 'Criar músicas'
        self._redraw_job = None
        self._banner_destroyed = False
        self._photo = None
        self._font_refs = []
        self._background_size = None
        self._background = None
        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0, bg=BG)
        self.canvas.pack(fill='both', expand=True, padx=1, pady=1)
        self.canvas.bind('<Configure>', self._schedule_redraw)

    def set_page(self, name):
        self._page = name
        self._schedule_redraw()

    def _schedule_redraw(self, event=None):
        if self._banner_destroyed:
            return
        if self._redraw_job is not None:
            self.after_cancel(self._redraw_job)
        self._redraw_job = self.after(30, self._redraw)

    @staticmethod
    def _bezier(first, control1, control2, last, steps=52):
        points = []
        for index in range(steps + 1):
            t = index / steps
            s = 1 - t
            points.append((
                s ** 3 * first[0] + 3 * s * s * t * control1[0]
                + 3 * s * t * t * control2[0] + t ** 3 * last[0],
                s ** 3 * first[1] + 3 * s * s * t * control1[1]
                + 3 * s * t * t * control2[1] + t ** 3 * last[1],
            ))
        return points

    def _decoration(self, width, height):
        """Draw antialiased wave ribbons and composite the supplied headphones."""
        supersample = 2
        w, h = width * supersample, height * supersample
        unit = h / self.BASE_HEIGHT
        logical_width = w / unit
        image = Image.new('RGBA', (w, h))
        draw = ImageDraw.Draw(image)
        for x in range(w):
            fraction = x / max(1, w - 1)
            blue_glow = math.exp(-((fraction - 0.80) / 0.30) ** 2)
            color = (round(6 + 3 * blue_glow), round(17 + 10 * blue_glow),
                     round(27 + 24 * blue_glow), 255)
            draw.line((x, 0, x, h), fill=color)

        waves = Image.new('RGBA', (w, h))
        wave_draw = ImageDraw.Draw(waves)
        bright = Image.new('RGBA', (w, h))
        bright_draw = ImageDraw.Draw(bright)
        for index in range(24):
            spread = (index - 11.5) * h * 0.015
            start = (w * 0.37, h * 0.91 + spread * 0.44)
            peak = (w * 0.59, h * 0.57 + spread)
            valley = (w * 0.80, h * 0.87 + spread * 0.40)
            end = (w * 1.04, h * 0.62 + spread * 1.1)
            points = self._bezier(start,
                                  (w * 0.49, h * 0.16 + spread * 0.7),
                                  (w * 0.54, h * 0.12 + spread * 1.1), peak)
            points += self._bezier(peak,
                                   (w * 0.65, h * 1.14 + spread * 0.5),
                                   (w * 0.73, h * 1.13 - spread * 0.1), valley)[1:]
            points += self._bezier(valley,
                                   (w * 0.86, h * 0.51 + spread * 0.8),
                                   (w * 0.90, h * 1.17 - spread * 0.4), end)[1:]
            alpha = round(44 + 35 * (1 - abs(index - 11.5) / 12))
            color = (14, 107 + index * 2, 177 + index * 2, alpha)
            wave_draw.line(points, fill=color, width=max(1, round(unit * 0.65)))
            # A few illuminated filaments create depth without a bright grid.
            if index in (4, 13, 21):
                bright_draw.line(points, fill=(26, 156, 224, 75),
                                 width=max(1, round(unit * 1.1)))
            violet = self._bezier((w * 0.76, h * 1.08 + spread * 0.4),
                                  (w * 0.91, h * 0.20 + spread),
                                  (w * 0.90, h * 1.25 - spread * 0.4),
                                  (w * 1.02, h * 0.50 + spread))
            wave_draw.line(violet, fill=(105, 72, 235, alpha),
                           width=max(1, round(unit * 0.65)))
        # Feather the beginning of the ribbon instead of exposing a straight
        # vertical crop edge where the curves enter the illustration.
        wave_fade = Image.new('L', (w, h))
        fade_draw = ImageDraw.Draw(wave_fade)
        for x in range(w):
            progress = max(0.0, min(1.0, (x / max(1, w) - 0.36) / 0.12))
            alpha = round(255 * progress * progress * (3 - 2 * progress))
            fade_draw.line((x, 0, x, h), fill=alpha)
        for layer in (waves, bright):
            layer.putalpha(ImageChops.multiply(layer.getchannel('A'), wave_fade))
        image = Image.alpha_composite(image, bright.filter(ImageFilter.GaussianBlur(3 * unit)))
        image = Image.alpha_composite(image, waves)

        source = artwork(HERO_ASSET)
        art_height = max(1, round(h * 1.16))
        art_width = max(1, round(source.width * art_height / source.height))
        headphones = source.resize((art_width, art_height), Image.Resampling.LANCZOS)
        fade = Image.new('L', headphones.size)
        fade_draw = ImageDraw.Draw(fade)
        opacity = 0.42 if logical_width < 640 else 1.0
        for x in range(art_width):
            feather = min(1.0, x / max(1, art_width * 0.23))
            fade_draw.line((x, 0, x, art_height), fill=round(255 * feather * opacity))
        mask = ImageChops.multiply(headphones.getchannel('A'), fade)
        image.paste(headphones, (w - art_width + round(10 * unit), -round(10 * unit)), mask)

        # Darken only the text side; the artwork and lower waves stay luminous.
        shade = Image.new('RGBA', (w, h))
        shade_draw = ImageDraw.Draw(shade)
        for x in range(round(w * 0.60)):
            alpha = round(24 * (1 - x / max(1, w * 0.60)))
            shade_draw.line((x, 0, x, h), fill=(3, 11, 19, alpha))
        image = Image.alpha_composite(image, shade)
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((unit / 2, unit / 2, w - unit / 2 - 1, h - unit / 2 - 1),
                               radius=13 * unit, outline=(34, 68, 87, 255),
                               width=max(1, round(unit)))
        edge_mask = Image.new('L', (w, h))
        ImageDraw.Draw(edge_mask).rounded_rectangle((0, 0, w - 1, h - 1),
                                                    radius=13 * unit, fill=255)
        image.putalpha(edge_mask)
        return image.resize((width, height), Image.Resampling.LANCZOS)

    def _font(self, pixels, unit, bold=False):
        font = tkfont.Font(root=self, family='Segoe UI',
                           size=-max(1, round(pixels * unit)),
                           weight='bold' if bold else 'normal')
        self._font_refs.append(font)
        return font

    def _rounded_rectangle(self, left, top, right, bottom, radius, **kwargs):
        return self.canvas.create_polygon(
            left + radius, top, right - radius, top,
            right, top, right, top + radius,
            right, bottom - radius, right, bottom,
            right - radius, bottom, left + radius, bottom,
            left, bottom, left, bottom - radius,
            left, top + radius, left, top,
            smooth=True, splinesteps=24, **kwargs)

    def _download_badge(self, left, top, width, unit, compact=False):
        height = 62 * unit
        self._rounded_rectangle(left, top, left + width, top + height, 14 * unit,
                                fill='#0B1B2C', outline='#24485D',
                                width=max(1, unit), tags=('badge',))
        center_x, center_y = left + 29 * unit, top + height / 2
        self.canvas.create_oval(center_x - 20 * unit, center_y - 20 * unit,
                                center_x + 20 * unit, center_y + 20 * unit,
                                fill='#09272C', outline='#32D9B5',
                                width=max(1, unit), tags=('badge',))
        # Cloud outline, stem and arrow are native vectors, never a text glyph.
        points = [(-10, 4), (-13, 1), (-12, -4), (-8, -6), (-7, -10),
                  (-3, -12), (2, -11), (5, -6), (10, -5), (13, -2), (12, 4), (8, 6)]
        coordinates = [coordinate for x, y in points
                       for coordinate in (center_x + x * unit, center_y + y * unit)]
        self.canvas.create_line(coordinates, smooth=True, splinesteps=18,
                                fill=CYAN, width=1.8 * unit, capstyle='round',
                                tags=('badge', 'download_icon'))
        self.canvas.create_line(center_x, center_y - 1 * unit,
                                center_x, center_y + 11 * unit,
                                fill=CYAN, width=1.8 * unit, capstyle='round', tags=('badge',))
        self.canvas.create_line(center_x - 4 * unit, center_y + 7 * unit,
                                center_x, center_y + 11 * unit,
                                center_x + 4 * unit, center_y + 7 * unit,
                                fill=CYAN, width=1.8 * unit, capstyle='round',
                                joinstyle='round', tags=('badge',))
        text_left = left + 60 * unit
        title = 'MP3 / DOWNLOAD AUTOMÁTICO' if not compact else 'MP3 / AUTOMÁTICO'
        subtitle = 'Suas músicas, prontas para usar.' if not compact else 'Download das suas músicas.'
        font = self._font(10.5 if not compact else 10, unit, True)
        while font.measure(title) > width - 73 * unit and font.cget('size') < -8 * unit:
            font.configure(size=font.cget('size') + 1)
        self.canvas.create_text(text_left, top + 22 * unit, anchor='w', text=title,
                                fill='#EEF6FC', font=font, tags=('badge', 'badge_title'))
        self.canvas.create_text(text_left, top + 42 * unit, anchor='w', text=subtitle,
                                fill='#A8C2D4', font=self._font(10, unit),
                                tags=('badge', 'badge_subtitle'))

    def _redraw(self):
        self._redraw_job = None
        if self._banner_destroyed:
            return
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if width < 2 or height < 2:
            return
        unit = height / self.BASE_HEIGHT
        logical_width = width / unit
        size = (width, height)
        if self._background_size != size:
            self._background = self._decoration(width, height)
            self._background_size = size
        self._photo = ImageTk.PhotoImage(self._background, master=self.canvas)
        self.canvas.delete('all')
        self.canvas.create_image(0, 0, image=self._photo, anchor='nw', tags=('decoration',))
        self._font_refs = []
        left = (28 if logical_width >= 720 else 22) * unit
        self.canvas.create_text(left, 23 * unit, anchor='w', text='✦  MUSICFULL STUDIO',
                                fill=CYAN, font=self._font(10.5, unit, True), tags=('eyebrow',))

        badge_left = width
        if logical_width >= 640:
            compact = logical_width < 1000
            badge_width = (218 if compact else 270) * unit
            art_reserve = (100 if compact else 148) * unit
            badge_left = width - badge_width - art_reserve - 20 * unit
            self._download_badge(badge_left, 58 * unit, badge_width, unit, compact)
        available = (badge_left - left - 26 * unit) if logical_width >= 640 else (width - 2 * left)

        if self._page == 'Criar músicas':
            pixels = 32 if logical_width >= 1250 else 30 if logical_width >= 1100 else 27 if logical_width >= 900 else 24 if logical_width >= 680 else 22
            title_font = self._font(pixels, unit, True)
            first, second = 'Sua próxima criação ', 'começa aqui.'
            single_line = title_font.measure(first + second) <= available
            if single_line:
                y = 66 * unit
                self.canvas.create_text(left, y, anchor='w', text=first, fill=TEXT,
                                        font=title_font, tags=('heading', 'heading_first'))
                self.canvas.create_text(left + title_font.measure(first), y, anchor='w',
                                        text=second, fill=CYAN, font=title_font,
                                        tags=('heading', 'heading_second'))
                subtitle_y = (104, 125)
            else:
                # The title never enters the badge's reserved rectangle.
                while title_font.measure(first.rstrip()) > available and title_font.cget('size') < -18 * unit:
                    title_font.configure(size=title_font.cget('size') + 1)
                self.canvas.create_text(left, 55 * unit, anchor='w', text=first.rstrip(), fill=TEXT,
                                        font=title_font, tags=('heading', 'heading_first'))
                self.canvas.create_text(left, 84 * unit, anchor='w', text=second, fill=CYAN,
                                        font=title_font, tags=('heading', 'heading_second'))
                subtitle_y = (116, 135)
            if logical_width >= 1000:
                subtitle = ('Escolha o estilo, defina a quantidade e deixe a música acontecer.',
                            'Geração e download automáticos, diretamente do Musicful.')
            elif logical_width >= 720:
                subtitle = ('Escolha seu estilo e a quantidade de músicas.',
                            'Geração e download automáticos pelo Musicful.')
            else:
                subtitle = ('Escolha o estilo e a quantidade.',
                            'Crie e baixe MP3 pelo Musicful.')
        else:
            title = 'Biblioteca' if self._page == 'Biblioteca de prompts' else self._page
            self.canvas.create_text(left, 66 * unit, anchor='w', text=title, fill=TEXT,
                                    font=self._font(32 if logical_width >= 1000 else 27, unit, True),
                                    tags=('heading',))
            subtitle = {
                'Biblioteca de prompts': ('Sua coleção de ideias, pronta para criar.',
                                         'Encontre, personalize e organize seus prompts.'),
                'Histórico': ('Suas músicas e os detalhes de cada criação.',
                              'Consulte e organize os arquivos baixados.'),
                'Configurações': ('Seu estúdio, do seu jeito.',
                                  'Configure o navegador para começar a criar.'),
                'Diagnóstico': ('Atividade, erros e detalhes da sua sessão.',
                                'Copie ou exporte um relatório para análise.'),
            }.get(self._page, ('Seu estúdio de criação musical.', 'Gere e baixe suas músicas pelo Musicful.'))
            subtitle_y = (104, 125)
        subtitle_font = self._font(12 if logical_width >= 1000 else 11, unit)
        while max(subtitle_font.measure(line) for line in subtitle) > available and subtitle_font.cget('size') < -9 * unit:
            subtitle_font.configure(size=subtitle_font.cget('size') + 1)
        for line, y in zip(subtitle, subtitle_y):
            self.canvas.create_text(left, y * unit, anchor='w', text=line, fill=MUTED,
                                    font=subtitle_font, tags=('subtitle',))

    def stop_animation(self):
        """Cancel the debounced drawing job during application shutdown."""
        if self._redraw_job is not None:
            self.after_cancel(self._redraw_job)
            self._redraw_job = None

    def destroy(self):
        self.stop_animation()
        self._banner_destroyed = True
        self._background = self._photo = None
        super().destroy()
