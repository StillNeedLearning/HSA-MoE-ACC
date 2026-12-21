"""Local IF-07 adapter for a supplied dispatch runtime."""
from contextlib import asynccontextmanager
import json
import re
from starlette.applications import Starlette
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route
from layout import SITES, ROADS, NO_FLY, NAMES
from parallel import Rejected, require
from dispatch_runtime import PHASES
import device_io as agent

WEB = agent.ROOT/'web'


def make_app(port,hub):
    @asynccontextmanager
    async def lifespan(app):
        await hub.start()
        try:
            yield
        finally:
            await hub.close()

    async def handle(req):
        host=req.headers.get('host','')
        if host not in (f'127.0.0.1:{port}',f'localhost:{port}'):
            return JSONResponse({'error':'仅限本机'},403)
        if req.headers.get('origin',f'http://{host}')!=f'http://{host}':
            return JSONResponse({'error':'拒绝跨域请求'},403)
        path=req.url.path
        try:
            if req.method=='GET':
                if path=='/api/state':
                    return JSONResponse(hub.snapshot(req.query_params.get('mode','dry-run')))
                if path=='/api/map':
                    return JSONResponse(dict(sites=SITES,names=NAMES,roads=ROADS,phases=PHASES,noFly=NO_FLY))
                if path in ('/','/app.js','/map.js','/style.css','/drone.svg','/rover.svg'):
                    return FileResponse(WEB/(path[1:] or 'index.html'))
            if req.method=='POST':
                require(req.headers.get('origin')==f'http://{host}' and
                        req.headers.get('content-type','').split(';')[0]=='application/json',
                        '仅接受同源 JSON')
                raw=bytearray()
                async for part in req.stream():
                    require(len(raw)+len(part)<=4096,'请求过长')
                    raw.extend(part)
                data=json.loads(raw,object_pairs_hook=agent.no_duplicates)
                require(type(data) is dict,'请求必须为对象')
                if path in ('/api/jobs','/api/preview'):
                    require(set(data)=={'text','mode','engine'},'指令字段不匹配')
                    return JSONResponse(dict(id=hub.submit(**data,preview_only=path=='/api/preview')),202)
                if path=='/api/return':
                    require(set(data)=={'id'},'缺少任务编号')
                    await hub.recall(data['id'])
                    return JSONResponse({'ok':True},202)
                if path=='/api/stop' and not data:
                    # Global stop must not depend on the lifetime of a previously displayed job.
                    hub.emergency_stop()
                    return JSONResponse({'ok':True},202)
                if path in ('/api/cancel','/api/stop'):
                    require(set(data)=={'id'},'缺少任务编号')
                    await hub.stop(data['id'],path=='/api/stop')
                    return JSONResponse({'ok':True},202)
                if path=='/api/key':
                    require(not hub.busy and set(data)=={'key'},'任务期间无法更改密钥')
                    key=data['key']
                    require(isinstance(key,str) and (not key or re.fullmatch(r'sk-[\w-]{12,200}',key)),
                            '密钥格式有误')
                    hub.key=key
                    hub.log('已更新本次服务的推理配置')
                    return JSONResponse(dict(ok=True))
        except Rejected as exc:
            return JSONResponse(dict(error=str(exc)),400)
        except (ValueError,TypeError,KeyError):
            return JSONResponse(dict(error='请求无效'),400)
        return JSONResponse(dict(error='无此接口'),404)

    app=Starlette(lifespan=lifespan,routes=[Route('/{path:path}',handle,methods=['GET','POST'])])

    async def protect(req,call_next):
        res=await call_next(req)
        res.headers.update({'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',
            'Content-Security-Policy':"default-src 'self'; style-src 'self' 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; object-src 'none'"})
        return res
    from starlette.middleware.base import BaseHTTPMiddleware
    app.add_middleware(BaseHTTPMiddleware, dispatch=protect)
    return app
