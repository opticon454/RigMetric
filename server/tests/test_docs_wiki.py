import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('wiki', ROOT / 'scripts/Convert-DocsToWiki.py')
wiki = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(wiki)
BLOB = 'https://github.com/o/r/blob/main'


def test_links():
    page = wiki.Convert_Page(
        '[a](agent.md) [b](tests.md#speed) [c](index.md) [d](../deploy/x.json) [e](images/y.png) '
        '[f](https://example.com/z.md) [g](#here) [h](mailto:a@b)', BLOB)
    assert page == (f'[a](agent) [b](tests#speed) [c](Home) [d]({BLOB}/deploy/x.json) [e]({BLOB}/docs/images/y.png) '
                    '[f](https://example.com/z.md) [g](#here) [h](mailto:a@b)')


def test_write_wiki(tmp_path):
    docs, out = tmp_path / 'docs', tmp_path / 'wiki'
    docs.mkdir()
    out.mkdir()
    (docs / 'index.md').write_text('# Docs\n\nIntro.\n\n## Start\n\n- [Agent](agent.md)\n')
    (docs / 'agent.md').write_text('# Agent\n')
    (out / 'removed.md').write_text('old')
    (out / '.git').mkdir()
    wiki.Write_Wiki(docs, out, BLOB)
    assert sorted(p.name for p in out.iterdir()) == ['.git', 'Home.md', '_Footer.md', '_Sidebar.md', 'agent.md']
    assert (out / '_Sidebar.md').read_text() == '## Start\n\n- [Agent](agent)\n'
    assert 'docs folder' in (out / '_Footer.md').read_text()
