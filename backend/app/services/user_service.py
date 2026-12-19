from sqlalchemy import or_
from app.common.exceptions import BusinessException
from app.common.response import PageResponse
from app.schemas.user import UserResponse, UserUpdateRequest, PasswordUpdateRequest, UserCreateRequest
from app.models.user import User
from sqlalchemy.orm import Session

from app.utils.password import verify_password, hash_password


def get_user_info(user: User) -> UserResponse:
    return UserResponse.model_validate(user)


def update_user_info(db: Session, user: User, data: UserUpdateRequest):
    # 比如字段默认 name: None，不加exclude_none=True的话，更新用户名称不传值，就会用默认的none覆盖数据库原本有name的值
    user_dict = data.model_dump(exclude_none=True, exclude=["role", "status"])
    for field, value in user_dict.items():
        setattr(user, field, value)
    db.commit()
    db.refresh(user)
    return UserResponse.model_validate(user)


def update_password(db: Session, user: User, data: PasswordUpdateRequest):
    if not verify_password(data.old_password, user.password):
        raise BusinessException(message="原密码错误")
    if data.old_password == data.new_password:
        raise BusinessException(message="新密码不能与原密码相同")
    user.password = hash_password(data.new_password)
    db.commit()


def get_user_page_list(
    db: Session,
    page: int,
    page_size: int,
    keywords: str | None = None
):
    # db.query(User) 传的 User 不是一个"值"，而是类class User(Base):本身
    # 它相当于告诉 SQLAlchemy"我要操作这个类所映射的那张表"；
    query = db.query(User)
    if keywords:
        query = query.filter(
            or_(User.username.ilike(f"%{keywords}%"), User.name.ilike(f"%{keywords}%"))
        )
    total = query.count()
    items = (
        query.order_by(User.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return PageResponse(list=[UserResponse.model_validate(item) for item in items], total=total)


def create_user(db: Session, data: UserCreateRequest):
    """新增用户"""
    exist = db.query(User).filter(User.username == data.username).first()
    if exist:
        raise BusinessException(message="账号已存在")
    # user 就是个还没进数据库的普通 Python User对象实例， print出来是"类名 + 地址"；
    # user.name  会从内存中取出 → 'Alice'，但是user.id 要等 commit 后才有。
    user = User(
        username=data.username,
        password=hash_password(data.password),
        name=data.name,
        role=data.role,
        email=data.email,
        phone=data.phone,
        avatar=data.avatar,
        status=data.status,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return UserResponse.model_validate(user)


def update_user(db: Session, user_id: int, data: UserCreateRequest):
    """更新用户"""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise BusinessException(message="用户不存在")

    payload = data.model_dump(exclude_none=True)# 把Pydantic 类型转成字典类型，才能用。
    for filed, value in payload.items():
        setattr(user, filed, value)
    db.commit()
    db.refresh(user)
    return UserResponse.model_validate(user)


def delete_user(db: Session, user_id: int, current_user: User):
    """删除用户"""
    if user_id == current_user.id:
        raise BusinessException(message="不能删除当前用户")
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise BusinessException(message="用户不存在")
    db.delete(user)
    db.commit()