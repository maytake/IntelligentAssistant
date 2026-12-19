from sqlalchemy.orm import Session
from app.database import get_db
from app.models.user import User
from app.schemas.user import UserResponse
from app.schemas.auth import LoginRequest
from app.utils.password import verify_password, hash_password
from app.utils.jwt import create_access_token
from app.common.exceptions import BusinessException
from app.schemas.auth import LoginResponse, RegisterRequest


def login(db: Session, data: LoginRequest):
    # 根据用户账号查询数据库
    user = db.query(User).filter(User.username == data.username).first()

    # 判断账号和密码是否正确
    if not user or not verify_password(data.password, user.password):
        raise BusinessException(message="账号或密码错误")
    # 验证账号状态
    if user.status != 1:
        raise BusinessException(message="账号被禁用")
    # 创建 token
    token = create_access_token(user.id)
    return LoginResponse(token=token, user=UserResponse.model_validate(user))


def register(db: Session, data: RegisterRequest):
    # 根据用户账号查询数据库
    user = db.query(User).filter(User.username == data.username).first()
    if user:
        raise BusinessException(message="账号已存在")
    user_model = User(
        username=data.username,
        password=hash_password(data.password),
        name=data.name or data.username,
        role="student",
        status=1
    )
    db.add(user_model)
    db.commit() # 提交给数据库变更最新的值
    db.refresh(user_model)# 重新执行sql查询值SELECT user.id, 拉最新值
    # 说明：
    # 情况A：有 db.refresh
    # db.commit()
    # db.refresh(user_model)
    # print(user_model.id)   # 已经提前加载好了，无额外SQL

    # 情况B：没有 refresh
    # db.commit()
    # print(user_model.id)   # 这里才偷偷执行 SELECT