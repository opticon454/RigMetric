"""Downloaded benchmark binaries: list them and serve individual files."""
import os
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from .auth import Get_TokenHash, Require_Auth



async def Require_AuthOrAgent(request: Request):
    """A signed-in user, or an enrolled agent presenting its host token: agents fetch their own update from here."""
    header = request.headers.get('authorization', '')
    token = header[7:] if header.lower().startswith('bearer ') else ''
    if token:
        async with request.app.state.pool.connection() as conn:
            if await (await conn.execute('SELECT 1 FROM hosts WHERE token_hash = %s', (Get_TokenHash(token),))).fetchone():
                return None
    return await Require_Auth(request)


downloads_router = APIRouter(prefix='/downloads', dependencies=[Depends(Require_AuthOrAgent)])
api_downloads_router = APIRouter(prefix='/api/downloads', dependencies=[Depends(Require_Auth)])


def _get_downloads_dir() -> Path:
    dir_path = os.environ.get('RIGMETRIC_DOWNLOADS_DIR')
    if not dir_path:
        dir_path = '/app/downloads'
    return Path(dir_path)


def _parse_sha256sums(folder: Path) -> dict[str, str]:
    sums_file = folder / 'SHA256SUMS'
    if not sums_file.is_file():
        return {}
    out: dict[str, str] = {}
    for line in sums_file.read_text().splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            out[parts[1]] = parts[0]
    return out


def _build_file_list(folder: Path) -> list[dict]:
    if not folder.is_dir():
        return []
    sha_map = _parse_sha256sums(folder)
    entries = []
    for child in sorted(folder.iterdir()):
        if child.name == 'SHA256SUMS':
            continue
        if not child.is_file():
            continue
        sha = sha_map.get(child.name, '')
        entries.append({
            'file': child.name,
            'os': '',
            'arch': '',
            'size_bytes': child.stat().st_size,
            'sha256': sha,
        })
    return entries


@api_downloads_router.get('')
async def Get_Downloads(request: Request):
    folder = _get_downloads_dir()
    return _build_file_list(folder)


@downloads_router.get('/{file_name}')
async def Get_DownloadFile(request: Request, file_name: str):
    if '..' in file_name:
        raise HTTPException(400, 'invalid file name')
    folder = _get_downloads_dir()
    if not folder.is_dir():
        raise HTTPException(404, 'downloads directory not found')
    target = (folder / file_name).resolve()
    if not target.is_relative_to(folder) or not target.is_file():
        raise HTTPException(404, 'file not found')
    safe_name = file_name.replace('"', '').replace('\r', '').replace('\n', '')
    try:
        return FileResponse(target, media_type='application/octet-stream',
                            headers={'Content-Disposition': f'attachment; filename="{safe_name}"'})
    except OSError:
        raise HTTPException(404, 'file not found')
