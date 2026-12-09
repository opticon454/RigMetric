"""Publication guards must inspect fixtures and redact their diagnostics."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('hygiene', ROOT / 'scripts/Test-Hygiene.py')
HYGIENE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(HYGIENE)


def test_private_addresses_and_credentials_are_reported_without_values():
    address = '.'.join(map(str, [10, 42, 7, 9]))
    credential = 'ghp_' + 'x' * 32
    for path in ['server/tests/fixture.py', 'web/package-lock.json', 'scripts/check.py']:
        findings = HYGIENE.Check_Content(path, address + '\n' + credential)
        assert len(findings) == 2
        assert all(address not in value and credential not in value for value in findings)


def test_examples_and_upstream_attribution_are_allowed():
    assert not HYGIENE.Check_Content('fixture.py', 'http://192.0.2.9 user@example.test 127.0.0.1')
    attribution = 'Author <author' + '@' + 'project.org>'
    assert not HYGIENE.Check_Content('third_party/tool/upstream/LICENSE', attribution)
    assert HYGIENE.Check_Content('docs/setup.md', attribution)


def test_private_deny_list_is_optional_and_local():
    assert HYGIENE.Check_Content('docs/setup.md', 'private-machine', ['private-machine'])
    assert not HYGIENE.Check_Content('docs/setup.md', 'private-machine')


def test_pre_push_checks_removed_values_in_earlier_outgoing_commits(tmp_path):
    import os
    import shutil
    import subprocess

    def Invoke_Git(*args):
        return subprocess.check_output(['git', *args], cwd=tmp_path, text=True)

    Invoke_Git('init', '-q')
    Invoke_Git('config', 'user.name', 'Test maintainer')
    Invoke_Git('config', 'user.email', 'maintainer@example.test')
    (tmp_path / 'scripts').mkdir()
    shutil.copy(ROOT / 'scripts/Test-Hygiene.py', tmp_path / 'scripts/Test-Hygiene.py')
    address = '.'.join(map(str, [10, 42, 7, 9]))
    fixture = tmp_path / 'fixture.txt'
    fixture.write_text(address)
    Invoke_Git('add', '.')
    Invoke_Git('-c', 'commit.gpgsign=false', 'commit', '-qm', 'fixture')
    fixture.write_text('example.test')
    Invoke_Git('add', '.')
    Invoke_Git('-c', 'commit.gpgsign=false', 'commit', '-qm', 'remove fixture')
    head = Invoke_Git('rev-parse', 'HEAD').strip()
    result = subprocess.run(
        ['bash', str(ROOT / '.githooks/pre-push')], cwd=tmp_path,
        input=f"refs/heads/main {head} refs/heads/main {'0' * 40}\n",
        text=True, capture_output=True, env=os.environ.copy())
    assert result.returncode != 0
    assert 'private network address' in result.stdout
    assert address not in result.stdout


def test_ipv6_private_networks_are_blocked_and_documentation_is_allowed():
    private = 'fd' + '42::1'
    link_local = 'fe' + '80::1'
    assert HYGIENE.Check_Content('fixture.txt', private)
    assert HYGIENE.Check_Content('fixture.txt', link_local)
    assert not HYGIENE.Check_Content('fixture.txt', '2001:db8::1 ::1')


def test_new_branch_excludes_history_already_on_the_actual_destination(tmp_path):
    import os
    import shutil
    import subprocess

    def Invoke_Git(*args):
        return subprocess.check_output(['git', *args], cwd=tmp_path, text=True)

    Invoke_Git('init', '-q')
    Invoke_Git('config', 'user.name', 'Test maintainer')
    Invoke_Git('config', 'user.email', 'maintainer@example.test')
    (tmp_path / 'scripts').mkdir()
    shutil.copy(ROOT / 'scripts/Test-Hygiene.py', tmp_path / 'scripts/Test-Hygiene.py')
    fixture = tmp_path / 'fixture.txt'
    fixture.write_text('.'.join(map(str, [10, 42, 7, 9])))
    Invoke_Git('add', '.')
    Invoke_Git('-c', 'commit.gpgsign=false', 'commit', '-qm', 'existing private fixture')
    remote = tmp_path / 'destination.git'
    subprocess.run(['git', 'clone', '--bare', str(tmp_path), str(remote)], check=True, capture_output=True)
    fixture.write_text('example.test')
    Invoke_Git('add', 'fixture.txt')
    Invoke_Git('-c', 'commit.gpgsign=false', 'commit', '-qm', 'new clean change')
    tools = tmp_path / 'tools'
    tools.mkdir()
    docker = tools / 'docker'
    docker.write_text('#!/bin/sh\necho "1 commits scanned."\n')
    docker.chmod(0o755)
    env = {**os.environ, 'PATH': str(tools) + os.pathsep + os.environ['PATH']}
    head = Invoke_Git('rev-parse', 'HEAD').strip()
    result = subprocess.run(
        ['bash', str(ROOT / '.githooks/pre-push'), 'origin', str(remote)], cwd=tmp_path,
        input=f"refs/heads/feature {head} refs/heads/feature {'0' * 40}\n",
        text=True, capture_output=True, env=env)
    assert result.returncode == 0, result.stdout + result.stderr


def test_pre_push_gives_the_scanner_a_linked_worktrees_git_directory_and_rejects_an_empty_scan(tmp_path):
    """Issue 131: from a linked worktree Gitleaks could not find the repository, scanned nothing and still exited 0."""
    import os
    import shutil
    import subprocess

    main = tmp_path / 'main'
    main.mkdir()

    def Invoke_Git(*args, cwd=main):
        return subprocess.check_output(['git', *args], cwd=cwd, text=True)

    Invoke_Git('init', '-q')
    Invoke_Git('config', 'user.name', 'Test maintainer')
    Invoke_Git('config', 'user.email', 'maintainer@example.test')
    (main / 'scripts').mkdir()
    shutil.copy(ROOT / 'scripts/Test-Hygiene.py', main / 'scripts/Test-Hygiene.py')
    (main / 'file.txt').write_text('example.test')
    Invoke_Git('add', '.')
    Invoke_Git('-c', 'commit.gpgsign=false', 'commit', '-qm', 'first')
    linked = tmp_path / 'linked'
    Invoke_Git('worktree', 'add', '-q', '-b', 'topic', str(linked))
    (linked / 'file.txt').write_text('example.test again')
    Invoke_Git('add', '.', cwd=linked)
    Invoke_Git('-c', 'commit.gpgsign=false', 'commit', '-qm', 'second', cwd=linked)
    head = Invoke_Git('rev-parse', 'HEAD', cwd=linked).strip()
    common = os.path.realpath(main / '.git')
    tools = tmp_path / 'tools'
    tools.mkdir()
    docker = tools / 'docker'
    stdin = f"refs/heads/topic {head} refs/heads/topic {'0' * 40}\n"

    def Push(output, *args):
        docker.write_text(f'#!/bin/sh\necho "$@" > {tmp_path}/docker-args\n{output}\n')
        docker.chmod(0o755)
        return subprocess.run(['bash', str(ROOT / '.githooks/pre-push'), *args], cwd=linked, input=stdin, text=True, capture_output=True,
                              env={**os.environ, 'PATH': str(tools) + os.pathsep + os.environ['PATH']})

    ok = Push('echo "1 commits scanned."')
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert f'{common}:{common}:ro' in (tmp_path / 'docker-args').read_text()   # the shared Git directory is mounted where the worktree's .git file points
    empty = Push('echo "scanned ~0 bytes"')
    assert empty.returncode != 0 and 'scanned no commits' in empty.stderr
    Invoke_Git('branch', 'side', 'HEAD~1', cwd=linked)   # a push of a merge commit alone has no diff, so scanning nothing is correct
    Invoke_Git('checkout', '-q', 'side', cwd=linked)
    (linked / 'other.txt').write_text('example.test')
    Invoke_Git('add', '.', cwd=linked)
    Invoke_Git('-c', 'commit.gpgsign=false', 'commit', '-qm', 'side', cwd=linked)
    Invoke_Git('checkout', '-q', 'topic', cwd=linked)
    remote = tmp_path / 'destination.git'   # already holds the side commit, as a real destination would
    subprocess.run(['git', 'init', '-q', '--bare', str(remote)], check=True)
    Invoke_Git('push', '-q', str(remote), 'side', cwd=linked)
    Invoke_Git('-c', 'commit.gpgsign=false', 'merge', '-q', '--no-ff', '-m', 'merge side', 'side', cwd=linked)
    merged = Invoke_Git('rev-parse', 'HEAD', cwd=linked).strip()
    stdin = f"refs/heads/topic {merged} refs/heads/topic {head}\n"
    only_merge = Push('echo "scanned ~0 bytes"', 'origin', str(remote))
    assert only_merge.returncode == 0, only_merge.stdout + only_merge.stderr
