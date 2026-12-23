"""FastAPI 应用入口"""
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from .api import test_type_router, device_router, test_execution_router, ws_router
from .api.config_api import router as config_router
from .api.results import router as results_router
from .api.captures import router as captures_router
from .api.cluster_api import router as cluster_router
from .api.ai_api import router as ai_router
from .api.camera import router as camera_router
from .api.oem_api import router as oem_router
from .api.idh_api import router as idh_router
from .api.production_api import router as production_router
from .api.interface_loop_api import router as interface_loop_router
from .api.system_api import router as system_router
from .services import update_service
import os as _os
import socket as _socket
import logging as _logging

app = FastAPI(title="Athena2 Product Test", version=update_service.current_version())

# 安全加固（默认不改变原有可用性）：
# - PT_CORS_ORIGINS：逗号分隔的白名单；不设置时仅同源可用（前端与 API 同端口，无需 CORS）
# - PT_API_TOKEN：设置后 /api/* 需要请求头 X-API-Token；本机回环（SN uploader）豁免
_CORS_ORIGINS = [o.strip() for o in _os.environ.get("PT_CORS_ORIGINS", "").split(",") if o.strip()]
_API_TOKEN = _os.environ.get("PT_API_TOKEN", "").strip()
_LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}

app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    allow_credentials=bool(_CORS_ORIGINS),
    allow_methods=["*"],
    allow_headers=["*"],
)


if _API_TOKEN:
    @app.middleware("http")
    async def _token_auth(request: Request, call_next):
        path = request.url.path
        client = request.client.host if request.client else ""
        if (request.method != "OPTIONS" and path.startswith("/api/")
                and path != "/api/health" and client not in _LOCAL_HOSTS):
            if request.headers.get("x-api-token") != _API_TOKEN:
                from fastapi.responses import JSONResponse
                return JSONResponse(status_code=401, content={"detail": "Unauthorized"})
        return await call_next(request)

# 注册 API 路由（cluster_router 必须在 test_execution_router 之前，
# 否则 /tests/cluster 会被 /tests/{test_id} 先匹配）
app.include_router(cluster_router)
app.include_router(ai_router)
app.include_router(test_type_router)
app.include_router(device_router)
app.include_router(test_execution_router)
app.include_router(ws_router)
app.include_router(config_router)
app.include_router(results_router)
app.include_router(captures_router)
app.include_router(camera_router)
app.include_router(oem_router)
app.include_router(idh_router)
app.include_router(production_router)
app.include_router(interface_loop_router)
app.include_router(system_router)

_outbox_task = None


@app.on_event("startup")
async def startup_event():
    """启动时显示服务器实际 IP 地址"""
    try:
        s = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
        s.connect(("10.80.40.1", 80))
        local_ip = s.getsockname()[0]
        s.close()
        _logging.getLogger("uvicorn").info(f"Server accessible at http://{local_ip}")
    except Exception:
        pass

    # 后端重启后内存里的测试已不存在，残留的 running 记录标为 interrupted
    try:
        import sqlite3 as _sqlite3
        from .config import Config as _Cfg
        _con = _sqlite3.connect(str(_Cfg.DATA_DIR / "results.db"), timeout=10)
        _con.execute("UPDATE web_test_records SET status='interrupted', "
                     "finished_at=datetime('now','localtime') WHERE status='running'")
        _con.commit()
        _con.close()
    except Exception:
        pass

    # 数据保存位置（日志/抓拍/报告）：启动时应用一次
    try:
        from .services import storage_service as _storage
        _storage.apply()
    except Exception:
        pass

    # 生产测试运行时：目录 + config.txt 模板（幂等，失败不影响主服务）
    try:
        from .services.production.startup import ensure_production_runtime
        _info = ensure_production_runtime()
        _logging.getLogger("uvicorn").info(f"production runtime: {_info}")
    except Exception as e:
        _logging.getLogger("uvicorn").warning(f"生产运行时初始化失败: {e}")

    # 软件 OTA：后台定期检查版本清单
    try:
        update_service.start_scheduler()
    except Exception as e:
        _logging.getLogger("uvicorn").warning(f"OTA 检查线程启动失败: {e}")

    # IDH 待回传队列：断网时排队的回填报文，由后台定时补传
    global _outbox_task
    try:
        import asyncio as _asyncio
        from .services import idh_service as _idh
        _outbox_task = _asyncio.create_task(_idh.outbox_loop())
    except Exception as e:
        _logging.getLogger("uvicorn").warning(f"IDH 待回传循环启动失败: {e}")


@app.on_event("shutdown")
async def shutdown_event():
    global _outbox_task
    if _outbox_task is not None:
        _outbox_task.cancel()
        _outbox_task = None


@app.get("/api/health")
async def health_check():
    # 与 FastAPI 版本号同源，避免两处写死而漏改
    return {"status": "ok", "version": app.version}

# 挂载前端静态文件
frontend_dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if frontend_dist.exists():
    assets_dir = frontend_dist / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        """SPA 回退：非 API 路径返回 index.html；未匹配的 API 路径返回 404 JSON"""
        if full_path == "api" or full_path.startswith("api/"):
            from fastapi.responses import JSONResponse
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        index_path = frontend_dist / "index.html"
        if index_path.exists():
            from fastapi.responses import FileResponse
            return FileResponse(str(index_path))
        return {"detail": "Frontend not built"}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.main:app", host="0.0.0.0", port=8080)
