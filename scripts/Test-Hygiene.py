#!/usr/bin/env python3
"""Check tracked files without embedding anyone's private identifiers in the rules."""
import ipaddress
import os
import re
import subprocess
from pathlib import Path


def Check_Content(path, content, private_patterns=()):
    findings = []
    for number, line in enumerate(content.splitlines(), 1):
        reasons = []
        for value in re.findall(r'(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])', line):
            try:
                address = ipaddress.ip_address(value)
            except ValueError:
                continue
            networks = ((0x0a000000, 8), (0xac100000, 12), (0xc0a80000, 16), (0x64400000, 10))
            if any(address in ipaddress.ip_network(network) for network in networks):
                reasons.append('private network address')
        for value in re.findall(r'(?<![A-Za-z0-9])(?:[A-Fa-f0-9]{0,4}:){2,}[A-Fa-f0-9]{0,4}', line):
            try:
                address = ipaddress.ip_address(value)
            except ValueError:
                continue
            if address.version == 6 and (address in ipaddress.ip_network((0xfc << 120, 7)) or address.is_link_local):
                reasons.append('private network address')
        if re.search(r'(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16}|sk-(?:proj-)?[A-Za-z0-9_-]{32,})', line):
            reasons.append('credential-shaped value')
        if re.search(r'-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----|' + 'op:' + '//' , line):
            reasons.append('private key or secret-store reference')
        if re.search(r'(?:/home|/Users)/(?!(?:user|runner|example)(?:/|\b))[A-Za-z0-9_.-]+/', line):
            reasons.append('personal home path')
        if not re.match(r'third_party/[^/]+/upstream/', path):
            for domain in re.findall(r'[\w.+-]+@([A-Za-z][\w.-]*\.[A-Za-z]{2,})', line):
                if not (domain in ('example.com', 'example.org', 'example.net') or domain.endswith(('.test', '.example', '.invalid'))):
                    reasons.append('non-example email address')
        if '/upstream/' not in path and any(re.search(pattern, line, re.IGNORECASE) for pattern in private_patterns):
            reasons.append('local private deny-list match')
        if reasons:
            findings.append(f'{path}:{number}: {", ".join(sorted(set(reasons)))}')
    return findings


def Invoke_Check():
    root = Path(__file__).resolve().parent.parent
    private_file = root / 'scripts/.hygiene-private'
    private_patterns = private_file.read_text().splitlines() if private_file.exists() else []
    private_patterns = [value for value in private_patterns if value.strip()]
    revision = os.environ.get('HYGIENE_REVISION')
    command = ['git', 'ls-tree', '-r', '-z', '--name-only', revision] if revision else ['git', 'ls-files', '-z']
    files = subprocess.check_output(command, cwd=root).decode().split('\0')
    findings = []
    for name in filter(None, files):
        try:
            content = (subprocess.check_output(['git', 'show', f'{revision}:{name}'], cwd=root).decode()
                       if revision else (root / name).read_text())
        except UnicodeError:
            continue
        findings.extend(Check_Content(name, content, private_patterns))
    if findings:
        print('\n'.join(findings))
        raise SystemExit(1)
    print('hygiene check passed')


if __name__ == '__main__':
    Invoke_Check()
