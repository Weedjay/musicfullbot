"""Build a source ZIP without environments, caches, sessions or credentials."""
from pathlib import Path
import zipfile

root = Path(__file__).resolve().parent.parent
directories = ['musicfull', 'assets', 'tests', 'tools']
files = ['main.py', 'presets.json', 'prompt_pack_2800.json', 'prompt_catalog_v2.json', 'prompt_pack_gym_comedy.json', 'musicful_selectors.json', 'requirements.txt',
         'requirements-lock.txt', 'INSTALAR_DEPENDENCIAS.bat', 'ABRIR_MUSICFULL.bat',
         'GERAR_EXE.bat', 'GERAR_VERSAO_RAPIDA.bat', 'MusicFullBot.spec', 'MusicFullBotFast.spec',
         'LEIA-ME.md', 'VALIDACAO.md', 'MUSICFUL_FLUXO.md', 'VERSAO_PROFISSIONAL.md']
with zipfile.ZipFile(root / 'MusicFullBot_PREVIA.zip', 'w', zipfile.ZIP_DEFLATED) as archive:
    for name in files:
        archive.write(root / name, name)
    for name in directories:
        for path in (root / name).rglob('*'):
            if (path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc'
                    and not path.name.startswith('original_') and path.name != 'ORIGEM.md'):
                archive.write(path, path.relative_to(root))
print('MusicFullBot_PREVIA.zip atualizado.')
