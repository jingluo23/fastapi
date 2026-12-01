"""
公共依赖
作用: 提供整个项目通用的依赖注入函数
相当于系统的安检员 - 检查每个访客的通行证(token), 验证通过才放行
"""
from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from core import token_service

# 安全方案: Bearer Token
# 声明成 HTTPBearer 后, FastAPI 会自动写入 openapi.json, Swagger 右上角就会出现 Authorize 按钮
# auto_error=False: 缺少请求头时不在框架层报错, 继续往下走统一返回"登录已过期"
security = HTTPBearer(auto_error=False)


def get_current_user(credentials: HTTPAuthorizationCredentials | None = Depends(security)) -> dict:
    """
    获取当前登录用户(鉴权入口)
    功能: 校验请求头中的token, 校验通过后返回用户信息
    使用场景: 路由函数中写 current_user: dict = Depends(get_current_user) 即可开启鉴权
    :param credentials: FastAPI 从 Authorization 请求头解析出的凭证, 未携带请求头时为 None
    :return: 登录用户信息字典
    :raises HTTPException: 401 - 未携带token / token无效 / token已过期
    """
    # 步骤1: 从请求头中提取token(先还原成"Bearer xxx"格式, 再由get_token去掉前缀只留token本体)
    authorization = f"Bearer {credentials.credentials}" if credentials else None
    token = token_service.get_token(authorization)

    # 步骤2: 没有token说明根本没登录, 直接拦截, 不再进入解析流程
    if not token:
        raise HTTPException(status_code=401, detail="登录已过期, 请重新登录")

    # 步骤3: 解析token, 获取用户信息(解析失败说明token是伪造的或格式错误)
    login_user = token_service.get_login_user(token)
    if login_user is None:
        raise HTTPException(status_code=401, detail="登录已过期, 请重新登录")

    # 步骤4: 验证token是否过期
    if not token_service.verify_token(login_user):
        raise HTTPException(status_code=401, detail="登录已过期, 请重新登录")

    # 步骤5: 全部校验通过, 放行并返回用户信息
    return login_user
