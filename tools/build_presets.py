"""One-time extraction of the user's provided prompt specification."""
import json
import re
import sys
from pathlib import Path

source = Path(sys.argv[1]).read_text(encoding='utf-8')
categories = {'Lo-Fi': 10, 'Natal': 5, 'Ano Novo': 3, 'Halloween': 4,
              'Dia dos Namorados': 4, 'Synthwave / Terror anos 80': 1, 'Trap': 1, 'Phonk': 1}
items = []
for category, expected in categories.items():
    section = next(s for s in source.split('### Categoria: ')[1:] if s.startswith(category + ' —'))
    for match in re.finditer(r'\*\*(\d+)\. (.+?)\*\*\s*\n([^\n]+)', section):
        number, name, styles = match.groups()
        if category == 'Lo-Fi' and int(number) == 11:
            continue
        tail = section[match.end():].split('**', 1)[0]
        tags = re.search(r'Etiquetas(?: de finalidade)?: (.+)', tail)
        item = {'id': f'prompt-{len(items) + 1:02}', 'name': name, 'category': category,
                'styles': styles.strip(), 'tags': [t.strip() for t in tags.group(1).rstrip('.').split(',')] if tags else [],
                'favorite': 'NOTA 100' in tail}
        if item['favorite']:
            item['note'] = 'NOTA 100'
        items.append(item)
    assert sum(p['category'] == category for p in items) == expected, category
assert len(items) == 29
Path('presets.json').write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding='utf-8')
print('Biblioteca extraída: 29 prompts, 8 categorias.')
