# -*- mode: python ; coding: utf-8 -*-
# Reuse the same modules and assets; only the portable layout differs.
from pathlib import Path
FAST_BUILD = True
shared_spec = Path(SPECPATH) / 'MusicFullBot.spec'
exec(compile(shared_spec.read_text(encoding='utf-8'), str(shared_spec), 'exec'))
