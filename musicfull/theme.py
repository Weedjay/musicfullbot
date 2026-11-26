import customtkinter as ctk

BG = '#070E1A'
PANEL = '#0F1A2A'
SIDEBAR = '#0A1321'
BORDER = '#26384D'
CYAN = '#50F0C2'
PINK = '#A69AF4'
TEXT = '#F0F5FF'
MUTED = '#9FB3CE'


def apply_theme():
    ctk.set_appearance_mode('dark')
    ctk.set_default_color_theme('blue')
    changes = {
        'CTk': {'fg_color': BG},
        'CTkToplevel': {'fg_color': BG},
        'CTkFrame': {'fg_color': PANEL, 'top_fg_color': PANEL, 'border_color': BORDER, 'corner_radius': 14},
        'CTkLabel': {'text_color': TEXT},
        'CTkButton': {'fg_color': '#172937', 'hover_color': '#244354', 'border_color': '#314B5C',
                      'text_color': TEXT, 'corner_radius': 10, 'border_width': 1},
        'CTkEntry': {'fg_color': '#09131D', 'border_color': '#304B5D', 'text_color': TEXT, 'corner_radius': 9},
        'CTkTextbox': {'fg_color': BG, 'border_color': BORDER, 'text_color': TEXT, 'corner_radius': 8, 'border_width': 1},
        'CTkOptionMenu': {'fg_color': '#172733', 'button_color': '#172733', 'button_hover_color': '#2A4657', 'text_color': TEXT, 'corner_radius': 9},
        'CTkCheckBox': {'fg_color': CYAN, 'hover_color': '#54C69A', 'border_color': BORDER, 'text_color': TEXT},
        'CTkProgressBar': {'fg_color': BG, 'progress_color': CYAN, 'border_color': BORDER},
        'DropdownMenu': {'fg_color': PANEL, 'hover_color': '#244354', 'text_color': TEXT},
    }
    for widget, values in changes.items():
        ctk.ThemeManager.theme[widget].update(values)
    ctk.ThemeManager.theme['CTkFont']['family'] = 'Segoe UI'
