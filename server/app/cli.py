"""Command line helpers: `python -m app.cli migrate | import | create-host | create-user | set-password`."""
import argparse
import asyncio
import getpass
import json
import os
import secrets
import sys

from . import db, importer
from .auth import Check_PasswordRules, Get_TokenHash, Hash_Password
from .config import Get_DatabaseUrl


async def Run(args):
    url = Get_DatabaseUrl()
    if args.command == 'migrate':
        print('applied:', await db.Invoke_Migrations(url) or 'nothing to do')
        return 0
    await db.Invoke_Migrations(url)
    pool = await db.Open_Pool(url)
    try:
        if args.command == 'import':
            family_map = json.loads(open(args.map).read()) if args.map else None
            counts = await importer.Import_Results(pool, args.root, family_map)
            errors = counts.pop('errors', [])
            print(json.dumps(counts))
            for e in errors[:20]:
                print('failed:', e, file=sys.stderr)
            return 1 if errors else 0
        if args.command in ('create-user', 'set-password'):
            password = os.environ.get(args.password_env) if args.password_env else None
            if not password:
                password = getpass.getpass('Password (at least 12 characters): ')
                if password != getpass.getpass('Again: '):
                    print('the passwords do not match', file=sys.stderr)
                    return 1
            problem = Check_PasswordRules(password, args.username)
            if problem:
                print(problem, file=sys.stderr)
                return 1
            async with pool.connection() as conn:
                if args.command == 'create-user':
                    try:
                        await conn.execute('INSERT INTO users (username, display_name, password_hash, role) VALUES (%s, %s, %s, %s)', (args.username, args.display_name or args.username, Hash_Password(password), args.role))
                    except Exception:
                        print('that username already exists', file=sys.stderr)
                        return 1
                    print(f'created {args.role} {args.username}')
                else:
                    row = await (await conn.execute('UPDATE users SET password_hash = %s, must_change_password = false WHERE lower(username) = lower(%s) RETURNING id', (Hash_Password(password), args.username))).fetchone()
                    if row is None:
                        print('no such user', file=sys.stderr)
                        return 1
                    await conn.execute('DELETE FROM sessions WHERE user_id = %s', (row['id'],))
                    print(f'password set for {args.username}')
                await conn.commit()
            return 0
        if args.command == 'create-host':
            token = 'rml_' + secrets.token_urlsafe(32)
            async with pool.connection() as conn:
                await conn.execute('INSERT INTO hosts (name, token_hash) VALUES (%s, %s)', (args.name, Get_TokenHash(token)))
                await conn.commit()
            print(token)   # shown once
            return 0
    finally:
        await pool.close()


def Main():
    parser = argparse.ArgumentParser(prog='python -m app.cli')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('migrate')
    imp = sub.add_parser('import')
    imp.add_argument('--root', required=True)
    imp.add_argument('--map', help='JSON list of {"path": regex, "family": name} for results that do not name their model')
    host = sub.add_parser('create-host')
    host.add_argument('name')
    for name in ('create-user', 'set-password'):
        u = sub.add_parser(name)
        u.add_argument('username')
        u.add_argument('--password-env', help='read the password from this environment variable instead of asking')
        if name == 'create-user':
            u.add_argument('--role', choices=['viewer', 'operator', 'admin'], default='admin')
            u.add_argument('--display-name')
    sys.exit(asyncio.run(Run(parser.parse_args())))


if __name__ == '__main__':
    Main()
