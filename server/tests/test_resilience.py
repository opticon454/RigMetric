"""Changes must not break what is already running: a stable API path, web assets that outlive an update, and migrations that old code can still use."""
import os
import re
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from app import main
from app.main import Archive_Assets

@pytest.fixture
def web(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '60')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '60')
    with TestClient(main.Create_App()) as client:
        yield client


MIGRATIONS = Path(__file__).resolve().parent.parent / 'migrations'

# Expand then contract: a release may add tables, columns and indexes, but may not remove or reshape what the previous release still reads.
# A statement that must do so (the later "contract" release) carries the marker `-- contract` on the same line.
DESTRUCTIVE = [
    (re.compile(r'\bDROP\s+(TABLE|COLUMN|INDEX|CONSTRAINT|TYPE|SCHEMA)\b', re.I), 'drops something the previous release may still use'),
    (re.compile(r'\bRENAME\b', re.I), 'renames something the previous release may still use'),
    (re.compile(r'\bALTER\s+COLUMN\s+\w+\s+(SET\s+DATA\s+)?TYPE\b', re.I), 'changes a column type'),
    (re.compile(r'\bALTER\s+COLUMN\s+\w+\s+SET\s+NOT\s+NULL\b', re.I), 'makes an existing column required'),
    (re.compile(r'\bADD\s+COLUMN\s+(?!IF\s+NOT\s+EXISTS\s+)?\w+\s+[^,;]*\bNOT\s+NULL\b(?![^,;]*\bDEFAULT\b)', re.I), 'adds a required column without a default'),
    (re.compile(r'\bTRUNCATE\b', re.I), 'empties a table'),
]


def Find_Destructive(sql):
    """Return (line number, reason, line) for each statement that would break the previous release, unless marked `-- contract`."""
    found = []
    for number, line in enumerate(sql.splitlines(), 1):
        code = line.split('--', 1)[0]
        if '-- contract' in line:
            continue
        for pattern, reason in DESTRUCTIVE:
            if pattern.search(code):
                found.append((number, reason, line.strip()))
    return found


def test_every_migration_is_safe_for_the_previous_release():
    problems = []
    for f in sorted(MIGRATIONS.glob('*.sql')):
        problems += [(f.name, *p) for p in Find_Destructive(f.read_text())]
    assert not problems, f'migrations must only add (mark a deliberate contract step with "-- contract"): {problems}'


def test_the_lint_flags_destructive_changes_and_honours_the_marker():
    assert Find_Destructive('ALTER TABLE t DROP COLUMN x;')
    assert Find_Destructive('ALTER TABLE t RENAME COLUMN a TO b;')
    assert Find_Destructive('ALTER TABLE t ALTER COLUMN a TYPE bigint;')
    assert Find_Destructive('ALTER TABLE t ALTER COLUMN a SET NOT NULL;')
    assert Find_Destructive('ALTER TABLE t ADD COLUMN a integer NOT NULL;')
    assert not Find_Destructive('ALTER TABLE t ADD COLUMN a integer NOT NULL DEFAULT 0;')
    assert not Find_Destructive('ALTER TABLE t ADD COLUMN a integer;')
    assert not Find_Destructive('CREATE TABLE t (a integer NOT NULL);')
    assert not Find_Destructive('ALTER TABLE t DROP COLUMN x; -- contract: nothing reads it since 0.5')
    assert not Find_Destructive('-- ALTER TABLE t DROP COLUMN x;')


def test_the_versioned_api_path_is_an_alias(web):
    plain, versioned = web.get('/api/hosts'), web.get('/api/v1/hosts')
    assert plain.status_code == versioned.status_code == 200
    assert plain.json() == versioned.json()
    assert web.get('/api/v1/tests').json() == web.get('/api/tests').json()   # a second route, to show it is not a one-off


def test_archived_assets_outlive_an_update_and_old_ones_are_pruned(tmp_path):
    current, archive = tmp_path / 'assets', tmp_path / 'archive'
    current.mkdir()
    (current / 'app-aaa.js').write_text('one')
    assert Archive_Assets(current, str(archive), 30) == archive
    assert (archive / 'app-aaa.js').read_text() == 'one'
    # an update replaces the build; the old file is still served from the archive
    (current / 'app-aaa.js').unlink()
    (current / 'app-bbb.js').write_text('two')
    Archive_Assets(current, str(archive), 30)
    assert (archive / 'app-aaa.js').exists() and (archive / 'app-bbb.js').exists()
    # a file no longer in the build is dropped once it is older than the keep window; one in the build never is
    old = time.time() - 40 * 86400
    os.utime(archive / 'app-aaa.js', (old, old))
    os.utime(archive / 'app-bbb.js', (old, old))
    Archive_Assets(current, str(archive), 30)
    assert not (archive / 'app-aaa.js').exists() and (archive / 'app-bbb.js').exists()
    assert Archive_Assets(current, '', 30) is None


def test_an_unusable_archive_folder_does_not_stop_the_server(tmp_path):
    current = tmp_path / 'assets'
    current.mkdir()
    (current / 'app-aaa.js').write_text('one')
    blocker = tmp_path / 'a-file'
    blocker.write_text('not a folder')
    assert Archive_Assets(current, str(blocker / 'archive'), 30) is None   # the production crash: the container could not write the folder
