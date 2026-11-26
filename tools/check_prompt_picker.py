"""Exercise the compact virtual picker, without Musicful or personal data."""
import sys
import tkinter as tk
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from musicfull.theme import apply_theme
from musicfull.selectors import SearchableOptionMenu


def main():
    apply_theme()
    root = tk.Tk()
    root.geometry('1600x700')
    selected = []
    values = [f'Opção {index:04d} · Natal Lo-Fi' for index in range(2829)]
    picker = SearchableOptionMenu(root, values=values, command=selected.append, height=38)
    picker.pack(fill='x', padx=20, pady=30)
    root.update()
    try:
        picker.set(values[-1])
        picker._open_dropdown_menu()
        root.update()
        popup = picker._popup
        assert picker._option_list.size() == 2829
        assert picker._option_list.get(picker._option_list.curselection()) == values[-1]
        assert popup.winfo_rootx() >= picker.winfo_vrootx()
        assert popup.winfo_rooty() >= picker.winfo_vrooty()
        assert popup.winfo_rootx() + popup.winfo_width() <= picker.winfo_vrootx() + picker.winfo_vrootwidth()
        assert popup.winfo_rooty() + popup.winfo_height() <= picker.winfo_vrooty() + picker.winfo_vrootheight()
        assert popup.winfo_width() <= picker._px(560), 'Wide controls must open a compact popup.'
        assert picker._option_list._visible_rows <= 10, 'Render only the visible rows.'
        assert len(picker._option_list.find_all()) < 110, 'Do not draw 2829 canvas rows.'
        assert not selected, 'Opening a picker must not change the prompt.'
        picker._search_entry.insert(0, 'opcao 0279 natal')
        picker._filter_options()
        assert picker._option_list.size() == 1
        assert picker._option_list.get(0) == values[279]
        assert picker.get() == values[-1]
        assert not selected, 'Searching must not invoke the command.'
        picker._search_entry.event_generate('<Return>')
        root.update()
        assert picker.get() == values[279]
        assert selected == [values[279]]
        assert picker._popup is None

        picker._open_dropdown_menu()
        root.update()
        picker.configure(values=['Café Soul', 'Piano de Natal'])
        assert picker._option_list.size() == 2
        picker._search_entry.insert(0, 'cafe')
        picker._filter_options()
        assert picker._filtered_values == ['Café Soul']
        picker._search_entry.delete(0, 'end')
        picker._search_entry.insert(0, 'sem resultado')
        picker._filter_options()
        assert picker._option_list.size() == 0
        picker._accept_popup_selection()
        assert picker._popup is not None
        picker._popup.event_generate('<Escape>')
        root.update()
        assert picker._popup is None
        assert selected == [values[279]], 'Cancel must preserve the previous selection.'

        picker.configure(values=[f'Variação {index}' for index in range(11)])
        picker._open_dropdown_menu()
        root.update()
        assert picker._popup.winfo_width() <= picker._px(560)
        assert picker._option_list._visible_rows <= 10
        original_height = picker._popup.winfo_height()
        picker._search_entry.insert(0, 'Variação 10')
        picker._filter_options()
        root.update()
        assert picker._popup.winfo_height() < original_height, 'Search should compact the popup.'
        picker._search_entry.delete(0, 'end')
        picker._filter_options()
        picker._option_list.selection_set(0)
        picker._option_list.move_selection(10)
        assert picker._option_list.curselection() == (10,)
        picker._option_list.event_generate('<Return>')
        root.update()
        assert picker.get() == 'Variação 10'

        long_label = 'Piano instrumental com melodia e variação ' * 8
        picker.configure(values=[long_label])
        picker._open_dropdown_menu()
        root.update()
        picker._accept_popup_selection()
        assert picker.get() == long_label, 'Visual ellipsis must never shorten the chosen label.'

        picker._open_dropdown_menu()
        root.update()
        picker.configure(state='disabled')
        assert picker._popup is None
        picker._open_dropdown_menu()
        assert picker._popup is None
        picker.configure(state='normal')
        picker._open_dropdown_menu()
        root.update()
        popup = picker._popup
        picker.destroy()
        assert picker._popup is None and not popup.winfo_exists()
        print('Picker aprovado: 2829 opções virtuais, popup compacto, busca sem acentos, teclado, texto exato e encerramento.')
    finally:
        root.destroy()


if __name__ == '__main__':
    main()
