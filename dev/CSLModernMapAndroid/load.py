import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

here = Path(__file__).resolve().parent
main = here/"build/phone"
assets = main/"assets"
pkg = 'dev.cslmodernmap.maptest'
serial = os.environ.get('ANDROID_SERIAL')
adb = ['adb.exe', '-s', serial] if serial else ['adb.exe', '-e']


def build_viewer(release, offline):
    # 保持桌面 Viewer 和依赖锁文件不变，在构建目录叠加手机端源文件。
    renderer = here.parent / 'CSLModernMapRenderer'
    build = here / 'build'
    viewer = build / 'viewer'
    viewer.mkdir(parents=True, exist_ok=True)
    for rel in ('csmodernmap/transit_badge_layout.py', 'resources/fonts/Tabler-LICENSE.txt'):
        (build / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(renderer / rel, build / rel)
    shared = renderer / 'viewer'
    for name in ('package.json', 'package-lock.json', 'index.html', 'tsconfig.json', 'vite.config.ts', 'PScript-LICENSE.txt'):
        shutil.copyfile(shared / name, viewer / name)
    for name in ('public', 'src'):
        shutil.copytree(shared / name, viewer / name, dirs_exist_ok=True)
    shutil.copytree(here / 'viewer/src', viewer / 'src', dirs_exist_ok=True)
    lock = (viewer / 'package-lock.json').read_bytes()
    stamp = viewer / 'node_modules/.cmm-lock'
    if not stamp.exists() or stamp.read_bytes() != lock:
        subprocess.run(['npm.cmd', 'ci', *offline, '--ignore-scripts', '--no-audit', '--no-fund'], cwd=viewer, check=True)
        stamp.write_bytes(lock)
    env = dict(os.environ, VITE_CSLMM_NATIVE_CHECKS='0' if release else '1')
    for task in ('typecheck', 'build'):
        subprocess.run(['npm.cmd', 'run', task], cwd=viewer, env=env, check=True)
    return viewer / 'dist'


def read(*args):
    return subprocess.check_output([*adb,*args],text=True).strip()


def run(*args, **kw):
    subprocess.run([*adb,*args],check=True,**kw)


parser = argparse.ArgumentParser()
parser.add_argument('--offline', action='store_true', help='Use only cached npm and Gradle dependencies.')
mode = parser.add_mutually_exclusive_group()
mode.add_argument('--build-only', action='store_true', help='Build the debug APK without contacting the emulator.')
mode.add_argument('--release', action='store_true', help='Build the optimized unsigned APK.')
args = parser.parse_args()
install = not (args.build_only or args.release)
if install and (read('shell', 'getprop', 'ro.kernel.qemu') != '1'
                or read('shell', 'getprop', 'sys.boot_completed') != '1'
                or int(read('shell', 'getprop', 'ro.build.version.sdk')) < 36):
    sys.exit('Start an Android 16 (API 36) or newer emulator. Set ANDROID_SERIAL to select a device.')
offline = ['--offline'] if args.offline else []
dist = build_viewer(args.release, offline)
index = (dist/'index.html').read_text(encoding="utf-8")
js = re.search(r'src="\./(assets/index-[\w-]+\.js)"',index)[1]
css = re.search(r'href="\./(assets/index-[\w-]+\.css)"',index)[1]
print('Viewer',js,css)
(assets/'assets').mkdir(parents=True, exist_ok=True)
for file in ['assets/maplibre-gl-csp-worker.js','preview-errors.js', *[p.name for p in dist.glob('*LICENSE*.txt')]]:
    shutil.copyfile(dist/file,assets/file)
for path,local in [(js,'assets/phone.js'),(css,'assets/phone.css')]:
    shutil.copyfile(dist/path,assets/local)
index=index.replace(css,'assets/phone.css')
index=index.replace(js,'boot.js').replace("connect-src 'self'", "connect-src 'self' data:; font-src 'self' data:")
js,css='assets/phone.js','assets/phone.css'
(assets/'index.html').write_text(index.replace('</head>', '<link rel="icon" href="data:,"></head>'),encoding='utf-8')
(assets/'boot.js').write_text((here/'boot.js').read_text(encoding='utf-8').replace('BUNDLE',js),encoding='utf-8')
task = ':app:assembleRelease' if args.release else ':app:assembleDebug'
subprocess.run(['gradle.bat', *offline, '--console=plain', '-p', str(here), task], check=True)
if not install:
    sys.exit(0)
run('install','-r','-t',str(here/'app/build/outputs/apk/debug/app-debug.apk'))
run('shell','am','force-stop',pkg)
run('shell','am','start','-W','-n',pkg+'/.MainActivity')
