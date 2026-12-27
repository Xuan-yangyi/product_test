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
    # SQLite 的 create_all 不会为旧表补列。串行化建表/升级，避免并发首次请求互相覆盖。
    with engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        Base.metadata.create_all(conn)
        columns = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(sn_captures)")}
        if columns and "side" not in columns:
            conn.exec_driver_sql(
                "ALTER TABLE sn_captures ADD COLUMN side VARCHAR(8) NOT NULL DEFAULT 'front'")
    return sessionmaker(bind=engine)
