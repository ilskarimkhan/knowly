# Build from repository root: pyinstaller --clean desktop/knowly.spec
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

root = Path(SPECPATH).parent
a = Analysis([str(root / 'desktop/entrypoint.py')], pathex=[str(root)],
             binaries=[], datas=[(str(root / 'app'), 'app')],
             hiddenimports=collect_submodules('app') + collect_submodules('keyring.backends') + collect_submodules('sqlcipher3'),
             hookspath=[], hooksconfig={}, runtime_hooks=[], excludes=[])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='knowly', debug=False,
          bootloader_ignore_signals=False, strip=False, upx=False, console=True)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='knowly')
