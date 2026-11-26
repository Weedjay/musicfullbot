"""Build the curated 100-per-category catalog; prompts are not track titles."""
import argparse
import collections
import copy
import json
import os
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from musicfull.catalog_text import compact_prompt
from musicfull.catalog import CATALOG_CATEGORIES, FREQUENCY_REFERENCES

SOURCE = 'musicfull-studio-v2'

# Each base describes an audible arrangement; variations alter musical detail.
RELAX = [
 ('Piano suave', 'relaxing felt piano, warm pads', '52 BPM'),
 ('Piano e chuva', 'soft rain ambience, sparse felt piano, warm cello', '56 BPM'),
 ('Oceano tranquilo', 'ocean surf, mellow electric piano, airy pads', 'free tempo'),
 ('Floresta calma', 'forest ambience, soft bamboo flute, gentle harp', 'free tempo'),
 ('Violão sereno', 'nylon guitar, soft bass, brushed percussion', '64 BPM'),
 ('Harpa e cordas', 'delicate harp, slow strings, soft bell overtones', '50 BPM'),
 ('Ambient espacial', 'spacious ambient, warm synth pads, distant chimes', 'no drums'),
 ('Sono ambiente', 'deep sleep ambient, mellow drones, soft filtered noise', 'no drums'),
 ('Lo-fi tranquilo', 'relaxed lo-fi, Rhodes, dusty drums, warm bass', '68 BPM'),
 ('Minimal acústico', 'minimal ambient, gentle music box, muted piano', '48 BPM'),
]
YOGA = [
 ('Hatha suave', 'hatha yoga, bamboo flute, tanpura drone', '56 BPM'),
 ('Vinyasa flow', 'vinyasa flow, melodic handpan, light tabla', '72 BPM'),
 ('Yin restaurativo', 'yin yoga, singing bowls, spacious warm pads', 'no drums'),
 ('Saudação ao sol', 'sunrise yoga, soft zither, acoustic guitar', '64 BPM'),
 ('Respiração', 'breath-focused yoga, airy flute, sustained drone', 'free tempo'),
 ('Tigelas sonoras', 'yoga soundscape, crystal bowls, soft harmonic overtones', 'no drums'),
 ('Yoga na natureza', 'nature yoga, flowing water, bamboo flute', '60 BPM'),
 ('Yoga acústico', 'acoustic yoga, nylon guitar, delicate hand percussion', '66 BPM'),
 ('Yoga ambient', 'ambient yoga, slow synth swells, light chimes', 'no drums'),
 ('Savasana', 'savasana, distant harp, mellow pads, long quiet spaces', 'no drums'),
]
MEDITATION = [
 ('Piano contemplativo', 'mindful meditation, sparse piano, sustained strings', 'free tempo'),
 ('Zen e flauta', 'zen meditation, shakuhachi flute, soft wind ambience', 'no drums'),
 ('Tigelas e templo', 'temple meditation, singing bowls, warm low drone', 'no drums'),
 ('Drone profundo', 'deep meditation, smooth low drone, slow harmonic layers', 'no drums'),
 ('Água e silêncio', 'water meditation, gentle stream, soft mallet notes', 'free tempo'),
 ('Respiração lenta', 'breathing meditation, airy pads, soft distant flute', 'no drums'),
 ('Ambient cósmico', 'cosmic meditation, spacious synths, delicate star-like bells', 'no drums'),
 ('Sinos suaves', 'quiet meditation, soft bells, gentle organ drone', 'free tempo'),
 ('Cordas contemplativas', 'contemplative meditation, warm cello, slow string harmonics', 'no drums'),
 ('Minimal e gongos', 'minimal meditation, distant soft gongs, sparse chimes', 'no drums'),
]
JESUS = [
 ('Piano de oração', 'Christian prayer, intimate piano, warm strings', '60 BPM'),
 ('Gospel soul', 'gospel soul, Rhodes, soft organ, laid-back drums', '76 BPM'),
 ('Violão de adoração', 'Christian worship, fingerpicked guitar, soft piano', '68 BPM'),
 ('Hinos originais', 'original hymn-like melody, gentle piano, warm cello', '64 BPM'),
 ('Órgão de igreja', 'Christian church ambience, mellow organ, soft bells', 'free tempo'),
 ('Cordas de esperança', 'hopeful Christian worship, gentle strings, piano', '66 BPM'),
 ('Ambient devocional', 'devotional ambient for prayer to Jesus, airy pads, harp', 'no drums'),
 ('Piano e cello', 'reflective Christian worship, piano and cello duet', '58 BPM'),
 ('Adoração cinematográfica', 'cinematic worship, warm piano, uplifting strings, soft toms', '72 BPM'),
 ('Gospel blues', 'gentle gospel blues, clean guitar, warm organ, soft brushes', '70 BPM'),
]
MIAMI = [
 ('Synthwave 80s', '80s Miami synthwave, analog arps, pulsing bass, vintage drum machine', '105 BPM'),
 ('Pôr do sol tropical', 'tropical Miami synthpop, smooth guitar, warm synths, funky bass', '100 BPM'),
 ('Trap noturno', 'dark Miami trap, eerie synths, deep 808s, crisp hats', '140 BPM'),
 ('Miami bass', 'Miami bass electro funk, punchy 808s, bright synth stabs', '118 BPM'),
 ('Chillwave de luxo', 'Miami chillwave, mellow Rhodes, lush pads, smooth bass', '90 BPM'),
 ('G-funk clássico', '90s West Coast G-funk, whistle synth, Rhodes, laid-back drums', '94 BPM'),
 ('G-funk sombrio', 'dark West Coast G-funk, rolling bass, ominous Rhodes, tense synth lead', '96 BPM'),
 ('Funk de praia', 'Miami West Coast funk, bouncy bass, funky guitar, tropical percussion', '110 BPM'),
 ('Perseguição e ação', 'Miami chase score, aggressive funk bass, rapid arps, hard drums', '130 BPM'),
 ('Final cinematográfico', 'epic Miami G-funk, dramatic brass, analog lead, heroic guitar', '115 BPM'),
]
SOFT_VARIATIONS = [
 'C major, delicate repeating motif', 'D major, slow rising melody',
 'A minor, sparse descending notes', 'F major, open suspended chords',
 'G major, soft call-and-response', 'E minor, gentle evolving harmony',
 'D minor, spacious melodic pauses', 'E-flat major, warm sustained notes',
 'A-flat major, soft flowing arpeggios', 'B-flat major, restrained dynamics',
]
MIAMI_VARIATIONS = [
 'neon night drive, tight groove', 'sunset cruise, catchy bass hook',
 'rainy boulevard, syncopated rhythm', 'coastal freeway, rising tension',
 'palm-lined streets, bright chord stabs', 'late-night pursuit, sharp breaks',
 'ocean drive, smooth melodic hook', 'retro radio groove, tape warmth',
 'downtown lights, layered synth hooks', 'final mission, dramatic build',
]
# These two dense source entries need explicit editorial reductions so their
# Miami chase/crime identity is not traded away for an optional mix detail.
PDF_EDITORIAL_REDUCTIONS = {
    13: ('Instrumental West Coast G-funk, Miami police chase, aggressive funk bass, '
         'analog synth lead, hard hip-hop drums, tense arpeggios, action brass, 110 BPM.'),
    19: ('Instrumental West Coast G-funk, Miami crime thriller, 90s bass groove, high synth lead, '
         'vintage drums, brass stabs, suspenseful intro, explosive climax, 112 BPM.'),
}
FREQUENCIES = list(FREQUENCY_REFERENCES)
FREQUENCY_TIMBRES = [
 'soft sine-like drone, airy pads', 'warm bowl overtones, quiet piano',
 'low mellow drone, soft flute', 'gentle bell harmonics, smooth synths',
 'soft organ drone, distant harp', 'crystal bowl textures, warm strings',
 'subtle water ambience, floating pads', 'mellow pulse-free synths, soft chimes',
 'slow cello harmonics, sustained pads', 'minimal piano, delicate resonant tones',
]


def pdf_prompts(text):
    lines = text.splitlines()
    result, current, content = [], None, []
    def finish():
        if current:
            result.append({'name': current, 'styles': ' '.join(content)})
    for line in lines:
        line = line.strip()
        match = re.match(r'^\d{2}\. (.+?) \(\d+ caracteres\)$', line)
        if match:
            finish()
            current, content = match[1], []
        elif (not line or re.match(r'^\d{2} \|', line) or line.startswith('=== PAGE')
              or line.startswith('SUNO') or line.startswith('Página')):
            if current and content:
                finish()
                current, content = None, []
        elif current:
            content.append(line)
    finish()
    if len(result) != 19:
        raise ValueError(f'O PDF deve fornecer os 19 prompts inspecionados, encontrados {len(result)}.')
    return result


def make_item(code, number, category, subcategory, styles, name=None, **extra):
    return {'id': f'studio-{code}-{number:03d}', 'source_id': f'{code}-{number:03d}', 'source': SOURCE,
            'name': name or f'{subcategory} · {number % 10 or 10:02d}', 'category': category,
            'subcategory': subcategory, 'styles': compact_prompt(styles, require_instrumental=True),
            'tags': [subcategory, 'instrumental'], 'favorite': False, **extra}


def build(pdf_text):
    old = json.loads((ROOT / 'prompt_pack_2800.json').read_text(encoding='utf-8'))
    selected, edits, seen = [], [], set()
    # Ten evenly spaced examples from each of the ten original variations.
    for category in dict.fromkeys(item['category'] for item in old):
        category_items = [item for item in old if item['category'] == category]
        for subcategory in dict.fromkeys(item['subcategory'] for item in category_items):
            candidates = [item for item in category_items if item['subcategory'] == subcategory]
            ordered = candidates[::2] + candidates[1::2]
            chosen = 0
            for item in ordered:
                record = copy.deepcopy(item)
                record['styles'] = compact_prompt(item['styles'], require_instrumental=True)
                key = record['styles'].rstrip('.,;').casefold()
                if key in seen:
                    continue
                record['source'] = SOURCE
                record['previous_source'] = item['source']
                if record['styles'] != item['styles']:
                    edits.append({'id': item['id'], 'before': item['styles'], 'after': record['styles']})
                selected.append(record)
                seen.add(key)
                chosen += 1
                if chosen == 10:
                    break
            if chosen != 10:
                raise ValueError(f'Sem diversidade suficiente: {category}/{subcategory}.')

    seeds = pdf_prompts(pdf_text)
    # Indexes follow the 19 inspected PDF entries, not its repeated printed
    # section numbering. Crime G-funk stays in dark G-funk; chase/action funk
    # stays in pursuit rather than the unrelated beach-funk variation.
    assignments = [0, 1, 2, 3, 4, 8, 5, 7, 5, 6, 3, 5, 8, 6, 8, 6, 8, 9, 9]
    seed_groups = collections.defaultdict(list)
    for index, seed in enumerate(seeds):
        seed_groups[assignments[index]].append((index + 1, seed))
    for group, (subcategory, base, tempo) in enumerate(MIAMI):
        for number in range(10):
            extra = {}
            if number < len(seed_groups[group]):
                pdf_index, seed = seed_groups[group][number]
                styles = PDF_EDITORIAL_REDUCTIONS.get(pdf_index, seed['styles'])
                label = seed['name']
                extra = {'pdf_prompt': pdf_index}
            else:
                variation = MIAMI_VARIATIONS[number]
                styles, label = f'Instrumental {base}, {variation}, {tempo}.', None
            selected.append(make_item('MIA', group * 10 + number + 1, 'Miami / GTA VI', subcategory, styles, label, **extra))

    for code, category, groups, mood in [
        ('REL', 'Relaxamento', RELAX, 'calm spacious mix'),
        ('YOG', 'Yoga', YOGA, 'gentle steady flow'),
        ('MED', 'Meditação', MEDITATION, 'quiet spacious atmosphere'),
        ('JES', 'Jesus / Adoração', JESUS, 'reverent peaceful mood'),
    ]:
        for group, (subcategory, base, tempo) in enumerate(groups):
            for number, variation in enumerate(SOFT_VARIATIONS):
                text = f'Instrumental {base}, {variation}, {tempo}, {mood}.'
                selected.append(make_item(code, group * 10 + number + 1, category, subcategory, text))

    for group, frequency in enumerate(FREQUENCIES):
        for number, timbre in enumerate(FREQUENCY_TIMBRES):
            text = f'Instrumental ambient inspired by {frequency} Hz, {timbre}, slow evolving harmony, no drums, no vocals.'
            selected.append(make_item('FRQ', group * 10 + number + 1, 'Frequências / Ambient', f'{frequency} Hz', text,
                                      f'{frequency} Hz · Textura {number + 1:02d}', frequency_hz=frequency,
                                      frequency_mode='creative-reference'))

    category_order = list(CATALOG_CATEGORIES)
    selected.sort(key=lambda item: category_order.index(item['category']))
    categories = list(dict.fromkeys(item['category'] for item in selected))
    counts = collections.Counter(item['category'] for item in selected)
    if len(categories) != 20 or any(count != 100 for count in counts.values()):
        raise ValueError(f'Contagens inválidas: {counts}')
    texts = [item['styles'].rstrip('.,;').casefold() for item in selected]
    if len(texts) != len(set(texts)):
        raise ValueError('Prompts duplicados após compactação.')
    if any(len(item['styles']) > 170 or len(item['styles'].encode('utf-16-le')) // 2 > 170 for item in selected):
        raise ValueError('Prompt acima do limite.')
    result = {'id': SOURCE, 'max_characters': 170, 'per_category': 100,
              'name_role': 'preset-label',
              'categories': categories, 'prompts': selected}
    report = {'total': len(selected), 'counts': dict(counts),
              'max_characters': max(len(item['styles']) for item in selected),
              'max_utf16_units': max(len(item['styles'].encode('utf-16-le')) // 2 for item in selected),
              'source_pdf_prompts': len(seeds), 'pdf_prompts_included': sum('pdf_prompt' in item for item in selected),
              'pdf_editorial_reductions': [{'reference': number, 'before': seeds[number - 1]['styles'], 'after': text}
                                           for number, text in PDF_EDITORIAL_REDUCTIONS.items()],
              'shortened_originals': edits, 'frequency_mode': 'creative-reference',
              'instrumental_markers': sum(bool(re.search(r'\binstrumental\b', item['styles'], re.I)) for item in selected),
              'name_role': 'preset-label', 'compaction_policy': 'whole-clauses-only; anchors protected',
              'all_prompt_checks': [{'id': item['id'], 'characters': len(item['styles']),
                                     'utf16_units': len(item['styles'].encode('utf-16-le')) // 2} for item in selected]}
    return result, report


def publish_json(path, value):
    """Publish complete JSON so another reader sees either complete version."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix=path.name + '-', suffix='.tmp', delete=False) as output:
            temporary = Path(output.name)
            json.dump(value, output, ensure_ascii=False, indent=2)
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pdf-text', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=ROOT / 'prompt_catalog_v2.json')
    parser.add_argument('--report', type=Path, default=ROOT / '.test-data/catalog-studio/catalog-audit.json')
    args = parser.parse_args()
    catalog, report = build(args.pdf_text.read_text(encoding='utf-8'))
    publish_json(args.output, catalog)
    publish_json(args.report, report)
    print(json.dumps({key: value for key, value in report.items() if key not in ('all_prompt_checks', 'shortened_originals')}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
