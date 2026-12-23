"""BSR Early Access. Source and original game are read-only inputs."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


SRC = Path(__file__).resolve().parent
EXE = 'Big Scale Racing.exe'
OEM = {EXE: '9846afc0d58c2610ec2b5966c31ddf80efcbd1b94352addbcb09a1fcf13c7454',
       'bamms.dll': 'd42f46de461918eadee2daeb6ca119f63ea1c9daf4de3eb8fb7ab1fd4b8d5e26'}
PROXY = 'modmenu/target/i686-pc-windows-msvc/release/bamms.dll'
EXTRAS = ('D3D8.dll D3DCompiler_43.dll d3dcompiler_47.dll D3DImm.dll d3drm.dll '
          'DDraw.dll djoy.dll mpglib.dll unzip32.dll dgVoodoo.conf Config.ini').split()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check(source, dest):
    if os.path.lexists(dest) or source in dest.parents or SRC in dest.parents:
        raise ValueError('Wybierz nowy folder poza gra i rozpakowanym ZIP.')
    if not dest.parent.is_dir():
        raise ValueError('Brak folderu nadrzednego: ' + str(dest.parent))
    donor = source/'!Backup_oem'
    if not donor.is_dir():
        donor = source
    for name, sha in OEM.items():
        if digest(donor/name) != sha:
            raise ValueError('Nieobslugiwana wersja pliku ' + name)
    for name in ('Config.ini','djoy.dll','mpglib.dll','unzip32.dll'):
        if not (source/name).is_file():
            raise FileNotFoundError(name + ' - uruchom najpierw oryginal gry i zapisz konfiguracje.')
    data = donor/'Data'
    if not (data/'Tracks/real80_meta.fso').is_file():
        raise ValueError('Niekompletny folder Data')
    total = 0
    for base, dirs, files in os.walk(data, onerror=fail):
        for name in dirs + files:
            path = Path(base)/name
            if path.is_symlink() or path.is_junction():
                raise ValueError('Link w Data: ' + str(path))
        total += sum((Path(base)/f).stat().st_size for f in files)
    need = total*3 + 2*1024**3
    if shutil.disk_usage(dest.parent).free < need:
        raise ValueError(f'Potrzeba {need/1024**3:.1f} GB wolnego miejsca.')
    return donor


def fail(error):
    raise error


def starter(root):
    import bsrmap
    name = 'EA_Loop'
    path = bsrmap.route.destination(name)
    if not path.resolve().is_relative_to(root):
        raise ValueError('Project path')
    path.parent.mkdir(parents=True)
    layout = dict(name=name, donor='real80', width=5.0, walls=True, fence_gap=3.,
                  curbs=True, decor=dict(ads=5.,trees=12.,lamps=36.,cones=1,lights=1),
                  heights=[], racing_line=.7, max_grade=.1, gates=11, grid_marks=True,
                  shadow_test='', mountains=0, crossings=[], editor_radius=16,
                  ctrl=[[-52,-24],[52,-24],[52,17],[24,29],[-24,29],[-52,17]])
    path.write_text(json.dumps(layout), encoding='utf8')
    library = root/'CustomTracks/Library'
    library.mkdir(parents=True)
    bsrmap.export_map(path, library/(name+'.bsrmap'), dict(title=name))


def binaries(donor, root):
    import bsr_patches as patches
    shutil.copyfile(donor/EXE, root/EXE)
    shutil.copyfile(donor/'bamms.dll', root/'bamms_orig.dll')
    patches.apply_exe_patches(root,30,20,'arrows')
    patches.apply_bamms_sqrt_guard(root,True)
    if (digest(root/EXE) != '80896593e00be6147208f5a8995a06a1da1e2651761126c18c841a8c1132bbc7'
            or digest(root/'bamms_orig.dll') != '629a52e4874ba819f6facb1c917fa596b5e4dd4e6379bdf2965e864b79a2f06b'):
        raise ValueError('Weryfikacja plikow gry nie powiodla sie')


def provision(source, donor):
    root = SRC.parent
    sys.path[:0] = [str(SRC/d) for d in ('tools','preview3d','tools/racing')]
    import bsr_reverse, bsr_ai
    from PySide6.QtWidgets import QApplication
    import moderngl, numpy, glcontext
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    app = QApplication.instance() or QApplication([])
    lab = root/'BSR_Diagnostics/5X2'
    game = lab/'Game'
    (game/'Jobs/OEM5Z2').mkdir(parents=True)
    (lab/'BSR_MapCache').mkdir()
    binaries(donor, root)
    data = root/'Data'
    shutil.copytree(donor/'Data',data,copy_function=shutil.copyfile)
    backup = root/'!Backup_oem/Data'
    shutil.copytree(data,backup,copy_function=shutil.copyfile)
    bsr_ai.generate_all_ai_presets(root)
    bsr_reverse.build_permanent_reverse_tracks(root)
    shutil.copytree(data,game/'Data',copy_function=shutil.copyfile)
    for name in EXTRAS:
        if (source/name).is_file():
            shutil.copyfile(source/name,game/name)
    for name in (EXE,'bamms_orig.dll'):
        shutil.copyfile(root/name,game/name)
    shutil.copyfile(SRC/PROXY,game/'bamms.dll')
    (lab/'ea-build.sha256').write_text(digest(SRC/PROXY),encoding='ascii')
    import ea_grid
    grids = ea_grid.generate(data/'Tracks',game/'Data/Tracks')
    (lab/'grids.json').write_text(json.dumps(grids),encoding='ascii')
    (game/'e4.lab').write_bytes(b'5S4E4')
    (game/'Jobs/request').touch()
    (game/'bsr_mod.ini').write_text(
        'reverse=0\nai_difficulty=4\nstart_pos=0\nrace_mod=0\nghost=0\nelim_time=0\n'
        'class_count=9\nteam_count=1\nui_scale=0\nui_filter=1\ncam_fov=0\nlap_delta=1\n'
        'mirror=0\ngrip_hud=1\ngrip_dust=1\ntrack_info=0\ndiagnostics_level=NORMAL\ncustom=\n')
    starter(root)
    subprocess.run([sys.executable,'-B',SRC/'tools/racing/launch.py'],check=True,cwd=root)
    if not any((game/'Jobs').glob('zz*.ready')):
        raise RuntimeError('EA_Loop nie jest gotowa')
    (root/'BSR Launcher.cmd').write_text(
        '@echo off\ncd /d "%~dp0" || exit /b 1\n'
        'start "" "BSR_ModTools\\.venv\\Scripts\\pythonw.exe" -B "BSR_ModTools\\launcher\\main.py"\n')


def install(source, dest):
    if sys.version_info[:2] != (3,12) or sys.maxsize < 2**32:
        raise RuntimeError('Wymagany Python 3.12 x64.')
    if EXE.lower().encode() in subprocess.check_output(
            ['tasklist.exe','/FI','IMAGENAME eq '+EXE,'/FO','CSV','/NH']).lower():
        raise RuntimeError('Zamknij Big Scale Racing i ponow instalacje.')
    donor = check(source, dest)
    rust = Path.home()/'.cargo/bin/rustup.exe'
    if not rust.is_file():
        raise RuntimeError('Brak Rustup. Zobacz INSTALL.md.')
    subprocess.run([rust,'target','add','i686-pc-windows-msvc'],check=True)
    dest.mkdir()
    tools = dest/'BSR_ModTools'
    marker = dest/'INCOMPLETE.txt'
    marker.write_text('Instalacja nie zostala zakonczona. Zobacz install.log.')
    with (dest/'install.log').open('w',encoding='utf8') as log:
        def run(label, *args):
            print(label,flush=True)
            print(label,file=log,flush=True)
            if subprocess.run(args,cwd=tools,stdout=log,stderr=subprocess.STDOUT).returncode:
                raise RuntimeError('Blad instalacji. Sprawdz ' + str(dest/'install.log'))
        for folder in ('modmenu','launcher','preview3d','tools'):
            for path in (SRC/folder).rglob('*'):
                rel = path.relative_to(SRC)
                if set(rel.parts) & {'target','.venv','__pycache__','.git'}:
                    continue
                if path.suffix in ('.py','.rs','.def','.lock','.toml') and path.is_file():
                    (tools/rel).parent.mkdir(parents=True,exist_ok=True)
                    shutil.copyfile(path,tools/rel)
        for name in ('install_ea.py','build-preview.cmd','LICENSE','INSTALL.md','track_library.py','library_window.py'):
            shutil.copyfile(SRC/name,tools/name)
        py = tools/'.venv/Scripts/python.exe'
        run('1/4 Python',sys.executable,'-m','venv','.venv')
        run('2/4 Edytor',py,'-m','pip','install','--only-binary=:all:','PySide6-Essentials>=6.9,<7',
            'moderngl>=5.10,<6','glcontext>=3,<4','numpy>=2,<3')
        run('3/4 Kompilacja i testy', 'cmd.exe','/d','/c','build-preview.cmd')
        run('4/4 Dane gry i kontrola trasy',py,'-B','install_ea.py','--prepare',source,donor)
    marker.unlink()
    print('Gotowe. Uruchom:',dest/'BSR Launcher.cmd')


if __name__ == '__main__':
    if sys.argv[1:2] == ['--prepare']:
        if SRC.name != 'BSR_ModTools' or not (SRC.parent/'INCOMPLETE.txt').is_file():
            raise RuntimeError('Uruchom Install.cmd')
        provision(*map(Path,sys.argv[2:]))
    else:
        default = Path(os.environ['LOCALAPPDATA'])/'BSR-EarlyAccess'
        source = Path(input('Folder oryginalnej gry BSR: ').strip().strip('"')).resolve()
        target = Path(input(f'Nowy folder [Enter = {default}]: ').strip().strip('"') or default).resolve()
        install(source,target)
