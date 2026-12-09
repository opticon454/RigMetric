import pathlib
import shutil
import subprocess

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / 'scripts/Get-ChangedAreas.sh'


def _git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t', *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.mark.parametrize('changed, server, agent', [
    ('web/src/pages/Recommendations.tsx', 'true', 'false'),
    ('docs/index.md', 'true', 'false'),
    ('agent/main.go', 'true', 'true'),
    ('scripts/Convert-DocsToWiki.py', 'true', 'false'),
    ('CHANGELOG.md', 'false', 'false'),
    ('deploy/Dockerfile.server', 'false', 'false'),
])
def test_changed_areas(tmp_path, changed, server, agent):
    (tmp_path / 'scripts').mkdir()
    shutil.copy(SCRIPT, tmp_path / 'scripts/Get-ChangedAreas.sh')
    _git(tmp_path, 'init', '-q')
    _git(tmp_path, 'add', '.')
    _git(tmp_path, 'commit', '-qm', 'base')
    before = _git(tmp_path, 'rev-parse', 'HEAD')
    (tmp_path / changed).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / changed).write_text('x')
    _git(tmp_path, 'add', '.')
    _git(tmp_path, 'commit', '-qm', 'change')
    run = lambda *a: subprocess.run(['bash', str(tmp_path / 'scripts/Get-ChangedAreas.sh'), *a], check=True, capture_output=True, text=True).stdout.split()
    assert run('push', before) == [f'server={server}', f'agent={agent}']
    # No usable base: everything runs.
    assert run('push', '0' * 40) == ['server=true', 'agent=true']
    assert run('workflow_dispatch', '') == ['server=true', 'agent=true']
