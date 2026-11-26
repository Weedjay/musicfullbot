"""Convert and audit the supplied DropBot pack without changing prompt text.

This tool handles library data only. References to the old Musicful "Styles"
field in the source document do not configure the application's editor mode.
The application continues to generate with Simple and Instrumental enabled.
"""
import argparse
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
SOURCE = 'dropbot-2800-v1'
MAX_CHARACTERS = 200
EXPECTED_PER_CATEGORY = 200
CATEGORY_NAMES = {
    'trap': 'Trap',
    'drill': 'Drill / UK / New York',
    'nba': 'Basquete / NBA',
    'nfl': 'NFL / Super Bowl',
    'soccer': 'Futebol',
    'western': 'Trap Faroeste',
    'phonk': 'Phonk',
    'lofi': 'Lo-Fi',
    'christmas': 'Natal',
    'newyear': 'Ano Novo',
    'halloween': 'Halloween',
    'synthhorror': 'Synthwave / Terror anos 80',
    'romance': 'Dia dos Namorados',
    'soul': 'Soul / R&B / Jazz',
}


def normalized_text(text):
    """Match the app's duplicate-text comparison without changing the text."""
    return ' '.join(text.strip().rstrip(',').split()).casefold()


def utf16_length(text):
    """Count the units used by browser textarea maxlength attributes."""
    return len(text.encode('utf-16-le')) // 2


def required_text(item, key, context):
    value = item.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{context}: campo {key!r} precisa conter texto.')
    return value


def convert_pack(document):
    """Validate all 2,800 records and return app-format items plus an audit.

    Any overlong prompt is rejected with its ID for an explicit editorial
    review. Never silently cut a musical phrase, BPM or Instrumental marker.
    """
    if not isinstance(document, dict) or not isinstance(document.get('categories'), list):
        raise ValueError('Esperado JSON do pacote com uma lista categories.')
    categories = document['categories']
    if len(categories) != len(CATEGORY_NAMES):
        raise ValueError(f'Esperadas {len(CATEGORY_NAMES)} categorias; recebidas {len(categories)}.')

    items, checks, category_checks = [], [], []
    seen_categories, seen_ids, seen_texts = set(), set(), {}
    for category in categories:
        if not isinstance(category, dict):
            raise ValueError('Categoria precisa ser um objeto JSON.')
        category_id = required_text(category, 'id', 'Categoria')
        if category_id not in CATEGORY_NAMES or category_id in seen_categories:
            raise ValueError(f'Categoria desconhecida ou repetida: {category_id!r}.')
        seen_categories.add(category_id)
        prompts = category.get('prompts')
        if not isinstance(prompts, list) or len(prompts) != EXPECTED_PER_CATEGORY:
            raise ValueError(f'{category_id}: esperados {EXPECTED_PER_CATEGORY} prompts.')
        if category.get('count') != len(prompts):
            raise ValueError(f'{category_id}: count diverge da quantidade real de prompts.')
        canonical_name = CATEGORY_NAMES[category_id]
        subcategories = {}

        for position, prompt in enumerate(prompts, start=1):
            if not isinstance(prompt, dict):
                raise ValueError(f'{category_id}, posição {position}: prompt precisa ser objeto JSON.')
            source_id = required_text(prompt, 'id', f'{category_id}, posição {position}')
            if source_id in seen_ids:
                raise ValueError(f'ID repetido: {source_id!r}.')
            seen_ids.add(source_id)
            name = required_text(prompt, 'title', source_id)
            subcategory = required_text(prompt, 'subcategory', source_id)
            styles = required_text(prompt, 'prompt', source_id)
            characters, units = len(styles), utf16_length(styles)
            if characters > MAX_CHARACTERS or units > MAX_CHARACTERS:
                raise ValueError(
                    f'{source_id}: {characters} caracteres/{units} unidades UTF-16; '
                    f'limite {MAX_CHARACTERS}. Revisão explícita necessária: '
                    'não foi aplicado corte automático.'
                )
            if prompt.get('characters') != characters:
                raise ValueError(f'{source_id}: characters diverge da contagem real ({characters}).')
            comparison = normalized_text(styles)
            if comparison in seen_texts:
                raise ValueError(f'Texto duplicado: {source_id} e {seen_texts[comparison]}.')
            seen_texts[comparison] = source_id
            item = {
                'id': f'dropbot-{source_id}',
                'source_id': source_id,
                'source': SOURCE,
                'name': name,
                'category': canonical_name,
                'subcategory': subcategory,
                'styles': styles,
                'tags': [subcategory],
                'favorite': False,
            }
            if 'reference_adapted' in prompt:
                if not isinstance(prompt['reference_adapted'], bool):
                    raise ValueError(f'{source_id}: reference_adapted precisa ser booleano.')
                item['reference_adapted'] = prompt['reference_adapted']
            items.append(item)
            subcategories[subcategory] = subcategories.get(subcategory, 0) + 1
            checks.append({
                'id': item['id'],
                'source_id': source_id,
                'characters': characters,
                'utf16_units': units,
                'text_preserved': True,
                'shortened': False,
            })
        category_checks.append({
            'source_id': category_id,
            'category': canonical_name,
            'count': len(prompts),
            'subcategories': subcategories,
        })

    expected_total = len(CATEGORY_NAMES) * EXPECTED_PER_CATEGORY
    metadata = document.get('metadata', {})
    if not isinstance(metadata, dict):
        raise ValueError('metadata precisa ser um objeto JSON.')
    expected_metadata = {
        'total_categories': len(CATEGORY_NAMES),
        'prompts_per_category': EXPECTED_PER_CATEGORY,
        'total_prompts': expected_total,
        'max_prompt_characters': MAX_CHARACTERS,
    }
    for key, expected in expected_metadata.items():
        if metadata.get(key) != expected:
            raise ValueError(f'metadata.{key}: esperado {expected!r}.')

    report = {
        'source': SOURCE,
        'total_prompts': len(items),
        'categories': category_checks,
        'max_allowed_characters': MAX_CHARACTERS,
        'min_characters': min(check['characters'] for check in checks),
        'max_characters': max(check['characters'] for check in checks),
        'max_utf16_units': max(check['utf16_units'] for check in checks),
        'over_limit': 0,
        'shortened': 0,
        'duplicate_ids': 0,
        'duplicate_texts': 0,
        'texts_preserved': len(items),
        'per_prompt': checks,
    }
    return items, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path, help='JSON original Musicful_DropBot_2800_Prompts.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'prompt_pack_2800.json')
    parser.add_argument('--report', type=Path, default=ROOT / '.test-data' / 'prompts-2800' / 'import-report.json')
    args = parser.parse_args()
    paths = [path.resolve() for path in (args.input, args.output, args.report)]
    if len(set(paths)) != 3:
        parser.error('Entrada, saída e relatório precisam ter caminhos diferentes.')
    try:
        original = args.input.read_bytes()
        items, report = convert_pack(json.loads(original.decode('utf-8-sig')))
        output = (json.dumps(items, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
        report.update({
            'input_file': str(args.input.resolve()),
            'input_sha256': hashlib.sha256(original).hexdigest(),
            'output_file': str(args.output.resolve()),
            'output_sha256': hashlib.sha256(output).hexdigest(),
        })
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(output)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    except (OSError, ValueError, UnicodeError) as error:
        parser.error(str(error))
    print(f'Pacote validado: {len(items)} prompts; {len(CATEGORY_NAMES)} categorias; '
          f'máximo {report["max_characters"]} caracteres; nenhum texto alterado.')


if __name__ == '__main__':
    main()
