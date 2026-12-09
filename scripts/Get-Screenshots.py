"""Capture pages of a running RigMetric server for the documentation, with private identifiers blurred.

Usage: python3 scripts/Get-Screenshots.py <base-url> <out-dir> name=/path [name=/path#full ...]

Everything matching a line of scripts/.hygiene-private (or RM_PRIVATE), an IPv4 address or a MAC address is blurred
in text, chart labels and form fields. The script refuses to run without that list, so it never saves unblurred
host names. RM_USER and RM_PASS sign in on a multi-user or shared-password server; RM_WIDTH (default 1600) and
RM_SCHEME (dark or light, default dark) change the capture.
"""
import os
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BLUR = """(source) => {
  const re = new RegExp(source, 'gi');
  const hit = (text) => { re.lastIndex = 0; return re.test(text) };
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const nodes = [];
  while (walker.nextNode()) if (hit(walker.currentNode.nodeValue)) nodes.push(walker.currentNode);
  for (const node of nodes) {
    const parent = node.parentElement;
    if (!parent) continue;
    if (parent instanceof SVGElement) { parent.style.filter = 'blur(0.45em)'; continue; }   // chart labels
    const frag = document.createDocumentFragment();
    const text = node.nodeValue;
    let last = 0;
    re.lastIndex = 0;
    for (const m of text.matchAll(re)) {
      const span = document.createElement('span');
      span.textContent = m[0];
      span.style.filter = 'blur(0.45em)';   // scales with the font, so large headings stay unreadable
      frag.append(text.slice(last, m.index), span);
      last = m.index + m[0].length;
    }
    frag.append(text.slice(last));
    node.replaceWith(frag);
  }
  for (const el of document.querySelectorAll('input, textarea, select'))
    if (hit([el.value, ...Array.from(el.selectedOptions || [], o => o.text)].join(' '))) el.style.filter = 'blur(5px)';
}"""


def Get_PrivatePattern() -> str:
    private = Path(os.environ.get('RM_PRIVATE', Path(__file__).with_name('.hygiene-private')))
    if not private.exists():
        sys.exit(f'{private} not found: refusing to capture without the private identifier list')
    patterns = [line for line in private.read_text().splitlines() if line.strip()]
    if os.environ.get('RM_USER'):
        patterns.append(re.escape(os.environ['RM_USER']))
    patterns += [r'\b(?:\d{1,3}\.){3}\d{1,3}\b', r'\b[0-9a-f]{2}(?::[0-9a-f]{2}){5}\b']
    return '|'.join(f'(?:{p})' for p in patterns)


def Save_Screenshots(base: str, out: Path, pages: list[str]) -> None:
    private = Get_PrivatePattern()
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(viewport={'width': int(os.environ.get('RM_WIDTH', '1600')), 'height': 900},
                                      color_scheme=os.environ.get('RM_SCHEME', 'dark'), locale='en-AU')
        if os.environ.get('RM_USER') or os.environ.get('RM_PASS'):
            r = context.request.post(f'{base}/api/auth/login', data={'username': os.environ.get('RM_USER', ''), 'password': os.environ.get('RM_PASS', '')})
            if not r.ok and r.status != 409:   # 409: an open-access server has no sign-in
                sys.exit(f'sign-in failed: HTTP {r.status}')
        page = context.new_page()
        for spec in pages:
            name, target = spec.split('=', 1)
            full = target.endswith('#full')
            page.goto(base + target.removesuffix('#full'), wait_until='networkidle')
            page.wait_for_timeout(2500)   # charts animate in after the data arrives
            page.evaluate(BLUR, private)
            page.wait_for_timeout(300)
            page.screenshot(path=str(out / f'{name}.png'), full_page=full)
            print('saved', out / f'{name}.png')
        browser.close()


if __name__ == '__main__':
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    Save_Screenshots(sys.argv[1].rstrip('/'), Path(sys.argv[2]), sys.argv[3:])
