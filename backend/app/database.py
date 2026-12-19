from sqlalchemy.orm import sessionmaker, DeclarativeBase, Mapped, mapped_column
from sqlalchemy import create_engine, DateTime
from app.config import settings
from datetime import datetime

# Engine 是全局单例，整个应用创建一个就够了，不要每次请求都 create_engine（那会疯狂建池子）
engine = create_engine(settings.DATABASE_URL)

#数据库session会话连接工厂,执行查询前不自动把挂起的变更 flush 到数据库，由开发者手动控制 flush 时机。
SessionLocal = sessionmaker(bind=engine, autoflush=False)

# 其他地方依赖注入Depends(get_db)调用方式
# @app.get("/users/{uid}")
# def get_user(uid: int, db: Session = Depends(get_db)):
def get_db():
    db = SessionLocal()     # 第一段：yield 前
    try:
        yield db            # 暂停点：把 db 交出去
    finally:
        db.close()          # 第二段：恢复后执行

# 定义数据库表字段
class Base(DeclarativeBase):
    id: Mapped[int] = mapped_column(
        primary_key=True, autoincrement=True, comment="主键ID", sort_order=-1
    )
    create_time: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, comment="创建时间"
    )
    update_time: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now, comment="更新时间"
    )