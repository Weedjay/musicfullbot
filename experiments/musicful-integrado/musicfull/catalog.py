"""Validated studio presets and a one-time, recoverable library refresh."""
import collections
import copy

from . import storage
from .catalog_text import MAX_PROMPT_CHARACTERS, compact_prompt, units

CATALOG_ID = 'musicfull-studio-v2'
CATALOG_FILE = 'prompt_catalog_v2.json'
EXTRA_PACK_ID = 'musicfull-gym-comedy-v1'
EXTRA_PACK_FILE = 'prompt_pack_gym_comedy.json'
EXTRA_CATEGORIES = ('GYM / Motivação', 'Funny / Comedy')
RETIREMENT_ID = 'musicfull-retire-valentine-v1'
RETIRED_CATEGORIES = ('Dia dos Namorados',)
PROMPTS_PER_CATEGORY = 100
CATALOG_CATEGORIES = (
    'Lo-Fi', 'Natal', 'Ano Novo', 'Halloween', 'Dia dos Namorados',
    'Synthwave / Terror anos 80', 'Trap', 'Phonk', 'Drill / UK / New York',
    'Basquete / NBA', 'NFL / Super Bowl', 'Futebol', 'Trap Faroeste',
    'Soul / R&B / Jazz', 'Miami / GTA VI', 'Relaxamento', 'Frequências / Ambient',
    'Yoga', 'Meditação', 'Jesus / Adoração',
)
FREQUENCY_REFERENCES = (174, 244, 285, 396, 432, 528, 639, 741, 823, 963)


def load_catalog():
    catalog = storage.read(storage.ROOT / CATALOG_FILE, {})
    if (not isinstance(catalog, dict) or catalog.get('id') != CATALOG_ID
            or catalog.get('max_characters') != MAX_PROMPT_CHARACTERS
            or catalog.get('per_category') != PROMPTS_PER_CATEGORY):
        raise ValueError('Metadados do catálogo Studio inválidos.')
    items = storage.validate_library(catalog.get('prompts', []))
    categories = catalog.get('categories')
    counts = collections.Counter(item['category'] for item in items)
    if (not isinstance(categories, list) or not all(isinstance(name, str) for name in categories)
            or len(categories) != 20 or len(set(categories)) != 20
            or set(categories) != set(CATALOG_CATEGORIES)
            or set(categories) != set(counts) or len(items) != 2000
            or any(value != PROMPTS_PER_CATEGORY for value in counts.values())):
        raise ValueError('O catálogo Studio deve conter 20 categorias com 100 prompts cada.')
    source_ids, pdf_references = set(), []
    subcategories = collections.defaultdict(collections.Counter)
    for item in items:
        if (item.get('source') != CATALOG_ID or not isinstance(item.get('subcategory'), str)
                or not item['subcategory'].strip() or item.get('favorite') is not False
                or not all(isinstance(tag, str) for tag in item.get('tags', []))):
            raise ValueError('Registro inválido no catálogo Studio.')
        if max(len(item['styles']), units(item['styles'])) > MAX_PROMPT_CHARACTERS:
            raise ValueError('Os prompts do catálogo devem ter até 170 caracteres UTF-16.')
        source_id = item.get('source_id')
        if (not isinstance(source_id, str) or not source_id.strip() or source_id in source_ids
                or item['id'] not in {'dropbot-' + source_id, 'studio-' + source_id}):
            raise ValueError('Identificação inválida no catálogo Studio.')
        source_ids.add(source_id)
        subcategories[item['category']][item['subcategory']] += 1
        if 'pdf_prompt' in item:
            reference = item['pdf_prompt']
            if (type(reference) is not int or not 1 <= reference <= 19
                    or item['category'] != 'Miami / GTA VI'):
                raise ValueError('Referência PDF inválida no catálogo Studio.')
            pdf_references.append(reference)
        if item['category'] == 'Frequências / Ambient':
            frequency = item.get('frequency_hz')
            if (type(frequency) is not int or frequency not in FREQUENCY_REFERENCES
                    or item.get('frequency_mode') != 'creative-reference'
                    or item['subcategory'] != f'{frequency} Hz'
                    or f'{frequency} Hz' not in item['styles']):
                raise ValueError('Referência criativa de frequência inválida no catálogo Studio.')
        elif 'frequency_hz' in item or 'frequency_mode' in item:
            raise ValueError('Metadados de frequência fora da categoria Ambient.')
    if any(len(groups) != 10 or set(groups.values()) != {10} for groups in subcategories.values()):
        raise ValueError('Cada categoria deve conter 10 variações com 10 prompts distintos.')
    if sorted(pdf_references) != list(range(1, 20)):
        raise ValueError('O catálogo deve preservar exatamente as 19 referências do PDF.')
    return items


def load_extra_pack():
    """Validate the additive 200-prompt pack without changing Studio v2."""
    pack = storage.read(storage.ROOT / EXTRA_PACK_FILE, {})
    if (not isinstance(pack, dict) or pack.get('id') != EXTRA_PACK_ID
            or pack.get('max_characters') != MAX_PROMPT_CHARACTERS
            or pack.get('categories') != list(EXTRA_CATEGORIES)):
        raise ValueError('Metadados do pacote GYM e Comedy inválidos.')
    items = storage.validate_library(pack.get('prompts', []))
    counts = collections.Counter(p['category'] for p in items)
    if len(items) != 200 or counts != collections.Counter({c: 100 for c in EXTRA_CATEGORIES}):
        raise ValueError('GYM e Comedy devem conter 100 prompts em cada categoria.')
    groups = collections.defaultdict(collections.Counter)
    for item in items:
        code = 'GYM' if item['category'] == EXTRA_CATEGORIES[0] else 'FUN'
        number = item.get('pack_number')
        if (type(number) is not int or not 1 <= number <= 100
                or item.get('source') != EXTRA_PACK_ID
                or item.get('source_id') != f'{code}-{number:03d}'
                or item['id'] != f'studio-{code}-{number:03d}'
                or item.get('favorite') is not False
                or not isinstance(item.get('subcategory'), str) or not item['subcategory'].strip()
                or not all(isinstance(tag, str) for tag in item.get('tags', []))):
            raise ValueError('Identificação inválida no pacote GYM e Comedy.')
        text = item['styles']
        if (max(len(text), units(text)) > MAX_PROMPT_CHARACTERS
                or 'instrumental' not in text.casefold() or 'no vocals' not in text.casefold()):
            raise ValueError('Cada prompt GYM e Comedy deve ser instrumental e ter até 170 caracteres UTF-16.')
        groups[item['category']][item['subcategory']] += 1
    if any(len(group) != 5 or set(group.values()) != {20} for group in groups.values()):
        raise ValueError('Cada nova categoria deve conter 5 variações de 20 prompts.')
    return items


def append_extra_pack(existing):
    """Append once; preserve edits, imported records and explicit choices."""
    result = copy.deepcopy(existing)
    ids = {item['id'] for item in result}
    texts = {storage.normalized_prompt(item['styles']) for item in result}
    for item in load_extra_pack():
        text = storage.normalized_prompt(item['styles'])
        if item['id'] not in ids and text not in texts:
            result.append(copy.deepcopy(item))
            ids.add(item['id'])
            texts.add(text)
    return storage.validate_library(result)


def retire_categories(existing):
    """Remove the explicitly retired category; Store archives prior bytes."""
    return storage.validate_library([copy.deepcopy(item) for item in existing
                                     if item['category'] not in RETIRED_CATEGORIES])


def refresh_library(existing, applied):
    """Replace factory entries, retaining personal edits and favorite choices.

    A byte-exact backup is made by Store before publishing. Personal entries
    are additional to the 100 factory presets; they are never deleted to meet
    a factory quota. An existing factory favorite displaces a nonfavorite.
    """
    if CATALOG_ID in applied:
        return storage.validate_library(copy.deepcopy(existing))
    defaults = copy.deepcopy(storage.load_default_library())
    historical = storage.load_default_library(legacy_catalog=True)
    originals = {item['id']: item for item in historical}
    personal, factory, favorites = [], [], []
    for item in existing:
        if item['category'] in RETIRED_CATEGORIES:
            continue
        original = originals.get(item['id'])
        compared = (set(item) | set(original or {})) - {'favorite'}
        unchanged = original is not None and all(item.get(key) == original.get(key) for key in compared)
        if unchanged:
            factory.append(item)
            if item.get('favorite'):
                favorites.append(item)
        else:
            personal.append(copy.deepcopy(item))

    personal_ids = {item['id'] for item in personal}
    personal_texts = {storage.normalized_prompt(item['styles']) for item in personal}
    known_ids = {item['id'] for item in existing}
    old_pack_was_installed = storage.PROMPT_PACK_ID in applied
    favorite_ids = {item['id'] for item in favorites}
    selected = []
    for item in defaults:
        if item['id'] in personal_ids or storage.normalized_prompt(item['styles']) in personal_texts:
            continue
        if old_pack_was_installed and item['id'] in originals and item['id'] not in known_ids:
            continue  # Respect a prior removal or replacement import.
        item['favorite'] = item['id'] in favorite_ids
        selected.append(item)

    selected_ids = {item['id']: item for item in selected}
    selected_texts = {storage.normalized_prompt(item['styles']): item for item in selected}
    category_counts = collections.Counter(item['category'] for item in selected)

    def remove_factory(record):
        selected.remove(record)
        selected_ids.pop(record['id'])
        selected_texts.pop(storage.normalized_prompt(record['styles']))
        category_counts[record['category']] -= 1

    def preserve_favorite(old):
        # A favorite that converges on another shortened text stays an exact
        # personal copy. Explicit choices can exceed the 100-factory quota.
        if old['id'] in personal_ids:
            return
        text = storage.normalized_prompt(old['styles'])
        collision = selected_texts.get(text)
        if collision:
            remove_factory(collision)
            if collision.get('favorite'):
                preserve_favorite(originals[collision['id']])
        personal.append(copy.deepcopy(old))
        personal_ids.add(old['id'])
        personal_texts.add(text)

    def add_factory(old):
        record = copy.deepcopy(old)
        record.update(source=CATALOG_ID, styles=compact_prompt(record['styles'], require_instrumental=True))
        record.setdefault('subcategory', 'Referências clássicas')
        if record['id'] in selected_ids or record['id'] in personal_ids:
            return
        text = storage.normalized_prompt(record['styles'])
        if text in personal_texts:
            if record.get('favorite'):
                preserve_favorite(old)
            return
        collision = selected_texts.get(text)
        if collision:
            if not record.get('favorite'):
                return
            if collision.get('favorite'):
                preserve_favorite(old)
                return
            remove_factory(collision)
        if category_counts[record['category']] >= PROMPTS_PER_CATEGORY:
            category_items = [item for item in selected if item['category'] == record['category']]
            replaceable = [item for item in category_items if not item.get('favorite')
                           and item.get('subcategory') == record.get('subcategory')]
            replaceable = replaceable or [item for item in category_items if not item.get('favorite')]
            if not replaceable:
                # More than 100 explicit favorites are personal choices.
                if record.get('favorite'):
                    preserve_favorite(old)
                return
            remove_factory(replaceable[-1])
        selected.append(record)
        selected_ids[record['id']] = record
        selected_texts[text] = record
        category_counts[record['category']] += 1

    for item in favorites:
        add_factory(item)
    # Fill gaps left by removed IDs using other available original variations.
    for item in factory:
        if category_counts[item['category']] < PROMPTS_PER_CATEGORY:
            add_factory(item)
    return storage.validate_library(personal + selected)
