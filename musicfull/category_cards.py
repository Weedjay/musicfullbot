"""Real category controls with artwork, native captions and selection states."""
import textwrap
import customtkinter as ctk
from PIL import Image, ImageDraw, ImageOps
from .theme import CYAN, TEXT, MUTED
from .visual_assets import artwork


class CategoryCard(ctk.CTkFrame):
    def __init__(self, master, name, count, source, command):
        super().__init__(master, fg_color='#101B2B', border_color='#293A51',
                         border_width=1, corner_radius=10, width=172, height=66)
        self.command = command
        self._selected = False
        self._hovered = False
        self._count = count
        self._painted_state = 'normal'
        self._source = source
        self._art_size = None
        self.grid_propagate(False)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.image_label = ctk.CTkLabel(self, text='', width=60, height=46, corner_radius=7)
        self.image_label.grid(row=0, column=0, rowspan=2, padx=(7, 8), pady=7)
        caption = name if len(name) <= 32 else name[:29].rstrip() + '…'
        caption = caption.replace(' / ', ' /\n', 1) if ' / ' in caption and len(caption) > 16 else caption
        if '\n' not in caption and len(caption) > 21:
            caption = textwrap.fill(caption, width=17, max_lines=2, placeholder='…')
        self.text_label = ctk.CTkLabel(self, text=caption, font=('Segoe UI', 10, 'bold'),
                                     text_color=TEXT, height=28, justify='left', anchor='w')
        self.text_label.grid(row=0, column=1, sticky='sew', padx=(0, 7), pady=(7, 0))
        self.count_label = ctk.CTkLabel(self, text=f'{count} prompts', font=('Segoe UI', 8),
                                      text_color=MUTED, height=14, anchor='w')
        self.count_label.grid(row=1, column=1, sticky='new', padx=(0, 7), pady=(0, 7))
        for widget in (self, self.image_label, self.text_label, self.count_label):
            widget.bind('<Button-1>', lambda event: self.invoke(), add='+')
            widget.bind('<Enter>', self._enter, add='+')
            widget.bind('<Leave>', self._leave, add='+')
            widget.configure(cursor='hand2')
        self.bind('<Configure>', self._resize, add='+')
        # Prepare the real thumbnail once, including cards on later pages.
        # Switching pages then maps existing images instead of decoding art.
        self._resize(None)

    def _resize(self, event):
        width = 60
        if width == self._art_size or not self._source:
            return
        self._art_size = width
        size = (120, 92)
        image = ImageOps.fit(artwork(self._source), size, method=Image.Resampling.LANCZOS)
        mask = Image.new('L', size)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0]-1, size[1]-1), radius=12, fill=255)
        image.putalpha(mask)
        self._image = ctk.CTkImage(image, size=(width, 46))
        self.image_label.configure(image=self._image)

    def _enter(self, event=None):
        if self._hovered:
            return
        self._hovered = True
        self._paint()

    def _leave(self, event=None):
        if not self._hovered:
            return
        if event is not None and (self.winfo_rootx() <= event.x_root < self.winfo_rootx() + self.winfo_width()
                                  and self.winfo_rooty() <= event.y_root < self.winfo_rooty() + self.winfo_height()):
            return  # Crossing the artwork/caption still leaves the pointer inside this card.
        self._hovered = False
        self._paint()

    def _paint(self):
        state = 'selected' if self._selected else ('hover' if self._hovered else 'normal')
        if state == self._painted_state:
            return
        was_selected = self._painted_state == 'selected'
        self._painted_state = state
        options = {'fg_color': '#123A38' if self._selected else ('#192A3D' if self._hovered else '#101B2B'),
                   'border_color': CYAN if self._selected else ('#486479' if self._hovered else '#293A51')}
        if was_selected != self._selected:
            options['border_width'] = 2 if self._selected else 1
        self.configure(**options)
        if was_selected != self._selected:
            self.text_label.configure(text_color=CYAN if self._selected else TEXT)
            self.count_label.configure(text_color='#96DCCB' if self._selected else MUTED)

    def set_selected(self, value):
        value = bool(value)
        if value == self._selected:
            return
        self._selected = value
        self._paint()

    def update_count(self, count):
        if count != self._count:
            self._count = count
            self.count_label.configure(text=f'{count} prompts')

    def invoke(self):
        if self.command:
            return self.command()
