"""SQLAlchemy 数据库模型 — SQLite 存储"""
from sqlalchemy import Column, Integer, String, Float, DateTime, Text, JSON, create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker
from datetime import datetime
from pathlib import Path

Base = declarative_base()


class TestRecord(Base):
    """测试记录主表"""
    __tablename__ = "web_test_records"

    id = Column(Integer, primary_key=True, autoincrement=True)
    test_id = Column(String(64), unique=True, nullable=False, index=True)
    test_type = Column(String(64), nullable=False)
    product_model = Column(String(64), nullable=False, default="")
    serial_number = Column(String(64), default="")
    board_sn = Column(String(64), default="")
    serial_port = Column(String(64), default="")
    device_ip = Column(String(32), default="")
    cluster_id = Column(String(64), default="", index=True)
    status = Column(String(16), nullable=False, default="pending")
    total_steps = Column(Integer, default=0)
    current_step = Column(Integer, default=0)
    passed = Column(Integer, default=0)
    failed = Column(Integer, default=0)
    skipped = Column(Integer, default=0)
    duration_seconds = Column(Float, default=0.0)
    params = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.now)
    finished_at = Column(DateTime, nullable=True)
    extra_info = Column(JSON, default=dict)

    # ---- 历史/工单维度（老化历史按产测码/工单/SN 查询） ----
    test_code = Column(String(32), default="", index=True)
    wo_no = Column(String(128), default="")
    wo_id = Column(String(128), default="")
    idh_task_no = Column(String(128), default="")
    device_sn = Column(String(100), default="", index=True)
    mac0 = Column(String(32), default="")
    mac1 = Column(String(32), default="")
    station_no = Column(String(32), default="")
    aging_time = Column(Integer, default=0)
    loop = Column(Integer, default=0)
    reboot = Column(Integer, default=0)
    package_name = Column(String(256), default="")
    package_version = Column(String(64), default="")
    package_md5 = Column(String(64), default="")
    max_temp = Column(Float, nullable=True)
    avg_temp = Column(Float, nullable=True)
    temp_samples = Column(Integer, default=0)
    module_summary = Column(Text, default="")
    fail_items = Column(Text, default="")
    error = Column(Text, default="")
    error_message = Column(Text, default="")
    stop_reason = Column(String(32), default="")
    ai_level = Column(String(32), default="")
    ai_report_path = Column(String(512), default="")
    archive_dir = Column(String(512), default="")
    archive_state = Column(String(32), default="none")
    idh_sync_status = Column(String(32), default="")
    idh_log_url = Column(String(512), default="")
    history_tag = Column(String(128), default="")


class StepResult(Base):
    """测试步骤结果表"""
    __tablename__ = "web_test_step_results"

    id = Column(Integer, primary_key=True, autoincrement=True)
    test_id = Column(String(64), nullable=False, index=True)
    step_index = Column(Integer, nullable=False)
    step_name = Column(String(128), default="")
    step_label = Column(String(256), default="")
    result = Column(String(16), nullable=False, default="pending")
    duration_ms = Column(Integer, default=0)
    message = Column(Text, default="")
    notes = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.now)


def create_db_engine():
    """创建 SQLite 数据库引擎"""
    # 从 config 获取 DATA_DIR，或使用默认路径
    try:
        from ..config import Config
        data_dir = Config.DATA_DIR
    except Exception:
        base_dir = Path(__file__).resolve().parent.parent.parent
        data_dir = base_dir / "data"

    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "results.db"
    db_url = f"sqlite:///{db_path}"
    engine = create_engine(
        db_url,
        echo=False,
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_conn, _connection_record):
        """连接建立时设置 WAL / busy_timeout / synchronous，降低并发写锁冲突"""
        cursor = dbapi_conn.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()

    return engine


def create_session_factory():
    """创建数据库会话工厂"""
    engine = create_db_engine()
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)

class AgingArtifact(Base):
    """老化归档文件索引。"""
    __tablename__ = "aging_artifacts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    test_id = Column(String(64), nullable=False, index=True)
    kind = Column(String(32), nullable=False, default="")
    module = Column(String(128), default="")
    path = Column(String(1024), nullable=False, default="")
    size_bytes = Column(Integer, default=0)
    sha256 = Column(String(64), default="")
    created_at = Column(DateTime, default=datetime.now)
    retention_until = Column(DateTime, nullable=True)
