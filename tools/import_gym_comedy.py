"""Validate the supplied JSON/TXT pair and build an additive factory pack."""
import argparse
import collections
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from musicfull.catalog import EXTRA_CATEGORIES, EXTRA_PACK_ID, EXTRA_PACK_FILE
from musicfull.catalog_text import units
from musicfull.storage import write, validate_library

SOURCES = (
    ('Gym Motivation', 'gym_motivation_100.txt', EXTRA_CATEGORIES[0], 'GYM', ['gym', 'workout', 'fitness']),
    ('Funny Comedy Meme Music', 'funny_comedy_meme_100.txt', EXTRA_CATEGORIES[1], 'FUN', ['funny', 'comedy', 'meme']),
)


def convert(source):
    data = json.loads(source.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict) or data.get('total') != 200 or data.get('max_characters') != 170:
        raise ValueError('O JSON deve declarar 200 prompts e limite de 170 caracteres.')
    categories = data.get('categories', [])
    if len(categories) != 2 or {c.get('name') for c in categories} != {c[0] for c in SOURCES}:
        raise ValueError('Categorias de origem inesperadas.')
    indexed = {c['name']: c for c in categories}
    items, checks, hashes = [], [], {source.name: hashlib.sha256(source.read_bytes()).hexdigest()}
    for label, filename, category, code, tags in SOURCES:
        group = indexed[label]
        prompts = group.get('prompts', [])
        if group.get('total') != 100 or len(prompts) != 100:
            raise ValueError(f'{label} deve conter 100 prompts.')
        txt = source.parent / filename
        lines = [line.strip() for line in txt.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
        if lines != [p.get('prompt') for p in prompts]:
            raise ValueError(f'O TXT {filename} não corresponde ao JSON.')
        hashes[filename] = hashlib.sha256(txt.read_bytes()).hexdigest()
        counters = collections.Counter()
        for index, entry in enumerate(prompts, 1):
            text, subcategory = entry.get('prompt'), entry.get('subcategory')
            if (type(entry.get('id')) is not int or entry['id'] != index
                    or not isinstance(text, str) or not text.strip() or not text.isascii()
                    or type(entry.get('characters')) is not int or entry['characters'] != len(text)
                    or max(len(text), units(text)) > 170
                    or 'instrumental' not in text.casefold() or 'no vocals' not in text.casefold()
                    or not isinstance(subcategory, str) or not subcategory.strip()):
                raise ValueError(f'Prompt inválido: {label} #{index}.')
            counters[subcategory] += 1
            items.append({'id': f'studio-{code}-{index:03d}', 'source_id': f'{code}-{index:03d}',
                          'source': EXTRA_PACK_ID, 'pack_number': index,
                          'name': f'{subcategory} · {counters[subcategory]:02d}',
                          'category': category, 'subcategory': subcategory,
                          'styles': text, 'tags': ['instrumental', *tags], 'favorite': False})
            checks.append({'id': items[-1]['id'], 'characters': len(text), 'utf16_units': units(text),
                           'txt_matches_json': True, 'text_preserved': True})
        if len(counters) != 5 or set(counters.values()) != {20}:
            raise ValueError(f'{label} deve conter 5 subestilos de 20 prompts.')
    validate_library(items)
    pack = {'id': EXTRA_PACK_ID, 'max_characters': 170, 'name_role': 'preset-label',
            'categories': list(EXTRA_CATEGORIES), 'source_sha256': hashes, 'prompts': items}
    report = {'total': len(items), 'counts': dict(collections.Counter(p['category'] for p in items)),
              'min_characters': min(len(p['styles']) for p in items),
              'max_characters': max(len(p['styles']) for p in items),
              'unchanged_prompts': len(items), 'shortened_prompts': 0,
              'source_sha256': hashes, 'checks': checks}
    return pack, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--output', type=Path, default=ROOT / EXTRA_PACK_FILE)
    parser.add_argument('--report', type=Path, default=ROOT / '.test-data/gym-comedy/import-audit.json')
    args = parser.parse_args()
    pack, report = convert(args.source)
    write(args.output, pack)
    write(args.report, report)
    print(json.dumps({k: v for k, v in report.items() if k != 'checks'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
