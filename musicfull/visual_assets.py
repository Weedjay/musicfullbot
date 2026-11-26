"""Artwork cropped from the supplied MusicFull PNG kit; no embedded UI labels.

Coordinates are native source pixels (left, top, right, bottom).
The supplied ZIP remains unchanged. Navigation glyphs are drawn by the UI so
their labels, active states and scaling remain native widgets.
"""
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageOps

from .storage import ROOT


ASSET_ROOT = ROOT / 'assets' / 'premium'
CATEGORY_ASSETS = {
    'Lo-Fi': 'category_lofi_v2.png',
    'Natal': 'category_natal_v2.png',
    'Ano Novo': 'category_ano_novo_v2.png',
    'Halloween': 'category_halloween_v2.png',
    'Synthwave / Terror anos 80': 'category_synthwave_v2.png',
    'Trap': 'category_trap_v2.png',
    'Phonk': 'category_phonk_v2.png',
    'Drill / UK / New York': 'category_drill_v2.png',
    'Basquete / NBA': 'category_basketball_v2.png',
    'NFL / Super Bowl': 'category_american_football_v2.png',
    'Futebol': 'category_football_v2.png',
    'Trap Faroeste': 'category_western_v2.png',
    'Soul / R&B / Jazz': 'category_soul_jazz_v2.png',
    'Miami / GTA VI': 'category_miami_v2.png',
    'Relaxamento': 'category_relax_v2.png',
    'Frequências / Ambient': 'category_frequency_v2.png',
    'Yoga': 'category_yoga_v2.png',
    'Meditação': 'category_meditation_v2.png',
    'Jesus / Adoração': 'category_jesus_v2.png',
    'GYM / Motivação': 'category_gym_v1.png',
    'Funny / Comedy': 'category_comedy_v1.png',
}
BRAND_ASSET = 'brand_wave.png'
HERO_ASSET = 'hero_headphones.png'
SOURCE_CROPS = {
    'category_phonk.png': ('componentes/categoria_phonk.png', (20, 49, 168, 134)),
    'category_lofi.png': ('componentes/categoria_lofi.png', (25, 49, 170, 134)),
    'category_ano_novo.png': ('componentes/categoria_ano_novo.png', (27, 49, 173, 134)),
    'category_halloween.png': ('componentes/categoria_halloween.png', (30, 49, 174, 134)),
    'category_synthwave.png': ('componentes/categoria_synthwave.png', (26, 49, 173, 134)),
    'category_natal.png': ('componentes/categoria_natal.png', (25, 49, 171, 134)),
    'category_namorados.png': ('componentes/categoria_namorados.png', (32, 49, 179, 134)),
    'category_trap.png': ('componentes/categoria_trap.png', (27, 49, 173, 134)),
    BRAND_ASSET: ('icones/icone_aplicativo.png', (94, 86, 309, 287)),
    HERO_ASSET: ('paineis/banner_cabecalho.png', (1220, 40, 1385, 237)),
}
ASSET_NAMES = frozenset(SOURCE_CROPS) | frozenset(CATEGORY_ASSETS.values())


def asset_path(name: str) -> Path:
    """Resolve a known artwork name in source and PyInstaller distributions."""
    if name not in ASSET_NAMES:
        raise ValueError(f'Arte desconhecida: {name}')
    return ASSET_ROOT / name


@lru_cache(maxsize=64)
def artwork(name: str, size: tuple[int, int] | None = None) -> Image.Image:
    """Return cached RGBA pixels, optionally cropped to fill a display size.

    Consumers should not mutate the cached image; copy it before compositing.
    CTkImage can consume the original directly for high-DPI scaling.
    """
    with Image.open(asset_path(name)) as source:
        image = source.convert('RGBA')
    if size is not None:
        image = ImageOps.fit(image, size, method=Image.Resampling.LANCZOS)
    return image
