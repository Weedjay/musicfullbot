import copy
import json
import logging
import os
import queue
import random
import uuid
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox
import tkinter as tk
import customtkinter as ctk
from PIL import Image, ImageDraw, ImageOps
from .storage import DATA, ROOT, Store, validate_library, write
from .tasks import Worker
from .theme import apply_theme, BG, PANEL, SIDEBAR, BORDER, CYAN, PINK, TEXT, MUTED
from .visual_assets import artwork, CATEGORY_ASSETS, BRAND_ASSET
from .widgets import SoftButton, ActionButton, SearchableOptionMenu
from .presentation import SessionTiming
from .window_chrome import DesktopChrome
from .category_cards import CategoryCard
from .diagnostics import DiagnosticLog, environment_info, redact_text
from .version import APP_VERSION, BUILD_ID
from . import paths


class App(ctk.CTk):
    def __init__(self, start_maximized=True):
        apply_theme()
        super().__init__()
        self.title('MusicFull Bot')
        self.geometry('1440x1040')
        self.minsize(960, 720)
        self.resizable(True, True)
        icon = ROOT / 'assets' / 'musicfull.ico'
        if icon.exists():
            self.iconbitmap(str(icon))
        self.diagnostics = DiagnosticLog(DATA)
        self.logger = logging.getLogger('musicfull.ui')
        self.logger.info('MusicFull Bot iniciado', extra={'details': {'version': APP_VERSION, 'build': BUILD_ID}})
        self.store = Store()
        self.events = queue.Queue()
        self.worker = Worker(self.events)
        self.busy = self.closing = self.running_music = False
        self.status_animation_job = self.poll_job = self.session_clock_job = None
        self.status_bright = False
        self.icons = {}
        self.session_timing = SessionTiming()
        self.latest_metrics = {}
        self.compact_viewport = False
        self.session_in_scroll = False
        self._diagnostic_revision = -1
        self._diagnostic_filter = None
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self.chrome_image = ctk.CTkImage(artwork(BRAND_ASSET), size=(17, 17))
        self.titlebar = DesktopChrome(self, on_close=self.close, icon=self.chrome_image)
        self.titlebar.grid(row=0, column=0, columnspan=2, sticky='ew')
        self.build_sidebar()
        self.content = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        self.content.grid(row=1, column=1, sticky='nsew', padx=(8, 12), pady=(0, 8))
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(1, weight=1)
        self.pages = {}
        for name in ('Criar músicas', 'Biblioteca de prompts', 'Histórico', 'Diagnóstico', 'Configurações'):
            self.pages[name] = ctk.CTkScrollableFrame(self.content, fg_color=BG, corner_radius=0,
                                                    scrollbar_button_color='#233743', scrollbar_button_hover_color='#41606C')
        self.create = self.pages['Criar músicas']
        self.library_tab = self.pages['Biblioteca de prompts']
        self.history_tab = self.pages['Histórico']
        self.settings_tab = self.pages['Configurações']
        self.diagnostic_tab = self.pages['Diagnóstico']
        self.build_create()
        self.build_library()
        self.build_history()
        self.build_settings()
        self.build_diagnostics()
        self.build_session_bar()
        self.refresh_library()
        self.refresh_history()
        self.show_page('Criar músicas')
        self.poll_job = self.after(100, self.poll)
        self.animate_status()
        self.session_clock_job = self.after(1000, self.tick_session_clock)
        self.maximize_job = self.after(0, self.maximize) if start_maximized else None
        self.bind('<Configure>', self.reflow_viewport, add='+')

    def maximize(self):
        self.maximize_job = None
        if not self.closing:
            self.titlebar.prepare()
            self.state('zoomed')

    def build_sidebar(self):
        self.sidebar = ctk.CTkFrame(self, width=176, fg_color=SIDEBAR, corner_radius=16,
                                    border_width=1, border_color='#1C303C')
        self.sidebar.grid(row=1, column=0, sticky='nsew', padx=(8, 4), pady=(0, 12))
        self.sidebar.grid_propagate(False)
        self.sidebar.grid_columnconfigure(0, weight=1)
        self.sidebar.grid_rowconfigure(7, weight=1)
        brand = ctk.CTkFrame(self.sidebar, fg_color='transparent')
        self.brand_group = brand
        brand.grid(row=0, column=0, sticky='ew', pady=(16, 12))
        brand_art = ImageOps.fit(artwork(BRAND_ASSET), (256, 256), method=Image.Resampling.LANCZOS)
        brand_mask = Image.new('L', (256, 256))
        ImageDraw.Draw(brand_mask).rounded_rectangle((0, 0, 255, 255), radius=46, fill=255)
        brand_art.putalpha(brand_mask)
        self.brand_image = ctk.CTkImage(brand_art, size=(58, 58))
        ctk.CTkLabel(brand, text='', image=self.brand_image).pack()
        self.brand_title = ctk.CTkLabel(brand, text='MusicFull', font=('Segoe UI', 23, 'bold'), height=27)
        self.brand_title.pack(pady=(3, 0))
        self.brand_bot = ctk.CTkLabel(brand, text='Bot', font=('Segoe UI', 17, 'bold'), text_color=CYAN, height=20)
        self.brand_bot.pack()
        self.brand_tagline = ctk.CTkLabel(brand, text='SEU ESTÚDIO AUTOMÁTICO', height=18, font=('Segoe UI', 8), text_color=MUTED)
        self.brand_tagline.pack(pady=(7, 8))
        self.nav_buttons = {}
        self.nav_icons = {}
        for index, (name, text, icon) in enumerate([
            ('Criar músicas', 'Criar músicas', 'note'), ('Biblioteca de prompts', 'Biblioteca', 'folder'),
            ('Histórico', 'Histórico', 'clock'), ('Diagnóstico', 'Logs e diagnóstico', 'diagnostic'),
            ('Configurações', 'Configurações', 'settings')]):
            button = SoftButton(self.sidebar, text=text, image=self.make_icon(icon, '#C5D5E4', 23),
                                command=lambda key=name: self.show_page(key), height=44,
                                anchor='w', compound='left', font=('Segoe UI', 11),
                                fg_color=SIDEBAR, hover_color='#152A34', border_width=0, corner_radius=12,
                                text_color='#D2DFE8')
            button.grid(row=index + 2, column=0, sticky='ew', padx=10, pady=5)
            self.nav_buttons[name] = button
            self.nav_icons[name] = icon
        card = ctk.CTkFrame(self.sidebar, fg_color='#0B1922', border_width=1, border_color='#203743', corner_radius=14)
        self.sidebar_status_card = card
        card.grid(row=8, column=0, sticky='sew', padx=8, pady=(10, 14))
        self.sidebar_status_caption = ctk.CTkLabel(card, text='STATUS DO ROBÔ', height=18, text_color=CYAN, font=('Segoe UI', 10, 'bold'))
        self.sidebar_status_caption.pack(anchor='w', padx=16, pady=(14, 4))
        row = ctk.CTkFrame(card, fg_color='transparent')
        row.pack(fill='x', padx=14)
        self.status_dot = ctk.CTkLabel(row, text='●', width=17, text_color='#719BFF', font=('Segoe UI', 19))
        self.status_dot.pack(side='left', padx=(0, 7))
        self.robot_status = ctk.CTkLabel(row, text='Aguardando', height=24, font=('Segoe UI', 14, 'bold'))
        self.robot_status.pack(side='left')
        self.sidebar_description = ctk.CTkLabel(card, text='Pronto para criar suas\nmúsicas no Musicful.', anchor='w', justify='left',
                                                text_color=MUTED, font=('Segoe UI', 11))
        self.sidebar_description.pack(fill='x', padx=16, pady=(6, 12))
        self.sidebar_values = {}
        ctk.CTkLabel(self.sidebar, text='MUSICFULL BOT  /  DESKTOP', text_color='#587383',
                     height=14, font=('Segoe UI', 8)).grid(row=9, column=0, pady=(0, 10))

    def make_icon(self, name, color, size=20):
        key = (name, color, size)
        if key in self.icons:
            return self.icons[key]
        image = Image.new('RGBA', (96, 96))
        d = ImageDraw.Draw(image)
        def line(points, width=6):
            d.line(points, fill=color, width=width, joint='curve')
        if name == 'wave':
            for x, height in ((16, 22), (32, 45), (48, 72), (64, 45), (80, 22)):
                d.rounded_rectangle((x-3, 48-height/2, x+3, 48+height/2), radius=3, fill=color)
        elif name == 'note':
            line([(30, 65), (30, 23), (76, 14), (76, 57), (76, 31), (30, 40)])
            d.ellipse((12, 61, 33, 80), fill=color)
            d.ellipse((58, 53, 79, 72), fill=color)
        elif name == 'download':
            line([(48, 12), (48, 62)])
            line([(28, 43), (48, 63), (68, 43)])
            line([(17, 63), (17, 80), (79, 80), (79, 63)])
        elif name == 'clock':
            d.ellipse((14, 14, 82, 82), outline=color, width=6)
            line([(48, 27), (48, 49), (64, 59)], 5)
        elif name in ('folder', 'library'):
            line([(12, 30), (12, 78), (84, 78), (84, 30), (47, 30), (37, 19), (12, 19), (12, 30)], 5)
            line([(14, 39), (82, 39)], 4)
        elif name == 'settings':
            import math
            points = []
            for i in range(32):
                a = i * math.pi / 16
                r = 37 if i % 4 in (0, 3) else 29
                points.append((48+r*math.cos(a), 48+r*math.sin(a)))
            line(points + [points[0]], 5)
            d.ellipse((35, 35, 61, 61), outline=color, width=5)
        elif name == 'alert':
            line([(48, 13), (85, 78), (11, 78), (48, 13)], 6)
            line([(48, 35), (48, 53)], 5)
            d.ellipse((45, 63, 51, 69), fill=color)
        elif name == 'play':
            d.polygon([(29, 17), (77, 48), (29, 79)], fill=color)
        elif name == 'stop':
            d.rounded_rectangle((24, 24, 72, 72), radius=4, fill=color)
        elif name == 'prompt':
            line([(24, 12), (60, 12), (76, 28), (76, 84), (24, 84), (24, 12)], 5)
            line([(59, 13), (59, 29), (75, 29)], 4)
            for y in (43, 55, 67):
                line([(35, y), (64, y)], 4)
        elif name == 'layers':
            for y in (32, 48, 64):
                line([(15, y), (48, y+16), (81, y), (48, y-16), (15, y)], 5)
        elif name == 'link':
            d.arc((10, 40, 59, 84), 35, 315, fill=color, width=7)
            d.arc((38, 12, 86, 57), 215, 495, fill=color, width=7)
            line([(33, 64), (64, 33)], 7)
        elif name == 'check':
            line([(20, 48), (40, 68), (77, 27)], 7)
        elif name == 'diagnostic':
            line([(17, 16), (79, 16), (79, 80), (17, 80), (17, 16)], 5)
            line([(26, 49), (36, 49), (43, 31), (53, 65), (61, 45), (71, 45)], 4)
        else:
            d.ellipse((25, 25, 71, 71), outline=color, width=5)
        result = ctk.CTkImage(image, size=(size, size))
        self.icons[key] = result
        return result

    def show_page(self, name):
        previous = getattr(self, 'current_page', None)
        if previous == name:
            if name == 'Diagnóstico':
                self.refresh_diagnostics()
            return
        if previous in self.pages:
            self.pages[previous].grid_remove()
        self.current_page = name
        # CTk button redraws flush idle geometry. Map the target first so those
        # redraws never lay out an empty page area between navigation states.
        self.pages[name].grid(row=1, column=0, sticky='nsew')
        for key, selected in ((previous, False), (name, True)):
            if key not in self.nav_buttons:
                continue
            self.nav_buttons[key].configure(fg_color='#0E302C' if selected else SIDEBAR,
                                             border_width=1 if selected else 0,
                                             border_color='#24755D', text_color=CYAN if selected else '#D2DFE8',
                                             image=self.make_icon(self.nav_icons[key], CYAN if selected else '#C5D5E4', 23))
        if name == 'Diagnóstico':
            self.refresh_diagnostics(force=True)

    def panel(self, parent, title):
        panel = ctk.CTkFrame(parent, border_width=1, border_color=BORDER, corner_radius=14)
        ctk.CTkLabel(panel, text=title, text_color=TEXT, anchor='w', font=('Segoe UI', 13, 'bold')).pack(fill='x', padx=18, pady=(16, 12))
        return panel

    def section_heading(self, parent, title, subtitle, icon, number=None):
        row = ctk.CTkFrame(parent, fg_color='transparent')
        row.pack(fill='x', padx=16, pady=(10, 7))
        tile = ctk.CTkLabel(row, text=number or '', image=None if number else self.make_icon(icon, CYAN, 21),
                            width=32, height=34, font=('Segoe UI', 15, 'bold'),
                            text_color='#E4FFF7', fg_color='#16484B', corner_radius=8)
        tile.pack(side='left', padx=(0, 13))
        text = ctk.CTkFrame(row, fg_color='transparent')
        text.pack(side='left', fill='x', expand=True)
        ctk.CTkLabel(text, text=title, anchor='w', height=20, font=('Segoe UI', 12, 'bold')).pack(fill='x')
        sub = ctk.CTkLabel(text, text=subtitle, anchor='w', height=18, font=('Segoe UI', 10), text_color=MUTED)
        sub.pack(fill='x')
        text.bind('<Configure>', lambda e: sub.configure(wraplength=max(180, e.width)))
        return row

    def button(self, parent, text, command, **kwargs):
        button = SoftButton(parent, text=text, command=command, **kwargs)
        button.pack(side='left', padx=5, pady=7)
        return button

    def build_create(self):
        self.style_panel = ctk.CTkFrame(self.create, border_width=1, border_color=BORDER, corner_radius=16)
        self.style_panel.pack(fill='x', pady=(0, 8))
        self.style_heading = self.section_heading(self.style_panel, 'ESTILO DA SUA MÚSICA', 'Escolha uma categoria e personalize o prompt abaixo.', 'note', '01')
        self.mode_row = ctk.CTkFrame(self.style_panel, fg_color='transparent')
        self.mode_row.pack(fill='x', padx=18, pady=(0, 8))
        ctk.CTkLabel(self.mode_row, text='  Modo: Simple  ', image=self.make_icon('prompt', CYAN, 15), compound='left',
                     fg_color='#0D282B', corner_radius=16, height=29, text_color='#CEEBE4', font=('Segoe UI', 11)).pack(side='left')
        ctk.CTkLabel(self.mode_row, text='  Instrumental: ON  ', image=self.make_icon('wave', CYAN, 16), compound='left',
                     fg_color='#0D3029', corner_radius=16, height=29, text_color=CYAN, font=('Segoe UI', 11, 'bold')).pack(side='left', padx=8)
        self.mode_inline = None
        self.style_panel.bind('<Configure>', self.reflow_style_header)
        self.category = ctk.StringVar(value='')
        category_navigation = ctk.CTkFrame(self.style_panel, fg_color='transparent', height=25)
        self.category_navigation = category_navigation
        category_navigation.pack(fill='x', padx=16, pady=(0, 4))
        self.category_menu = SearchableOptionMenu(category_navigation, values=['Carregando categorias'],
            variable=self.category, width=192, height=28, font=('Segoe UI', 10),
            dynamic_resizing=False, command=self.select_category)
        self.category_menu.pack(side='left', padx=(0, 10))
        self.category_summary = ctk.CTkLabel(category_navigation, text='', anchor='w',
                                            text_color=MUTED, font=('Segoe UI', 9))
        self.category_summary.pack(side='left')
        self.category_next = SoftButton(category_navigation, text='›', width=28, height=24,
            font=('Segoe UI', 18), command=lambda: self.move_category_page(1))
        self.category_next.pack(side='right')
        self.category_page_label = ctk.CTkLabel(category_navigation, text='', width=44, font=('Segoe UI', 9), text_color=MUTED)
        self.category_page_label.pack(side='right')
        self.category_previous = SoftButton(category_navigation, text='‹', width=28, height=24,
            font=('Segoe UI', 18), command=lambda: self.move_category_page(-1))
        self.category_previous.pack(side='right')
        self.category_page = 0
        self.category_grid = ctk.CTkFrame(self.style_panel, fg_color='transparent')
        self.category_grid.pack(fill='x', padx=12, pady=(0, 8))
        self.category_buttons = {}
        self.category_columns = 0
        self.category_grid.bind('<Configure>', self.reflow_categories)
        prompt_panel = ctk.CTkFrame(self.style_panel, fg_color='#101D27', border_width=1,
                                     border_color='#263D4A', corner_radius=12)
        prompt_panel.pack(fill='x', padx=16, pady=(0, 10))
        row = ctk.CTkFrame(prompt_panel, fg_color='transparent')
        row.pack(fill='x', padx=12, pady=(8, 4))
        ctk.CTkLabel(row, text='PROMPT DA SUA MÚSICA', height=20, font=('Segoe UI', 10, 'bold'), text_color=TEXT).pack(side='left')
        self.manage_prompts = SoftButton(row, text='Gerenciar prompts', image=self.make_icon('layers', '#CADDE8', 15),
                                         command=lambda: self.show_page('Biblioteca de prompts'), height=24, width=132,
                                         font=('Segoe UI', 9))
        self.manage_prompts.pack(side='right', padx=(12, 0))
        self.prompt_selectors = ctk.CTkFrame(prompt_panel, fg_color='transparent')
        self.prompt_selectors.pack(fill='x', padx=12, pady=(0, 5))
        self.frequency_hint = ctk.CTkLabel(prompt_panel,
            text='Hz orienta a textura do prompt; a frequência exata do áudio precisa ser verificada após gerar.',
            font=('Segoe UI', 9), text_color=MUTED, anchor='w', height=18)
        self.prompt_selectors.grid_columnconfigure(0, weight=2)
        self.prompt_selectors.grid_columnconfigure(1, weight=5)
        filters = ctk.CTkFrame(self.prompt_selectors, fg_color='transparent')
        filters.grid(row=0, column=0, sticky='nsew', padx=(0, 10))
        ctk.CTkLabel(filters, text='Variação', height=18, font=('Segoe UI', 11), text_color=MUTED).pack(anchor='w')
        self.subcategory = ctk.StringVar(value='Todas as variações')
        self.subcategory_menu = SearchableOptionMenu(
            filters, values=['Todas as variações'], variable=self.subcategory, height=32,
            command=lambda _: self.refresh_prompt_choices(), dynamic_resizing=False)
        self.subcategory_menu.pack(fill='x')
        prompt_selection = ctk.CTkFrame(self.prompt_selectors, fg_color='transparent')
        prompt_selection.grid(row=0, column=1, sticky='nsew')
        self.prompt_options_summary = ctk.CTkLabel(prompt_selection, text='', height=18, anchor='w', font=('Segoe UI', 10), text_color=MUTED)
        self.prompt_options_summary.pack(fill='x')
        self.prompt_menu = SearchableOptionMenu(prompt_selection, values=[''], height=32, font=('Segoe UI', 11),
                                            command=lambda _: self.preview_prompt(), dynamic_resizing=False)
        self.prompt_menu.pack(fill='x')
        self.preview = ctk.CTkTextbox(prompt_panel, height=50, font=('Segoe UI', 11), wrap='word',
                                      border_color='#314B5B', border_width=1, corner_radius=9)
        self.preview.pack(fill='x', padx=12, pady=(0, 5))
        self.preview._textbox.bind('<<Modified>>', self.on_prompt_modified, add='+')
        self._loading_preview = False
        row = ctk.CTkFrame(prompt_panel, fg_color='transparent')
        row.pack(fill='x', padx=8, pady=(0, 5))
        SoftButton(row, text='Sortear', command=self.draw, width=90, height=26,
                   font=('Segoe UI', 10)).pack(side='left', padx=5, pady=3)
        self.random_each = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(row, text='Sortear a cada geração', variable=self.random_each, font=('Segoe UI', 10),
                        checkbox_width=18, checkbox_height=18, command=self.random_mode_changed).pack(side='left', padx=12)
        self.prompt_count = ctk.CTkLabel(row, text='0 caracteres', font=('Segoe UI', 9), text_color=MUTED)
        self.prompt_count.pack(side='right', padx=5)
        self.creation_settings = ctk.CTkFrame(self.create, fg_color='transparent')
        self.creation_settings.pack(fill='x', pady=(0, 10))
        self.quantity_panel = ctk.CTkFrame(self.creation_settings, border_width=1, border_color=BORDER, corner_radius=14)
        self.section_heading(self.quantity_panel, 'QUANTIDADE DE FAIXAS', 'Defina quantas músicas serão salvas.', 'layers', '02')
        row = ctk.CTkFrame(self.quantity_panel, fg_color='transparent')
        row.pack(fill='x', padx=18, pady=(0, 8))
        self.quantity_minus = SoftButton(row, text='−', command=lambda: self.change_quantity(-1), width=42, height=38, font=('Segoe UI', 21))
        self.quantity_minus.pack(side='left', padx=(0, 10))
        self.quantity = ctk.CTkEntry(row, width=140, height=38, justify='center', font=('Segoe UI', 17, 'bold'))
        self.quantity.insert(0, str(self.store.settings.get('quantity', 10)))
        self.quantity.pack(side='left', fill='x', expand=True)
        self.quantity_plus = SoftButton(row, text='+', command=lambda: self.change_quantity(1), width=42, height=38, font=('Segoe UI', 21))
        self.quantity_plus.pack(side='left', padx=(10, 0))
        presets = ctk.CTkFrame(self.quantity_panel, fg_color='transparent')
        presets.pack(fill='x', padx=16, pady=(0, 12))
        self.quantity_shortcuts = {}
        for i, value in enumerate((10, 20, 30, 100, 1000)):
            presets.grid_columnconfigure(i, weight=1, uniform='quantities')
            button = SoftButton(presets, text=str(value), width=35, height=26, font=('Segoe UI', 10),
                                  command=lambda amount=value: self.set_quantity(amount))
            button.grid(row=0, column=i, sticky='ew', padx=3)
            self.quantity_shortcuts[value] = button
        self.folder_panel = ctk.CTkFrame(self.creation_settings, border_width=1, border_color=BORDER, corner_radius=14)
        self.section_heading(self.folder_panel, 'DESTINO DOS ARQUIVOS', 'Escolha a pasta onde suas músicas serão salvas.', 'folder', '03')
        try:
            initial_folder = paths.initial_songs_destination(self.store.settings.get('folder', ''))
        except OSError:
            initial_folder = ''
            self.logger.warning('Não foi possível localizar o destino padrão; escolha uma pasta.', exc_info=True)
        self.folder = ctk.StringVar(value=initial_folder)
        row = ctk.CTkFrame(self.folder_panel, fg_color='transparent')
        row.pack(fill='x', padx=16, pady=(0, 9))
        self.folder_entry = ctk.CTkEntry(row, textvariable=self.folder, height=38, placeholder_text='Selecione uma pasta', font=('Segoe UI', 11))
        self.folder_entry.pack(side='left', fill='x', expand=True, padx=(0, 10))
        self.folder_button = SoftButton(row, text='Escolher pasta', image=self.make_icon('folder', '#DAE7EF', 18),
                                         command=self.choose_folder, height=38, width=145, font=('Segoe UI', 11))
        self.folder_button.pack(side='left')
        ctk.CTkLabel(self.folder_panel, text='MP3 numerados: 1.mp3, 2.mp3… • Organize em subpastas, se quiser.', text_color=MUTED,
                     font=('Segoe UI', 10)).pack(anchor='w', padx=18, pady=(0, 12))
        self.creation_settings.bind('<Configure>', self.reflow_settings)
        self.settings_columns = 0
        self.reflow_settings()
        self.build_session_panel()
        activity_panel = ctk.CTkFrame(self.create, fg_color='transparent')
        self.activity_panel = activity_panel
        activity_panel.pack(fill='x', pady=(0, 8))
        self.log_toggle = SoftButton(activity_panel, text='Atividade e registros  ▾', command=self.toggle_activity,
                                      height=26, anchor='w', fg_color=BG, border_width=0, font=('Segoe UI', 10), text_color=MUTED)
        self.log_toggle.pack(fill='x')
        self.activity = ctk.CTkTextbox(activity_panel, height=110, state='disabled', font=('Consolas', 10), wrap='word')
        self.activity_visible = False

    def reflow_categories(self, event=None):
        width = event.width if event else self.category_grid.winfo_width()
        width = self.category_grid._reverse_widget_scaling(width)
        columns = max(2, min(8, int(width // 180)))
        if columns == self.category_columns:
            return
        self.category_columns = columns
        for i in range(8):
            self.category_grid.grid_columnconfigure(i, weight=1 if i < columns else 0,
                                                    uniform='categories' if i < columns else '')
        names = list(self.category_buttons)
        if self.category.get() in names:
            self.category_page = names.index(self.category.get()) // columns
        self.render_category_page()

    def render_category_page(self):
        columns = max(2, self.category_columns)
        count = len(self.category_buttons)
        pages = max(1, (count + columns - 1) // columns)
        self.category_page = max(0, min(self.category_page, pages - 1))
        names = list(self.category_buttons)
        start = self.category_page * columns
        visible = {name: (self.category_buttons[name], column)
                   for column, name in enumerate(names[start:start + columns])}
        previous = getattr(self, '_visible_category_cards', {})
        for name, (button, _) in previous.items():
            if name not in visible and self.category_buttons.get(name) is button:
                button.grid_remove()
        for name, (button, column) in visible.items():
            if previous.get(name) != (button, column):
                button.grid(row=0, column=column, sticky='nsew', padx=4, pady=3)
        self._visible_category_cards = visible
        for control, text in ((self.category_page_label, f'{self.category_page + 1} / {pages}'),
                              (self.category_summary, f'{count} estilos · {len(self.store.library):,}'.replace(',', '.'))):
            if control.cget('text') != text:
                control.configure(text=text)
        for control, state in ((self.category_previous, 'normal' if self.category_page > 0 else 'disabled'),
                               (self.category_next, 'normal' if self.category_page < pages - 1 else 'disabled')):
            if control.cget('state') != state:
                control.configure(state=state)

    def move_category_page(self, direction):
        self.category_page += direction
        self.render_category_page()

    def reflow_style_header(self, event):
        inline = self.style_panel._reverse_widget_scaling(event.width) >= 1120
        if inline == self.mode_inline:
            return
        self.mode_inline = inline
        self.mode_row.pack_forget()
        self.category_navigation.pack_forget()
        if inline:
            self.mode_row.pack(in_=self.style_heading, side='right', padx=(10, 0))
            self.category_navigation.pack(in_=self.style_heading, side='right', padx=(10, 0))
        else:
            self.mode_row.pack(fill='x', padx=18, pady=(0, 8), after=self.style_heading)
            self.category_navigation.pack(fill='x', padx=16, pady=(0, 4), after=self.mode_row)

    def reflow_settings(self, event=None):
        width = event.width if event else self.creation_settings.winfo_width()
        width = self.creation_settings._reverse_widget_scaling(width)
        columns = 2 if width >= 920 else 1
        if columns == self.settings_columns:
            return
        self.settings_columns = columns
        self.creation_settings.grid_columnconfigure(0, weight=2 if columns == 2 else 1, uniform='')
        self.creation_settings.grid_columnconfigure(1, weight=3 if columns == 2 else 0, uniform='')
        self.quantity_panel.grid(row=0, column=0, sticky='nsew', padx=(0, 10 if columns == 2 else 0), pady=(0, 0 if columns == 2 else 10))
        self.folder_panel.grid(row=0 if columns == 2 else 1, column=1 if columns == 2 else 0, sticky='nsew')

    def build_session_panel(self, in_scroll=False):
        self.session_panel = ctk.CTkFrame(self.create if in_scroll else self.content,
                                         border_width=1, border_color=BORDER, corner_radius=14)
        if in_scroll:
            self.session_panel.pack(fill='x', before=self.activity_panel, pady=(0, 8))
        else:
            self.session_panel.grid(row=2, column=0, sticky='ew', pady=(8, 0))
        self.session_panel.grid_columnconfigure(0, weight=5)
        self.session_panel.grid_columnconfigure(1, weight=6)
        self.session_overview = ctk.CTkFrame(self.session_panel, fg_color='transparent')
        self.session_overview.grid(row=0, column=0, sticky='nsew', padx=14, pady=9)
        row = ctk.CTkFrame(self.session_overview, fg_color='transparent')
        self.session_header = row
        row.pack(fill='x')
        ctk.CTkLabel(row, text='SUA SESSÃO', height=18, font=('Segoe UI', 11, 'bold')).pack(side='left')
        self.download_count = ctk.CTkLabel(row, text='0 músicas baixadas', height=18, text_color=MUTED, font=('Segoe UI', 9))
        self.download_count.pack(side='right')
        progress_row = ctk.CTkFrame(self.session_overview, fg_color='transparent')
        self.session_progress_row = progress_row
        progress_row.pack(fill='x', pady=(3, 2))
        self.progress = ctk.CTkProgressBar(progress_row, height=9, corner_radius=5, fg_color='#213044')
        self.progress.set(0)
        self.progress.pack(side='left', fill='x', expand=True, padx=(0, 10))
        self.progress_percent = ctk.CTkLabel(progress_row, text='0%', height=18, font=('Segoe UI', 10, 'bold'), width=34)
        self.progress_percent.pack(side='right')
        timing = ctk.CTkFrame(self.session_overview, fg_color='transparent')
        timing.pack(fill='x')
        self.elapsed_label = ctk.CTkLabel(timing, text='Tempo decorrido: 00:00', height=16, text_color=MUTED, font=('Segoe UI', 9))
        self.elapsed_label.pack(side='left')
        self.eta_label = ctk.CTkLabel(timing, text='Estimativa restante: —', height=16, text_color=MUTED, font=('Segoe UI', 9))
        self.eta_label.pack(side='right')
        self.metric_values = {}
        self.metrics_grid = ctk.CTkFrame(self.session_panel, fg_color='transparent')
        self.metrics_grid.grid(row=0, column=1, sticky='nsew', padx=(0, 10), pady=9)
        self.metric_cards = []
        self.metric_parts = []
        for i, (key, title, color, bg, border, icon) in enumerate([
            ('generated', 'Geradas', CYAN, '#121F2E', '#233449', 'note'),
            ('downloaded', 'Baixadas', '#63C9FF', '#121F2E', '#233449', 'download'),
            ('pending', 'Pendentes da meta', '#F3C84A', '#121F2E', '#233449', 'clock'),
            ('failures', 'Falhas', '#FF526A', '#121F2E', '#233449', 'alert')]):
            card = ctk.CTkFrame(self.metrics_grid, fg_color=bg, border_color=border, border_width=1, corner_radius=11, width=1)
            self.metric_cards.append(card)
            card.grid_columnconfigure(1, weight=1)
            icon_label = ctk.CTkLabel(card, text='', image=self.make_icon(icon, color, 27), width=42, height=30)
            icon_label.grid(row=0, column=0, rowspan=2, padx=(8, 4), pady=7)
            value = ctk.CTkLabel(card, text='0', anchor='w', font=('Segoe UI', 19, 'bold'), text_color=TEXT, height=25)
            value.grid(row=0, column=1, sticky='ew', pady=(7, 0), padx=(0, 8))
            title_label = ctk.CTkLabel(card, text=title, anchor='w', font=('Segoe UI', 9), text_color=MUTED, height=18)
            title_label.grid(row=1, column=1, sticky='ew', padx=(0, 8), pady=(0, 7))
            self.metric_parts.append((key, icon, color, icon_label, value, title_label, title))
            self.metric_values[key] = value
        self.metric_columns = 0
        self.metrics_grid.bind('<Configure>', self.reflow_metrics)
        self.session_layout_columns = 0
        self.session_panel.bind('<Configure>', self.reflow_session)

    def reflow_session(self, event=None):
        width = self.session_panel._reverse_widget_scaling(event.width if event else self.session_panel.winfo_width())
        columns = 2 if width >= 1060 else 1
        if columns == self.session_layout_columns:
            return
        self.session_layout_columns = columns
        self.session_panel.grid_columnconfigure(0, weight=5 if columns == 2 else 1)
        self.session_panel.grid_columnconfigure(1, weight=6 if columns == 2 else 0)
        self.session_overview.grid(row=0, column=0, sticky='nsew', padx=14, pady=(8, 8 if columns == 2 else 0))
        self.metrics_grid.grid(row=0 if columns == 2 else 1, column=1 if columns == 2 else 0,
                               sticky='nsew', padx=(0, 10) if columns == 2 else 10, pady=8)

    def reflow_metrics(self, event=None):
        width = event.width if event else self.metrics_grid.winfo_width()
        width = self.metrics_grid._reverse_widget_scaling(width)
        columns = 4 if self.compact_viewport or width >= 540 else 2
        if columns == self.metric_columns:
            return
        self.metric_columns = columns
        for i in range(4):
            self.metrics_grid.grid_columnconfigure(i, weight=1 if i < columns else 0,
                                                   uniform='metrics' if i < columns else '')
        for i, card in enumerate(self.metric_cards):
            card.grid(row=i // columns, column=i % columns, sticky='nsew', padx=4, pady=3)

    def reflow_viewport(self, event=None):
        if self.closing or (event is not None and event.widget is not self):
            return
        height = self.content._reverse_widget_scaling(self.winfo_height())
        compact = height < 650
        scroll_session = height < 500
        if scroll_session != self.session_in_scroll:
            self.session_in_scroll = scroll_session
            # Recreate only the presentation in the correct native parent, so
            # the canvas clips it properly. Worker, metrics and timing persist.
            progress = self.progress.get()
            percentage = self.progress_percent.cget('text')
            download_text = self.download_count.cget('text')
            self.session_panel.destroy()
            self.build_session_panel(in_scroll=scroll_session)
            self.progress.set(progress)
            self.progress_percent.configure(text=percentage)
            self.download_count.configure(text=download_text)
            for key, label in self.metric_values.items():
                label.configure(text=str(self.latest_metrics.get(key, 0)))
            self.update_clock_labels()
            self.style_session_metrics(compact)
            if compact:
                self.session_header.pack_forget()
        if compact == self.compact_viewport:
            return
        self.compact_viewport = compact
        self.brand_image.configure(size=(36, 36) if compact else (58, 58))
        self.brand_group.grid_configure(pady=(8, 4) if compact else (16, 12))
        self.brand_title.configure(text='MusicFull Bot' if compact else 'MusicFull',
                                   font=('Segoe UI', 15 if compact else 23, 'bold'), height=20 if compact else 27)
        if compact:
            self.brand_bot.pack_forget()
            self.brand_tagline.pack_forget()
            self.sidebar_description.pack_forget()
            self.session_header.pack_forget()
        else:
            self.brand_bot.pack()
            self.brand_tagline.pack(pady=(7, 8))
            self.sidebar_description.pack(fill='x', padx=16, pady=(6, 12))
            self.session_header.pack(fill='x', before=self.session_progress_row)
        self.sidebar_status_caption.pack_configure(pady=(8, 3) if compact else (14, 4))
        self.sidebar_status_card.grid_configure(pady=(8, 10) if compact else (10, 14))
        for button in self.nav_buttons.values():
            button.configure(height=30 if compact else 44, font=('Segoe UI', 10 if compact else 11))
            button.grid_configure(pady=2 if compact else 5)
        self.style_session_metrics(compact)
        self.metric_columns = 0
        self.reflow_metrics()

    def style_session_metrics(self, compact):
        for key, icon, color, symbol, value, label, title in self.metric_parts:
            symbol.configure(image=self.make_icon(icon, color, 18 if compact else 27), width=22 if compact else 42,
                              height=20 if compact else 30)
            symbol.grid_configure(rowspan=1 if compact else 2, padx=(5, 2) if compact else (8, 4),
                                  pady=(4, 0) if compact else 7)
            value.configure(font=('Segoe UI', 14 if compact else 19, 'bold'), height=20 if compact else 25)
            value.grid_configure(padx=(0, 5) if compact else (0, 8), pady=(4, 0) if compact else (7, 0))
            label.configure(text='Meta restante' if compact and key == 'pending' else title,
                            font=('Segoe UI', 8 if compact else 9), height=14 if compact else 18,
                            anchor='center' if compact else 'w')
            label.grid_configure(column=0 if compact else 1, columnspan=2 if compact else 1,
                                  padx=5 if compact else (0, 8), pady=(0, 4) if compact else (0, 7))

    def build_session_bar(self):
        row = ctk.CTkFrame(self.content, fg_color='transparent')
        row.grid(row=3, column=0, sticky='ew', pady=(8, 0))
        self.action_row = row
        for i in range(3):
            row.grid_columnconfigure(i, weight=1, uniform='main_actions')
        self.connect_button = ActionButton(row, text='Conectar Musicful', subtitle='Conecte sua conta para começar',
                                           image=self.make_icon('link', CYAN, 28), command=self.connect,
                                           height=66, border_color='#4CD9B8', fg_color='#0C222B', hover_color='#123A3E',
                                           font=('Segoe UI', 14, 'bold'))
        self.connect_button.grid(row=0, column=0, sticky='ew', padx=(0, 10))
        self.start_button = ActionButton(row, text='Iniciar', subtitle='Gerar e baixar músicas automaticamente', subtitle_color='#073D31',
                                         image=self.make_icon('play', '#032620', 24), command=self.start,
                                         height=66, border_color='#88FFDD', fg_color='#50EEC2', hover_color='#88FFDC',
                                         text_color='#03231C', font=('Segoe UI', 15, 'bold'))
        self.start_button.grid(row=0, column=1, sticky='ew', padx=(0, 10))
        self.stop_button = ActionButton(row, text='Parar', subtitle='Interromper o processo atual', image=self.make_icon('stop', '#E8ECF6', 22),
                                        command=self.stop_execution, height=66, border_color='#754358',
                                        fg_color='#1C273B', hover_color='#303D55', font=('Segoe UI', 14, 'bold'))
        self.stop_button.grid(row=0, column=2, sticky='ew')
        self.status = ctk.CTkLabel(self.content, text='Conecte o Brave e faça login no Musicful para começar.', text_color=MUTED,
                                   anchor='w', justify='left', font=('Segoe UI', 10), wraplength=900)
        self.status.grid(row=4, column=0, sticky='ew', pady=(2, 0))
        row.bind('<Configure>', self.reflow_actions)

    def reflow_actions(self, event):
        width = self.action_row._reverse_widget_scaling(event.width)
        compact = width < 900
        for button, title, subtitle in [
            (self.connect_button, 'Conectar Musicful', 'Conecte sua conta para começar'),
            (self.start_button, 'Iniciar', 'Gerar e baixar músicas automaticamente'),
            (self.stop_button, 'Parar', 'Interromper o processo atual')]:
            button.set_compact(compact)
        self.status.configure(wraplength=max(300, width))

    def render_metrics(self, metrics):
        self.latest_metrics = dict(metrics)
        for key, label in self.metric_values.items():
            value = metrics.get(key)
            label.configure(text=str(value) if value is not None else '—')
            if key in self.sidebar_values:
                self.sidebar_values[key].configure(text=str(value) if value is not None else '—')
        if self.running_music:
            self.session_timing.observe(metrics.get('downloaded', 0), metrics.get('target', 0))
        self.update_clock_labels()

    def update_clock_labels(self):
        self.elapsed_label.configure(text='Tempo decorrido: ' + self.session_timing.elapsed_text)
        self.eta_label.configure(text='Estimativa restante: ' + self.session_timing.eta_text)

    def tick_session_clock(self):
        self.session_clock_job = None
        if self.closing:
            return
        self.update_clock_labels()
        self.session_clock_job = self.after(1000, self.tick_session_clock)

    def toggle_activity(self):
        self.activity_visible = not self.activity_visible
        if self.activity_visible:
            self.activity.pack(fill='x', pady=(4, 0))
        else:
            self.activity.pack_forget()
        self.log_toggle.configure(text='Atividade e registros  ' + ('▴' if self.activity_visible else '▾'))

    def on_prompt_modified(self, event=None):
        if not self.preview._textbox.edit_modified():
            return
        self.preview._textbox.edit_modified(False)
        if not getattr(self, '_loading_preview', False):
            self.random_each.set(False)
        self.update_prompt_count()

    def random_mode_changed(self):
        if self.random_each.get():
            self.preview_prompt()
            self.log('Sorteio por geração ativado: serão usados os prompts originais da categoria selecionada.')

    def update_prompt_count(self):
        if hasattr(self, 'prompt_count'):
            self.prompt_count.configure(text=f'{len(self.preview.get("1.0", "end-1c"))} caracteres')

    def set_quantity(self, value):
        self.quantity.delete(0, 'end')
        self.quantity.insert(0, str(value))

    def change_quantity(self, difference):
        try:
            value = max(1, int(self.quantity.get()) + difference)
        except ValueError:
            value = 1
        self.quantity.delete(0, 'end')
        self.quantity.insert(0, str(value))

    def build_library(self):
        body = ctk.CTkFrame(self.library_tab, border_width=1, border_color=BORDER, corner_radius=14)
        body.pack(fill='x', pady=(0, 12))
        self.section_heading(body, 'BIBLIOTECA DE PROMPTS', 'Organize suas ideias. Os textos originais ficam sempre sob seu controle.', 'prompt')
        self.library_list = SearchableOptionMenu(body, values=[''], command=lambda _: self.load_editor())
        self.library_list.pack(fill='x', padx=15, pady=10)
        self.editor_name = ctk.CTkEntry(body, placeholder_text='Nome curto')
        self.editor_category = ctk.CTkEntry(body, placeholder_text='Categoria principal')
        self.editor_tags = ctk.CTkEntry(body, placeholder_text='Etiquetas separadas por vírgula')
        for entry in (self.editor_name, self.editor_category, self.editor_tags):
            entry.pack(fill='x', padx=15, pady=5)
        self.editor_text = ctk.CTkTextbox(body, height=180)
        self.editor_text.pack(fill='x', padx=15, pady=5)
        self.favorite = ctk.BooleanVar()
        ctk.CTkCheckBox(body, text='Favorito', variable=self.favorite).pack(pady=10)
        row = ctk.CTkFrame(body)
        row.pack(fill='x', padx=15)
        self.library_actions = self.responsive_actions(row, [
            ('Novo', self.new_prompt), ('Salvar', self.save_prompt), ('Excluir', self.delete_prompt),
            ('Importar JSON', self.import_library), ('Exportar JSON', self.export_library)])

    def responsive_actions(self, parent, actions, danger=None):
        buttons = []
        for text, command in actions:
            buttons.append(SoftButton(parent, text=text, command=command, width=140, height=36,
                                         text_color='#EF949C' if text == danger else TEXT))
        previous_columns = [0]

        def reflow(event=None):
            width = event.width if event else parent.winfo_width()
            columns = max(1, min(len(buttons), width // 165))
            if columns == previous_columns[0]:
                return
            previous_columns[0] = columns
            for index in range(len(buttons)):
                parent.grid_columnconfigure(index, weight=1 if index < columns else 0,
                                            uniform='actions' if index < columns else '')
            for index, button in enumerate(buttons):
                button.grid(row=index // columns, column=index % columns, sticky='ew', padx=5, pady=5)
        parent.bind('<Configure>', reflow)
        reflow()
        return buttons

    def build_history(self):
        body = ctk.CTkFrame(self.history_tab, border_width=1, border_color=BORDER, corner_radius=14)
        body.pack(fill='x', pady=(0, 12))
        self.section_heading(body, 'SEU HISTÓRICO', 'Consulte seus downloads, abra os arquivos ou gerencie os registros.', 'clock')
        self.history_page = 0
        self.history_summary = ctk.CTkLabel(body, text='', text_color=MUTED)
        self.history_summary.pack(anchor='w', padx=15, pady=(12, 0))
        paging = ctk.CTkFrame(body, fg_color='transparent')
        paging.pack(fill='x', padx=10)
        self.history_previous = self.button(paging, '← Mais antigos', lambda: self.move_history(-1))
        self.history_next = self.button(paging, 'Mais recentes →', lambda: self.move_history(1))
        self.history_list = ctk.CTkOptionMenu(body, values=['Sem registros'], command=lambda _: self.show_record())
        self.history_list.pack(fill='x', padx=15, pady=10)
        self.history_detail = ctk.CTkTextbox(body, height=310)
        self.history_detail.pack(fill='both', expand=True, padx=15, pady=10)
        row = ctk.CTkFrame(body)
        row.pack(fill='x', padx=15)
        self.history_actions = self.responsive_actions(row, [
            ('Abrir áudio', lambda: self.open_record(False)), ('Abrir pasta', lambda: self.open_record(True)),
            ('Remover registro', self.remove_record), ('Excluir arquivo físico', self.delete_file)],
            danger='Excluir arquivo físico')

    def build_settings(self):
        self.brave = ctk.StringVar(value=self.store.settings.get('brave', ''))
        card = self.panel(self.settings_tab, 'Navegador Brave')
        card.pack(fill='x', pady=(0, 16))
        ctk.CTkLabel(card, text='O MusicFull encontra o Brave automaticamente. Se precisar, escolha o executável.',
                     text_color=MUTED, wraplength=580, justify='left', anchor='w').pack(fill='x', padx=18, pady=(0, 12))
        ctk.CTkEntry(card, textvariable=self.brave, height=38, placeholder_text='Detecção automática').pack(fill='x', padx=18, pady=(0, 10))
        row = ctk.CTkFrame(card, fg_color='transparent')
        row.pack(fill='x', padx=13, pady=(0, 12))
        self.button(row, 'Escolher Brave', self.choose_brave, width=150)
        self.button(row, 'Salvar configurações', self.save_settings, width=160)
        about = self.panel(self.settings_tab, 'Feito para criar')
        about.pack(fill='x', pady=(0, 16))
        ctk.CTkLabel(about, text='MusicFull Bot', font=('Segoe UI', 23, 'bold')).pack(anchor='w', padx=18, pady=(0, 6))
        ctk.CTkLabel(about, text=f'Versão {APP_VERSION} · {BUILD_ID}', text_color=MUTED,
                     font=('Segoe UI', 10)).pack(anchor='w', padx=18, pady=(0, 8))
        ctk.CTkLabel(about, text='Desenvolvedor — Sebastian Freitas', text_color=MUTED,
                     font=('Segoe UI', 13)).pack(anchor='w', padx=18, pady=(0, 20))

    def build_diagnostics(self):
        card = ctk.CTkFrame(self.diagnostic_tab, border_width=1, border_color=BORDER, corner_radius=14)
        card.pack(fill='both', expand=True, pady=(0, 12))
        self.section_heading(card, 'LOGS E DIAGNÓSTICO',
                             'Acompanhe a atividade e reúna os detalhes de um problema.', 'diagnostic')
        info = environment_info()
        summary = f"Versão {APP_VERSION} · {info.get('os', 'Windows')} · {info.get('architecture', '64 bits')}"
        ctk.CTkLabel(card, text=summary, anchor='w', text_color=CYAN,
                     font=('Segoe UI', 11, 'bold')).pack(fill='x', padx=18)
        ctk.CTkLabel(card, text=f"Build do programa: {BUILD_ID} · Build do Windows: {info.get('windows_build', '—')}",
                     anchor='w', text_color=MUTED, font=('Segoe UI', 9)).pack(fill='x', padx=18, pady=(0, 8))
        actions = ctk.CTkFrame(card, fg_color='transparent')
        actions.pack(fill='x', padx=12)
        self.diagnostic_actions = self.responsive_actions(actions, [
            ('Exportar relatório', self.export_diagnostic_report),
            ('Copiar relatório', self.copy_diagnostic_report),
            ('Atualizar', lambda: self.refresh_diagnostics(force=True))])
        self.diagnostic_feedback = ctk.CTkLabel(card, text='Exporte ou copie o relatório para compartilhar.',
                                               anchor='w', text_color=CYAN, font=('Segoe UI', 10), height=20)
        self.diagnostic_feedback.pack(fill='x', padx=18, pady=(3, 0))
        ctk.CTkLabel(card, text='O relatório reúne ambiente, sessão e registros; pode incluir os textos dos prompts usados.\n'
                     'Não anexa login, cookies nem o perfil do navegador.', justify='left', anchor='w',
                     wraplength=580, text_color=MUTED, font=('Segoe UI', 10)).pack(fill='x', padx=18, pady=(3, 10))
        filters = ctk.CTkFrame(card, fg_color='transparent')
        filters.pack(fill='x', padx=18)
        ctk.CTkLabel(filters, text='Exibir', anchor='w', text_color=MUTED,
                     font=('Segoe UI', 10)).pack(fill='x')
        self.diagnostic_level = ctk.StringVar(value='Todos')
        SearchableOptionMenu(filters, values=['Todos', 'Somente erros', 'Avisos e erros'],
                             variable=self.diagnostic_level, height=32, dynamic_resizing=False,
                             command=lambda _: self.refresh_diagnostics(force=True)).pack(fill='x')
        self.diagnostic_search = ctk.CTkEntry(filters, placeholder_text='Buscar mensagem, erro ou prompt…', height=34)
        self.diagnostic_search.pack(fill='x', pady=(8, 0))
        self.diagnostic_search.bind('<KeyRelease>', lambda event: self.refresh_diagnostics(force=True))
        self.diagnostic_summary = ctk.CTkLabel(card, text='', anchor='w', text_color=MUTED, font=('Segoe UI', 9))
        self.diagnostic_summary.pack(fill='x', padx=18, pady=(7, 3))
        self.diagnostic_text = ctk.CTkTextbox(card, height=310, font=('Consolas', 11), wrap='word')
        self.diagnostic_text.pack(fill='both', expand=True, padx=18, pady=(0, 14))
        self.diagnostic_text.configure(state='disabled')

    def diagnostic_context(self):
        prompt = self.selected_prompt()
        return {**self.latest_metrics, 'requested_quantity': self.quantity.get(),
                'selected_category': self.category.get(), 'selected_variation': self.subcategory.get(),
                'selected_prompt_id': prompt.get('id') if prompt else None,
                'running_music': self.running_music, 'busy': self.busy}

    def refresh_diagnostics(self, force=False):
        if self.closing or (not force and self.current_page != 'Diagnóstico'):
            return
        filters = (self.diagnostic_level.get(), self.diagnostic_search.get())
        revision = self.diagnostics.revision
        if not force and revision == self._diagnostic_revision and filters == self._diagnostic_filter:
            return
        self._diagnostic_revision, self._diagnostic_filter = revision, filters
        text = self.diagnostics.render(level=filters[0], query=filters[1])
        following = self.diagnostic_text.yview()[1] >= 0.98
        self.diagnostic_text.configure(state='normal')
        self.diagnostic_text.delete('1.0', 'end')
        self.diagnostic_text.insert('1.0', text)
        self.diagnostic_text.configure(state='disabled')
        if following or force:
            self.diagnostic_text.see('end')
        matched = len(self.diagnostics.snapshot(level=filters[0], query=filters[1]))
        persistence = getattr(self.diagnostics, 'persistence_error', None)
        self.diagnostic_summary.configure(text=f'{matched} registros · atualização automática' if not persistence else
                                           'Registros em memória; falha ao gravar em disco. Você ainda pode copiar ou exportar.')

    def export_diagnostic_report(self, path=None):
        if path is None:
            path = filedialog.asksaveasfilename(title='Exportar relatório de diagnóstico',
                initialfile=f'MusicFull_Diagnostico_{datetime.now():%Y-%m-%d_%H-%M-%S}.txt',
                defaultextension='.txt', filetypes=[('Relatório de texto', '*.txt')])
        if not path:
            return None
        try:
            self.diagnostics.export_report(Path(path), metrics=self.diagnostic_context())
            self.logger.info('Relatório de diagnóstico exportado.')
            self.diagnostic_feedback.configure(text='Relatório salvo. Você já pode enviá-lo para análise.')
            return Path(path)
        except Exception:
            self.logger.exception('Não foi possível exportar o relatório de diagnóstico.')
            self.refresh_diagnostics(force=True)
            messagebox.showerror('Diagnóstico', 'Não foi possível salvar o relatório. Escolha outra pasta e tente novamente.')
            return None

    def copy_diagnostic_report(self):
        try:
            report = self.diagnostics.build_report(metrics=self.diagnostic_context())
            self.clipboard_clear()
            self.clipboard_append(report)
            self.logger.info('Relatório de diagnóstico copiado.')
            self.diagnostic_feedback.configure(text='Relatório copiado. Cole o texto onde deseja enviá-lo.')
            return report
        except Exception:
            self.logger.exception('Não foi possível copiar o relatório de diagnóstico.')
            self.refresh_diagnostics(force=True)
            messagebox.showerror('Diagnóstico', 'Não foi possível copiar. Use Exportar relatório para salvar um arquivo.')
            return None

    def report_callback_exception(self, exc_type, value, traceback):
        logging.getLogger('musicfull.ui').error('Erro na interface: %s', value,
                                                exc_info=(exc_type, value, traceback))
        if hasattr(self, 'events') and not getattr(self, 'closing', False):
            self.events.put(('status', 'Ocorreu um erro na interface. Consulte Logs e diagnóstico para ver os detalhes.'))

    def pool(self):
        category = self.category.get()
        variation = self.subcategory.get()
        prompts = (self._library_by_category.get(category, ()) if variation == 'Todas as variações'
                   else self._library_by_variation.get((category, variation), ()))
        return list(prompts)

    def selected_prompt(self):
        return self.prompt_map.get(self.prompt_menu.get())

    def refresh_library(self):
        by_category, by_variation, variations = {}, {}, {}
        for prompt in self.store.library:
            category = prompt['category']
            by_category.setdefault(category, []).append(prompt)
            variation = prompt.get('subcategory')
            if variation:
                by_variation.setdefault((category, variation), []).append(prompt)
                variations.setdefault(category, {}).setdefault(variation, None)
        self._library_by_category = {name: tuple(prompts) for name, prompts in by_category.items()}
        self._library_by_variation = {key: tuple(prompts) for key, prompts in by_variation.items()}
        self._variations_by_category = {name: list(values) for name, values in variations.items()}
        self._prompt_map_cache = {}
        self._rendered_prompt_map = None
        categories = list(by_category)
        self._category_positions = {name: index for index, name in enumerate(categories)}
        current = self.category.get()
        previous = self.category_buttons
        buttons = {}
        for name in categories:
            source = CATEGORY_ASSETS.get(name, BRAND_ASSET)
            button = previous.get(name)
            if button is not None and button._source == source:
                button.update_count(len(by_category[name]))
            else:
                if button is not None:
                    button.destroy()
                button = CategoryCard(self.category_grid, name=name, count=len(by_category[name]),
                                      source=source, command=lambda category=name: self.select_category(category))
            buttons[name] = button
        for name, button in previous.items():
            if name not in buttons:
                button.destroy()
        self.category_buttons = buttons
        self.category_columns = 0
        self.category.set(current if current in categories else categories[0])
        self.category_menu.configure(values=categories)
        self.reflow_categories()
        self.refresh_prompts()
        self.library_map = self.prompt_labels(self.store.library, include_category=True)
        self.library_list.configure(values=list(self.library_map))
        self.library_list.set(next(iter(self.library_map)))
        self.load_editor()

    @staticmethod
    def prompt_labels(prompts, include_category=False):
        result = {}
        for prompt in prompts:
            base = ('★ ' if prompt.get('favorite') else '') + prompt['name']
            if prompt.get('subcategory'):
                base += ' · ' + prompt['subcategory']
            if include_category:
                base += ' · ' + prompt['category']
            label, number = base, 2
            while label in result:
                label = f'{base} ({number})'
                number += 1
            result[label] = prompt
        return result

    def refresh_prompts(self):
        category = self.category.get()
        frequency_visible = category == 'Frequências / Ambient'
        if frequency_visible != getattr(self, '_frequency_hint_visible', False):
            if frequency_visible:
                self.frequency_hint.pack(fill='x', padx=12, pady=(0, 4), before=self.prompt_selectors)
            else:
                self.frequency_hint.pack_forget()
            self._frequency_hint_visible = frequency_visible
        selected = self.category_buttons.get(category)
        previous = getattr(self, '_selected_category_card', None)
        if previous is not selected:
            if previous in self.category_buttons.values():
                previous.set_selected(False)
            if selected is not None:
                selected.set_selected(True)
            self._selected_category_card = selected
        values = ['Todas as variações'] + self._variations_by_category.get(category, [])
        if self.subcategory_menu.cget('values') != values:
            self.subcategory_menu.configure(values=values)
        if self.subcategory.get() not in values:
            self.subcategory.set(values[0])
        self.refresh_prompt_choices()

    def refresh_prompt_choices(self):
        prompts = self.pool()
        key = (self.category.get(), self.subcategory.get())
        if key not in self._prompt_map_cache:
            self._prompt_map_cache[key] = self.prompt_labels(prompts)
        self.prompt_map = self._prompt_map_cache[key]
        if self.prompt_map is not self._rendered_prompt_map:
            self.prompt_menu.configure(values=list(self.prompt_map) or ['Sem prompts nesta variação'])
            self._rendered_prompt_map = self.prompt_map
        first = next(iter(self.prompt_map), 'Sem prompts nesta variação')
        if self.prompt_menu.get() != first:
            self.prompt_menu.set(first)
        summary = f'Prompt · {len(prompts)} opções nesta seleção'
        if self.prompt_options_summary.cget('text') != summary:
            self.prompt_options_summary.configure(text=summary)
        self.preview_prompt()

    def select_category(self, category):
        self.category.set(category)
        if category in self._category_positions:
            self.category_page = self._category_positions[category] // max(2, self.category_columns)
            self.render_category_page()
        self.subcategory.set('Todas as variações')
        self.refresh_prompts()

    def preview_prompt(self):
        prompt = self.selected_prompt()
        text = prompt['styles'] if prompt else ''
        self._loading_preview = True
        if self.preview.get('1.0', 'end-1c') != text:
            self.preview.delete('1.0', 'end')
            if text:
                self.preview.insert('1.0', text)
        self.preview._textbox.edit_modified(False)
        self._loading_preview = False
        self.update_prompt_count()

    def draw(self):
        if not self.prompt_map:
            return
        self.prompt_menu.set(random.choice(list(self.prompt_map)))
        self.preview_prompt()

    def choose_folder(self):
        try:
            initial = paths.destination_dialog_directory(self.folder.get())
        except OSError:
            initial = None
        folder = filedialog.askdirectory(parent=self, initialdir=str(initial) if initial is not None else None)
        if folder:
            self.folder.set(folder)
            self.save_settings()

    def choose_brave(self):
        path = filedialog.askopenfilename(filetypes=[('Brave', 'brave.exe')])
        if path:
            self.brave.set(path)
            self.save_settings()

    def save_settings(self):
        self.store.settings.update(folder=self.folder.get(), brave=self.brave.get())
        self.store.save()

    def paint_status_dot(self):
        bright, dim = (CYAN, '#345647') if self.busy else ('#719BFF', '#344363')
        self.status_dot.configure(text_color=bright if self.busy or self.status_bright else dim)

    def animate_status(self):
        self.status_animation_job = None
        if self.closing:
            return
        self.status_bright = not self.status_bright
        self.paint_status_dot()
        self.status_animation_job = self.after(650, self.animate_status)

    def set_busy(self, value):
        self.busy = value
        self.robot_status.configure(text='Em atividade' if value else 'Aguardando')
        self.status_bright = True
        self.paint_status_dot()
        state = 'disabled' if value else 'normal'
        self.start_button.configure(state=state)
        self.connect_button.configure(state=state)
        if not value:
            self.stop_button.configure(state='normal')
            if self.running_music:
                self.session_timing.stop()
                self.running_music = False
                self.update_clock_labels()
        self.sidebar_description.configure(text='Gerando e salvando suas\nmúsicas com segurança.' if self.running_music else
                                             ('Preparando conexão\ncom o Musicful.' if value else 'Pronto para criar suas\nmúsicas no Musicful.'))

    def stop_execution(self):
        if self.closing:
            return
        if not self.worker.thread.is_alive():
            messagebox.showerror('Navegador indisponível', 'Reinicie o aplicativo para finalizar a tarefa anterior.')
            return
        self.set_busy(True)
        self.stop_button.configure(state='disabled')
        self.status.configure(text='Finalizando a tarefa. As músicas já salvas serão mantidas; depois você poderá iniciar em outra pasta.')
        self.worker.request_stop()

    def connect(self):
        if self.busy:
            return
        if not self.worker.thread.is_alive():
            messagebox.showerror('Navegador indisponível', 'Reinicie o aplicativo após instalar as dependências.')
            return
        self.save_settings()
        self.set_busy(True)
        self.status.configure(text='Abrindo Brave com perfil próprio…')
        self.worker.submit('connect', copy.deepcopy(self.store.settings))

    def start(self):
        if self.busy:
            return
        if not self.worker.thread.is_alive():
            messagebox.showerror('Navegador indisponível', 'Reinicie o aplicativo após instalar as dependências.')
            return
        try:
            quantity = int(self.quantity.get())
            if quantity < 1:
                raise ValueError('Informe uma quantidade inteira maior que zero.')
            folder = Path(self.folder.get()).expanduser()
            if not self.folder.get().strip():
                raise ValueError('Selecione uma pasta de destino existente.')
            folder = paths.prepare_default_songs_directory(folder)
            if not folder.is_dir():
                raise ValueError('Selecione uma pasta de destino existente.')
            prompt = copy.deepcopy(self.selected_prompt())
            if not prompt:
                raise ValueError('Selecione um prompt da biblioteca.')
            edited_text = self.preview.get('1.0', 'end-1c')
            if not self.random_each.get() and not edited_text.strip():
                raise ValueError('Escreva ou selecione o prompt da sua música.')
            if not self.random_each.get():
                prompt['styles'] = edited_text
            self.store.settings['quantity'] = quantity
            self.save_settings()
            options = {'quantity': quantity, 'folder': str(folder.resolve()), 'random': self.random_each.get(),
                       'pool': copy.deepcopy(self.pool()), 'prompt': prompt,
                       'downloaded_ids': [r.get('track_id') for r in self.store.history],
                       'acknowledged_ids': list(self.store.receipts)}
            self.worker.stop.clear()
            self.progress.set(0)
            self.progress_percent.configure(text='0%')
            self.session_timing.start()
            self.running_music = True
            self.update_clock_labels()
            self.set_busy(True)
            self.worker.submit('run', options)
        except Exception as error:
            if isinstance(error, ValueError):
                self.logger.warning('Início não realizado: %s', error)
            else:
                self.logger.exception('Falha ao preparar o início da execução.')
            messagebox.showerror('Não foi possível iniciar', str(error))

    def load_editor(self):
        self.editing = self.library_map.get(self.library_list.get())
        if not self.editing:
            return
        for entry, value in [(self.editor_name, self.editing['name']), (self.editor_category, self.editing['category']),
                             (self.editor_tags, ', '.join(self.editing.get('tags', [])))]:
            entry.delete(0, 'end')
            entry.insert(0, value)
        self.editor_text.delete('1.0', 'end')
        self.editor_text.insert('1.0', self.editing['styles'])
        self.favorite.set(self.editing.get('favorite', False))

    def new_prompt(self):
        self.editing = None
        self.library_list.set('Novo prompt')
        for entry in (self.editor_name, self.editor_category, self.editor_tags):
            entry.delete(0, 'end')
        self.editor_text.delete('1.0', 'end')
        self.favorite.set(False)

    def save_prompt(self):
        item = {**(self.editing or {}), 'id': self.editing['id'] if self.editing else uuid.uuid4().hex[:12],
                'name': self.editor_name.get().strip(), 'category': self.editor_category.get().strip(),
                'styles': self.editor_text.get('1.0', 'end-1c'),
                'tags': [t.strip() for t in self.editor_tags.get().split(',') if t.strip()],
                'favorite': self.favorite.get()}
        library = [p for p in self.store.library if p['id'] != item['id']] + [item]
        try:
            self.apply_library_update(library)
        except Exception as error:
            messagebox.showerror('Biblioteca', str(error))

    def apply_library_update(self, items):
        self.store.library = validate_library(items)
        try:
            self.store.save()
        finally:
            # Keep the visible/indexed local edits consistent even if another
            # instance prevents publication. Shutdown can preserve that state.
            self.refresh_library()

    def delete_prompt(self):
        if not self.editing or len(self.store.library) <= 1:
            return
        if messagebox.askyesno('Excluir prompt', 'Remover este prompt da biblioteca?'):
            try:
                self.apply_library_update([p for p in self.store.library if p['id'] != self.editing['id']])
            except Exception as error:
                messagebox.showerror('Biblioteca', str(error))

    def import_library(self):
        path = filedialog.askopenfilename(filetypes=[('Biblioteca JSON', '*.json')])
        if not path:
            return
        try:
            items = validate_library(json.loads(Path(path).read_text(encoding='utf-8')))
            if messagebox.askyesno('Importar biblioteca', 'Substituir a biblioteca atual? Exporte antes se quiser guardar uma cópia.'):
                self.apply_library_update(items)
        except Exception as error:
            messagebox.showerror('Importação', str(error))

    def export_library(self):
        path = filedialog.asksaveasfilename(defaultextension='.json', filetypes=[('JSON', '*.json')])
        if path:
            write(Path(path), self.store.library)

    def move_history(self, direction):
        self.history_page += direction
        self.refresh_history(reset=False)

    def refresh_history(self, reset=True):
        total = len(self.store.history)
        last_page = max(0, (total - 1) // 100)
        self.history_page = last_page if reset else max(0, min(self.history_page, last_page))
        start = self.history_page * 100
        records = self.store.history[start:start + 100]
        self.history_map = {f'{start + i + 1} • {r["file"]} • {r["date"]}': r for i, r in enumerate(records)}
        self.history_summary.configure(text=f'{total} downloads • página {self.history_page + 1} de {last_page + 1}')
        self.history_previous.configure(state='normal' if self.history_page else 'disabled')
        self.history_next.configure(state='normal' if self.history_page < last_page else 'disabled')
        self.history_list.configure(values=list(self.history_map) or ['Sem registros'])
        self.history_list.set(next(reversed(self.history_map), 'Sem registros'))
        self.show_record()

    def record(self):
        return self.history_map.get(self.history_list.get())

    def show_record(self):
        self.history_detail.configure(state='normal')
        self.history_detail.delete('1.0', 'end')
        record = self.record()
        if record:
            date = record.get('date', '')
            try:
                date = datetime.fromisoformat(date).strftime('%d/%m/%Y às %H:%M')
            except (ValueError, TypeError):
                pass
            text = (f"Arquivo: {record.get('file', '')}\n"
                    f"Data: {date}\n"
                    f"Categoria: {record.get('category', '')}\n\n"
                    f"Local do arquivo\n{record.get('path', '')}\n\n"
                    f"Prompt utilizado\n{record.get('prompt', '')}")
            self.history_detail.insert('1.0', text)
        else:
            self.history_detail.insert('1.0', 'Seus downloads aparecerão aqui após a primeira criação.')
        self.history_detail.configure(state='disabled')

    def open_record(self, folder):
        if self.record():
            path = Path(self.record()['path'])
            try:
                os.startfile(path.parent if folder else path)
            except OSError as error:
                messagebox.showerror('Arquivo', str(error))

    def remove_record(self):
        if self.record():
            self.store.history.remove(self.record())
            self.store.save()
            self.refresh_history()

    def delete_file(self):
        record = self.record()
        if record and messagebox.askyesno('Excluir arquivo físico', f'Excluir permanentemente este arquivo?\n{record["path"]}'):
            try:
                Path(record['path']).unlink(missing_ok=True)
                self.remove_record()
            except OSError as error:
                messagebox.showerror('Arquivo', str(error))

    def log(self, text):
        self.activity.configure(state='normal')
        self.activity.insert('end', redact_text(text) + '\n')
        line_count = int(self.activity.index('end-1c').split('.')[0])
        if line_count > 300:
            self.activity.delete('1.0', f'{line_count - 299}.0')
        self.activity.see('end')
        self.activity.configure(state='disabled')

    def poll(self, schedule=True):
        history_changed = False
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind in ('status', 'error', 'activity'):
                self.log(value)
                if kind != 'activity':
                    self.status.configure(text=value)
            if kind == 'error':
                messagebox.showerror('MusicFull Bot', value)
            if kind == 'history':
                self.store.history.append(value)
                history_changed = True
            if kind == 'metrics':
                self.render_metrics(value)
            if kind == 'progress':
                self.progress.set(value[0] / value[1])
                self.download_count.configure(text=f'{value[0]} de {value[1]} músicas baixadas')
                self.progress_percent.configure(text=f'{value[0] / value[1]:.0%}')
            if kind == 'idle':
                self.set_busy(False)
        if history_changed:
            self.store.save_history()
            self.refresh_history()
        if not self.closing:
            self.refresh_diagnostics()
        if schedule and not self.closing:
            self.poll_job = self.after(100, self.poll)

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.titlebar.stop()
        for selector in (self.category_menu, self.subcategory_menu, self.prompt_menu, self.library_list):
            selector.close_dropdown()
        self.session_timing.stop()
        for name in ('session_clock_job', 'maximize_job'):
            job = getattr(self, name, None)
            if job is not None:
                self.after_cancel(job)
                setattr(self, name, None)
        def cancel_hover(widget):
            if isinstance(widget, SoftButton):
                widget.stop_animation()
            for child in widget.winfo_children():
                cancel_hover(child)
        cancel_hover(self)
        if self.poll_job is not None:
            self.after_cancel(self.poll_job)
            self.poll_job = None
        if self.status_animation_job is not None:
            self.after_cancel(self.status_animation_job)
            self.status_animation_job = None
        self.worker.stop.set()
        self.worker.submit('close', {})
        self.status.configure(text='Encerrando navegador…')
        self.after(150, self.finish_close)

    def finish_close(self):
        if self.worker.thread.is_alive():
            self.after(150, self.finish_close)
        else:
            try:
                self.poll(schedule=False)
                self.store.save()
            except Exception as error:
                self.logger.exception('Não foi possível salvar todos os dados ao encerrar.')
                recovery = self.preserve_unsaved_state(error)
                message = ('Não foi possível salvar as alterações nos arquivos atuais.\n\n'
                           f'Uma cópia recuperável foi preservada em:\n{recovery}\n\n'
                           'Ao reabrir, confira sua biblioteca e essa cópia de recuperação.'
                           if recovery else
                           'Não foi possível salvar as alterações nem criar uma cópia de recuperação.\n\n'
                           'Confira o espaço e as permissões da pasta de dados e consulte os registros ao reabrir.')
                try:
                    messagebox.showwarning('Alterações ao encerrar', message, parent=self)
                except Exception:
                    self.logger.exception('Não foi possível apresentar o aviso de encerramento.')
            finally:
                try:
                    self.logger.info('MusicFull Bot encerrado.')
                    self.diagnostics.close()
                finally:
                    self.destroy()

    def preserve_unsaved_state(self, error):
        """Keep local edits recoverable without replacing another instance's data."""
        try:
            path = Path(getattr(self.store, '_data', DATA)) / 'recovery' / f'unsaved-{uuid.uuid4().hex}.json'
            write(path, {'version': APP_VERSION, 'build': BUILD_ID,
                         'created_at': datetime.now().astimezone().isoformat(),
                         'reason': redact_text(f'{type(error).__name__}: {error}'),
                         'library': self.store.library, 'settings': self.store.settings,
                         'history': self.store.history, 'receipts': sorted(self.store.receipts)})
            self.logger.warning('Alterações locais preservadas em uma cópia de recuperação.',
                                extra={'details': {'path': str(path)}})
            return path
        except Exception:
            self.logger.exception('Não foi possível criar a cópia de recuperação ao encerrar.')
            return None
