"""Install the engine and cmm entry points for development and packaged apps."""
from pathlib import Path
from shlex import quote
import json
import plistlib
import shutil
import sys


def install_version(app, repo):
    version = json.loads((repo / 'version.json').read_text())
    plist_path = app / 'Contents/Info.plist'
    plist = plistlib.loads(plist_path.read_bytes())
    plist['CFBundleShortVersionString'] = version['assembly_version'].rsplit('.', 1)[0]
    plist['CFBundleVersion'] = version['assembly_version']
    plist['CSLModernMapVersion'] = version.get('macos_version', version['version'])
    plist_path.write_bytes(plistlib.dumps(plist))
    return version


def install_launchers(app, repo, python=None):
    resources = app / 'Contents/Resources'
    engine = resources / 'engine'
    for path, command in ((engine / 'run-engine', 'engine'), (resources / 'cmm', 'cli')):
        script = '#!/bin/bash\nset -euo pipefail\n'
        if python is None:
            relative = '' if path.parent == engine else '/../Resources/engine'
            script += f'ENGINE_DIR="$(cd "$(dirname "$0"){relative}" && pwd)"\n'
            script += 'export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1\nunset PYTHONPATH PYTHONHOME\n'
            entry = '"$ENGINE_DIR/python/bin/python3.13" "$ENGINE_DIR/project/dev/CSLModernMapRenderer/main.py"'
        else:
            entry = quote(python) + ' ' + quote(str(repo / 'dev/CSLModernMapRenderer/main.py'))
        path.write_text(script + f'exec {entry} {command} "$@"\n')
        path.chmod(0o755)
    # Keep the script in Resources so signing does not depend on extended attributes.
    cli = app / 'Contents/MacOS/cmm'
    cli.unlink(missing_ok=True)
    cli.symlink_to('../Resources/cmm')
    shutil.copy2(repo / 'docs/CLI.md', resources / 'CLI.md')
    (resources / 'examples').mkdir(exist_ok=True)
    shutil.copy2(repo / 'examples/cli-lines.cmm', resources / 'examples')


if __name__ == '__main__':
    app, repo = Path(sys.argv[1]), Path(sys.argv[2])
    install_version(app, repo)
    install_launchers(app, repo, sys.argv[3])
