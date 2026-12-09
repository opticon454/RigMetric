"""Application entry point: `uvicorn app.main:app`."""
from .Send_Discord import router as discord_router, Run_Discord
import asyncio
import logging
import pathlib
import shutil
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler

from . import auth, db
from .agent_ws import AgentRegistry, router as agent_router
from .accounts import admin as admin_router, public as accounts_public, router as accounts_router
from .ai_chat import router as ai_chat_router
from .ai_settings import router as ai_settings_router
from .api import public, router
from .agent_update import router as agent_update_router
from .downloads import api_downloads_router as downloads_api_router, downloads_router
from .config import Get_DatabaseUrl, Get_Setting
from .engine_keys import router as engine_keys_router
from .discovery_settings import router as discovery_settings_router
from .cloud_providers import router as cloud_providers_router
from .events import EventHub
from mcp.server.transport_security import TransportSecuritySettings
from .mcp_server import Build_Mcp, Require_Token
from .scheduler import Run_Scheduler
from .watchdog import Run_Watchdog
from .recovery_settings import router as recovery_settings_router

WEB = pathlib.Path(__file__).resolve().parent.parent / 'web'


def Archive_Assets(current, archive_dir, keep_days):
    """Copy the current build's hashed asset files into a persistent folder and drop archived files older than keep_days.
    Returns the folder, or None when no archive is configured."""
    if not archive_dir or not current.is_dir():
        return None
    folder = pathlib.Path(archive_dir)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for f in current.iterdir():
            if f.is_file() and not (folder / f.name).exists():
                shutil.copy2(f, folder / f.name)
        cutoff = time.time() - keep_days * 86400
        for f in folder.iterdir():
            if f.is_file() and not (current / f.name).exists() and f.stat().st_mtime < cutoff:
                f.unlink()
    except OSError as exc:   # a folder the server cannot write must not stop it starting: the archive is a convenience
        logging.getLogger(__name__).warning('web asset archive %s is not usable (%s); serving only the current build', folder, exc)
        return None
    return folder


@asynccontextmanager
async def Lifespan(app):
    auth.Check_AuthConfig()
    if auth.Get_AuthMode() == 'open':
        logging.getLogger(__name__).warning('open access: the web interface needs no password. Set RIGMETRIC_SHARED_SECRET=true or RIGMETRIC_MULTI_USER=true to require one')
    url = Get_DatabaseUrl()
    await db.Invoke_Migrations(url)
    app.state.pool = await db.Open_Pool(url)
    await auth.Ensure_DefaultUser(app.state.pool)
    app.state.agents = AgentRegistry()
    app.state.hub = EventHub(url, app.state.pool)
    await app.state.hub.Start()
    tasks = [asyncio.create_task(Run_Discord(app)), asyncio.create_task(Run_Scheduler(app, float(Get_Setting('RIGMETRIC_SCHEDULER_INTERVAL', 3)))),
             asyncio.create_task(Run_Watchdog(app, float(Get_Setting('RIGMETRIC_WATCHDOG_INTERVAL', 10))))]
    try:
        async with app.state.mcp.session_manager.run():
            yield
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await app.state.hub.Stop()
        await app.state.pool.close()


def Create_App():
    logging.basicConfig(level=logging.INFO)
    app = FastAPI(title='RigMetric', description='Self-hosted benchmarking, telemetry, and evaluation for local LLM infrastructure.', lifespan=Lifespan)
    @app.exception_handler(RequestValidationError)
    async def Handle_Validation(request, exc):
        if request.url.path.startswith('/api/cloud-providers'):
            return JSONResponse(status_code=422, content={'detail': [{k: e[k] for k in ('loc', 'msg', 'type')} for e in exc.errors()]})
        return await request_validation_exception_handler(request, exc)

    app.include_router(discord_router)
    app.include_router(public)
    app.include_router(accounts_public)
    app.include_router(accounts_router)
    app.include_router(admin_router)
    app.include_router(router)
    app.include_router(agent_update_router)
    app.include_router(engine_keys_router)
    app.include_router(discovery_settings_router)
    app.include_router(cloud_providers_router)
    app.include_router(agent_router)
    app.include_router(downloads_api_router)
    app.include_router(downloads_router)
    app.include_router(ai_settings_router)
    app.include_router(recovery_settings_router)
    app.include_router(ai_chat_router)
    app.state.mcp = Build_Mcp(app)
    mcp_app = app.state.mcp.streamable_http_app(streamable_http_path='/', stateless_http=True,
                                                    # Host checking guards cookie-less local servers against DNS rebinding; this endpoint needs a bearer token and refuses cookies, and sits behind a proxy under its own hostname
                                                    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))   # one request, one handler: the caller can never leak between requests
    app.mount('/mcp', Require_Token(mcp_app, app))

    @app.middleware('http')
    async def Reject_Path_Traversal(request, call_next):
        if '..' in request.scope['path']:
            return JSONResponse(status_code=400, content={'detail': 'invalid path'})
        return await call_next(request)

    @app.middleware('http')
    async def Accept_Versioned_Api(request, call_next):   # /api/v1/... is the stable contract; /api/... stays as its alias
        path = request.scope['path']
        if path == '/api/v1' or path.startswith('/api/v1/'):
            request.scope['path'] = '/api' + path[len('/api/v1'):]
            request.scope['raw_path'] = request.scope['path'].encode()
        return await call_next(request)

    @app.middleware('http')
    async def Accept_Bare_Mcp_Path(request, call_next):   # clients post to /mcp exactly; the mount only answers /mcp/
        if request.scope['path'] == '/mcp':
            request.scope['path'] = '/mcp/'
        return await call_next(request)
    if (WEB / 'index.html').exists():
        archive = Archive_Assets(WEB / 'assets', Get_Setting('RIGMETRIC_ASSET_ARCHIVE', ''), int(Get_Setting('RIGMETRIC_ASSET_KEEP_DAYS', 30)))

        @app.get('/assets/{name:path}', include_in_schema=False)
        async def Serve_Asset(name: str):
            # Built files carry a content hash in their name, so a page that is still open after an update keeps finding the files it loaded:
            # earlier builds' files are kept in the archive for a while and served from there when the current build no longer has them.
            for folder in (WEB / 'assets', archive):
                if folder is None:
                    continue
                target = (folder / name).resolve()
                if '..' not in name and target.is_file() and folder.resolve() in target.parents:
                    return FileResponse(target, headers={'Cache-Control': 'public, max-age=31536000, immutable'})
            raise HTTPException(404, 'not found')

        @app.get('/{path:path}', include_in_schema=False)
        async def Serve_Web(path: str):
            if '..' in path:
                raise HTTPException(400, 'invalid path')
            target = (WEB / path).resolve()
            if path and target.is_file() and WEB in target.parents:
                return FileResponse(target)
            return FileResponse(WEB / 'index.html')   # single-page app: unknown paths load the app
    return app


app = Create_App()
