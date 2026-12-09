"""Write the docs/ folder as GitHub wiki pages. docs/ stays the source: the web app bundles it, so edit it there.

Usage: python3 scripts/Convert-DocsToWiki.py <docs-dir> <wiki-dir> <blob-url>
  blob-url is where other repository files are linked, for example https://github.com/owner/repo/blob/main

index.md becomes Home.md and the sidebar. Links to other pages lose their .md; links to any other file point at
the repository. Wiki pages that no longer have a source file are removed.
"""
import posixpath
import re
import sys
from pathlib import Path

LINK = re.compile(r'(\]\()([^)\s]+)(\))')
FOOTER = 'This wiki is generated from the [docs folder]({blob}/docs) on every change to `main`. Edit the files there, not here.\n'


def Convert_Link(target: str, blob: str) -> str:
    if re.match(r'[a-z][a-z0-9+.-]*:|#', target, re.I):   # absolute URL, mailto: or an anchor on the same page
        return target
    path, hash_, anchor = target.partition('#')
    if '/' not in path and path.endswith('.md'):
        page = 'Home' if path == 'index.md' else path.removesuffix('.md')
        return page + hash_ + anchor
    return f'{blob}/{posixpath.normpath(posixpath.join("docs", path))}' + hash_ + anchor


def Convert_Page(text: str, blob: str) -> str:
    return LINK.sub(lambda m: m[1] + Convert_Link(m[2], blob) + m[3], text)


def Write_Wiki(docs: Path, wiki: Path, blob: str) -> None:
    wanted = {'_Sidebar.md', '_Footer.md'}
    for source in sorted(docs.glob('*.md')):
        name = 'Home.md' if source.name == 'index.md' else source.name
        text = Convert_Page(source.read_text(), blob)
        (wiki / name).write_text(text)
        wanted.add(name)
        if name == 'Home.md':   # the sidebar is the index without its title and introduction
            sections = text.split('\n## ', 1)
            (wiki / '_Sidebar.md').write_text('## ' + sections[1] if len(sections) == 2 else text)
    (wiki / '_Footer.md').write_text(FOOTER.format(blob=blob))
    for stale in wiki.glob('*.md'):
        if stale.name not in wanted:
            stale.unlink()


if __name__ == '__main__':
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    Write_Wiki(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3].rstrip('/'))
