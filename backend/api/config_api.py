"""配置管理 API"""
import os
import re
import shutil
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, Depends, File, Form, UploadFile, HTTPException
from pydantic import BaseModel
from ..services import storage_service
from ..services.config_service import ConfigService
from ..models.schemas import CreateProductModelRequest
from ..config import Config

router = APIRouter(prefix="/api/v1", tags=["config"])

_READ_CHUNK = 1024 * 1024
_MAX_CONFIG_BYTES = 5 * 1024 * 1024   # 配置文件上限 5MB
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _safe_filename(file: UploadFile) -> str:
    """取 basename 并做白名单校验；空/非法文件名返回 400。"""
    name = Path(file.filename or "").name
    if not name or not _SAFE_NAME_RE.fullmatch(name):
        raise HTTPException(status_code=400, detail="非法的文件名")
    return name


def _ensure_within(base: Path, target: Path) -> Path:
    """target 必须位于 base 之内（resolve 后比较），否则 400。"""
    try:
        target.relative_to(base)
    except ValueError:
        raise HTTPException(status_code=400, detail="非法路径")
    return target


async def _read_upload(file: UploadFile, max_bytes: int) -> bytes:
    """分块读取上传内容，累计超过上限立即 413，避免把大文件读进内存。"""
    chunks = []
    total = 0
    while True:
        chunk = await file.read(_READ_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail="文件过大")
        chunks.append(chunk)
    return b"".join(chunks)


def get_config_service() -> ConfigService:
    return ConfigService()


@router.get("/product-models/templates")
async def get_product_templates(cs: ConfigService = Depends(get_config_service)):
    """获取创建产品型号时可用的模板数据（已知测试用例、脚本命令模板）"""
    return cs.get_product_templates()


@router.post("/product-models")
async def create_product_model(
    req: CreateProductModelRequest,
    cs: ConfigService = Depends(get_config_service),
):
    """创建新的产品型号

    写入 ui_config.ini、test_case_config.ini、script_cmd_cfg.ini 等配置文件。
    所有必填字段校验通过后才执行写入。
    """
    try:
        result = cs.create_product_model(req.model_dump())
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/config/oem/upload")
async def upload_oem_config(
    file: UploadFile = File(...),
    cs: ConfigService = Depends(get_config_service),
):
    """上传 OEM 配置文件"""
    filename = _safe_filename(file)
    if not filename.endswith((".ini", ".cfg", ".conf")):
        raise HTTPException(status_code=400, detail="仅支持 .ini/.cfg/.conf 文件")

    upload_dir = (Config.CFG_DIR / "oem").resolve()
    os.makedirs(upload_dir, exist_ok=True)
    file_path = _ensure_within(upload_dir, (upload_dir / filename).resolve())

    try:
        content = await _read_upload(file, _MAX_CONFIG_BYTES)
        with open(file_path, "wb") as f:
            f.write(content)
        return {"filename": filename, "path": str(file_path), "status": "uploaded"}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/config/oem/validate")
async def validate_oem_config(
    file: UploadFile = File(...),
    cs: ConfigService = Depends(get_config_service),
):
    """校验 OEM 配置文件"""
    filename = _safe_filename(file)
    if not filename.endswith((".ini", ".cfg", ".conf")):
        raise HTTPException(status_code=400, detail="仅支持 .ini/.cfg/.conf 文件")

    upload_dir = (Config.CFG_DIR / "oem").resolve()
    os.makedirs(upload_dir, exist_ok=True)
    tmp_path = _ensure_within(upload_dir, (upload_dir / f"_tmp_{filename}").resolve())

    try:
        content = await _read_upload(file, _MAX_CONFIG_BYTES)
        with open(tmp_path, "wb") as f:
            f.write(content)

        result = cs.validate_oem_file(str(tmp_path))
        os.remove(tmp_path)
        return result
    except HTTPException:
        raise
    except Exception as e:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/config/script-cmd")
async def get_script_cmd_config(cs: ConfigService = Depends(get_config_service)):
    """获取脚本命令配置"""
    return {"config": cs.get_script_cmd_config()}


@router.get("/config/fw-version")
async def get_fw_version_config(cs: ConfigService = Depends(get_config_service)):
    """获取固件版本配置"""
    return {"config": cs.get_fw_version_config()}


@router.get("/config/show")
async def get_show_config(cs: ConfigService = Depends(get_config_service)):
    """获取 UI 显示配置"""
    return {"config": cs.get_show_config()}


# ============================================================
#  Profile 管理
# ============================================================

@router.get("/config/profiles")
async def list_profiles(cs: ConfigService = Depends(get_config_service)):
    """列出所有配置 profile"""
    return {"profiles": cs.list_profiles()}


@router.post("/config/profiles")
async def create_profile(
    name: str = Form(...),
    oem_file: UploadFile = File(...),
    cs: ConfigService = Depends(get_config_service),
):
    """创建新的配置 profile（名称 + OEMconfig.ini 文件）"""
    _safe_filename(oem_file)
    try:
        content = (await _read_upload(oem_file, _MAX_CONFIG_BYTES)).decode("utf-8")
        result = cs.create_profile(name, content)
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="OEM 文件编码错误，仅支持 UTF-8")


@router.get("/config/profiles/{name}")
async def get_profile(
    name: str,
    cs: ConfigService = Depends(get_config_service),
):
    """获取 profile 详情（含 OEM 文件内容）"""
    try:
        return cs.get_profile(name)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.put("/config/profiles/{name}/oem")
async def update_profile_oem(
    name: str,
    oem_file: UploadFile = File(...),
    cs: ConfigService = Depends(get_config_service),
):
    """更新 profile 的 OEM 配置文件"""
    _safe_filename(oem_file)
    try:
        content = (await _read_upload(oem_file, _MAX_CONFIG_BYTES)).decode("utf-8")
        return cs.update_profile_oem(name, content)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="OEM 文件编码错误，仅支持 UTF-8")


@router.delete("/config/profiles/{name}")
async def delete_profile(
    name: str,
    cs: ConfigService = Depends(get_config_service),
):
    """删除 profile"""
    try:
        cs.delete_profile(name)
        return {"status": "deleted", "name": name}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


class UpdateDtsRequest(BaseModel):
    dts_type: str


@router.put("/config/profiles/{name}/dts")
async def update_profile_dts(
    name: str,
    req: UpdateDtsRequest,
    cs: ConfigService = Depends(get_config_service),
):
    """更新 profile 的 DTS_TYPE"""
    try:
        return cs.update_profile_dts(name, req.dts_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


class UpdateTestOptionsRequest(BaseModel):
    test_options: dict


@router.put("/config/profiles/{name}/test-options")
async def update_profile_test_options(
    name: str,
    req: UpdateTestOptionsRequest,
    cs: ConfigService = Depends(get_config_service),
):
    """更新 profile 的测试选项"""
    try:
        return cs.update_profile_test_options(name, req.test_options)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


# ---------------------------------------------------------------------------
# 盒子自身网络配置（eth0 静态地址）
# ---------------------------------------------------------------------------

class NetworkConfigRequest(BaseModel):
    address: str
    prefix: Optional[int] = None
    netmask: Optional[str] = None
    gateway: str = ""
    dns: list[str] = []


@router.get("/config/network")
async def get_network_config():
    """当前 eth0 静态配置 + 运行时地址 + 最近一次应用结果"""
    from ..services import network_service as ns
    data = ns.get_eth0()
    data["apply_state"] = ns.get_apply_state()
    data["self_ip"] = ns.get_self_ip()
    return data


@router.put("/config/network")
async def update_network_config(req: NetworkConfigRequest):
    """保存 eth0 静态配置并异步应用。

    改 IP 会掐断当前连接，所以接口只负责「落盘 + 排期」，
    真正 apply 由后台线程延迟执行，失败会自动回滚。
    """
    from ..services import network_service as ns
    payload = req.model_dump()
    try:
        saved = ns.save_eth0(payload)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except FileNotFoundError as e:
        raise HTTPException(status_code=500, detail=str(e))

    cfg = saved["config"]
    ns.apply_in_background(cfg["address"], Path(saved["backup"]), saved.get("old_ip", ""))
    return {
        "status": "scheduled",
        "message": f"{ns.APPLY_DELAY} 秒后应用，请用新地址重新打开页面",
        "config": cfg,
        "access_url": f"http://{cfg['address']}:8099",
        "delay_seconds": ns.APPLY_DELAY,
    }


@router.get("/config/storage")
def get_storage():
    """当前数据保存位置（日志/抓拍/AI 报告）+ 可选挂载点。"""
    return storage_service.get_config()


@router.put("/config/storage")
def put_storage(payload: dict):
    try:
        return storage_service.set_root(str(payload.get("root") or ""))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
