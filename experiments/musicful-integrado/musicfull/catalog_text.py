"""Conservative musical-text shortening for the bundled catalog and upgrades."""
import re

MAX_PROMPT_CHARACTERS = 170


def units(text):
    return len(text.encode('utf-16-le')) // 2


def compact_prompt(text, *, require_instrumental=False):
    """Shorten complete comma-separated clauses, preserving musical anchors.

    Refuse an indivisible overlong clause rather than publishing a fragment.
    The optional Instrumental marker is for bundled factory presets only;
    personal library text is never passed through this editor automatically.
    """
    text = ' '.join(text.split()).strip().rstrip('.,;')
    if not text:
        raise ValueError('O prompt musical não pode ficar vazio.')
    if require_instrumental and not re.search(r'\binstrumental\b', text, re.I):
        text = 'Instrumental ' + text
    if max(len(text), units(text)) <= MAX_PROMPT_CHARACTERS:
        return text + '.' if max(len(text), units(text)) < MAX_PROMPT_CHARACTERS else text
    replacements = [
        ('instrumental background for studying', 'study instrumental'),
        ('instrumental background for', 'instrumental for'),
        ('laid-back live-style drum pocket', 'laid-back drums'),
        ('punchy trap drums and rolling hats', 'trap drums and hats'),
        ('loop-ready structure', 'loopable'), ('short catchy hook', 'catchy hook'),
        ('stadium-wide reverb', 'stadium reverb'), ('vintage analog tape warmth', 'tape warmth'),
        ('warm vinyl crackle', 'vinyl crackle'), ('sharp beat drop', 'sharp drop'),
        ('electronic instrumental', 'instrumental'), ('cinematic night driving', 'night driving'),
        ('soft electronic drums', 'soft drums'), ('nostalgic analog synths', 'analog synths'),
        ('gentle evolving harmony', 'evolving harmony'), ('quiet spacious atmosphere', 'quiet atmosphere'),
    ]
    for old, new in replacements:
        if max(len(text), units(text)) <= MAX_PROMPT_CHARACTERS - 1:
            break
        text = re.sub(re.escape(old), new, text, flags=re.I)
    parts = [part.strip() for part in re.split(r'[,;]', text) if part.strip()]
    has_instrumental = bool(re.search(r'\binstrumental\b', text, re.I))
    multiple_instrumental = len(re.findall(r'\binstrumental\b', text, re.I)) > 1
    seen, cleaned = set(), []
    for part in parts:
        key = part.casefold()
        if (key in seen or (has_instrumental and key == 'no vocals')
                or (multiple_instrumental and key == 'instrumental')):
            continue
        seen.add(key)
        cleaned.append(part)
    while max(len(', '.join(cleaned)), units(', '.join(cleaned))) > MAX_PROMPT_CHARACTERS - 1 and len(cleaned) > 1:
        # Genre/header, Instrumental, tempo, pitch/frequency and prohibitions
        # are anchors; remove a complete optional clause rather than any of
        # those instructions, even when the marker appears at the very end.
        protected = re.compile(
            r'\binstrumental\b|\b\d+(?:\.\d+)?\s*(?:BPM|Hz)\b|'
            r'\bno (?:drums|percussion|vocals)\b|'
            r'\b[A-G](?:[- ](?:flat|sharp)|[#b])?\s+(?:minor|major)\b', re.I)
        candidates = [index for index in range(1, len(cleaned)) if not protected.search(cleaned[index])]
        if not candidates:
            break
        def priority(index):
            value = cleaned[index].lower()
            score = 3 if re.search(r'piano|guitar|bass|drum|synth|flute|harp|organ|cello|808|brass|strings|bowls', value) else 0
            score += 1 if re.search(r'melody|motif|hook|arpeggio|harmony|chord|rhythm|groove|break|climax|intro|drop', value) else 0
            return score, -index
        removable = min(candidates, key=priority)
        cleaned.pop(removable)
    result = ', '.join(cleaned)
    if max(len(result), units(result)) > MAX_PROMPT_CHARACTERS:
        raise ValueError('O prompt exige revisão editorial: as frases musicais essenciais excedem 170 caracteres. Nenhuma frase foi cortada.')
    return result.rstrip('.') + ('.' if max(len(result), units(result)) < MAX_PROMPT_CHARACTERS else '')
