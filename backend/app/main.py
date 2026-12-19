import asyncio
import traceback
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException

from fastapi.exceptions import RequestValidationError
from app.database import Base, engine
from app.config import UPLOAD_DIR
from app.models.user import User
from app.models.lab import Lab
from app.models.equipment import Equipment
from app.models.reservation import Reservation
from fastapi.staticfiles import StaticFiles
from app.api import api
from starlette.middleware.cors import CORSMiddleware
from app.common.exceptions import (
    BusinessException,
    business_exception_handler,
    http_exception_handler,
    validation_exception_handler,
    global_exception_handler
)
from app.services import reservation_service, kb_service

Base.metadata.create_all(bind=engine)  # 自动创建数据库和数据库表


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        await asyncio.to_thread(kb_service.warmup)
    except Exception:
        traceback.print_exc()
    # 启动项目开启异步的扫描任务
    task = asyncio.create_task(reservation_service.run_expire_scan())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(
            task, return_exceptions=True
        )


app = FastAPI(lifespan=lifespan)

# app = FastAPI()
origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173"
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,    # 允许的前端源，不要直接写 ["*"]
    allow_credentials=True,   # ✔ 关键：允许前端携带 Authorization token
    allow_methods=["*"],      # 允许所有的请求方法 GET POST PUT DELETE OPTIONS
    allow_headers=["*"],      # 允许所有的请求头 （包含Authorization）
)

app.include_router(api)

# # 注册自定义异常
app.add_exception_handler(BusinessException, business_exception_handler)
app.add_exception_handler(HTTPException, http_exception_handler)
app.add_exception_handler(RequestValidationError, validation_exception_handler)
# 全局异常兜底，必须放在最后注册
app.add_exception_handler(Exception, global_exception_handler)

# 第一个参数是匹配浏览器访问资源时的 ‌URL 路径前缀‌是否为"/uploads"
# 第二个参数是‌处理引擎‌：StaticFiles负责从磁盘读文件并返回给用户的程序模块。
# directory=UPLOAD_DIR服务器上存放文件的真实文件夹路径。
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")


@app.get("/")
def root():
    return {"message": "工程正在运行"}
