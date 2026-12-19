from datetime import datetime, timedelta
from app.config import settings
import jwt


def create_access_token(user_id: int) -> str:
    """ 创建JWT token """
    # timedelta设置过期时间，经过24小时后过期
    expire = datetime.now() + timedelta(hours=settings.JWT_EXPIRE_HOURS)
    # 用户user_id，过期时间exp
    payload = {"user_id": user_id, "exp": expire}

    return jwt.encode(
        payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM # algorithm设置算法
    )


def decode_access_token(token: str) -> dict:
    """ 解析jwt token """
    return jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])