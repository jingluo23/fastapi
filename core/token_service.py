"""
token 验证处理
作用: JWT令牌的生成 解析 验证
相当于整个系统的"身份证制作站和检查站"
"""
import json
import time

import jwt

from core.config import settings


def create_token(login_user: dict) -> str:
    """
    创建令牌
    功能: 根据用户信息生成token
    使用场景: 用户登录成功之后调用
    :param login_user: 登录用户信息字典(整个字典会存进token里, 解析时原样取回)
    :return: 签名后的JWT字符串, 形如 "xxx.yyy.zzz"
    """
    # 1.获取当前的时间戳(毫秒)
    now = int(time.time() * 1000)

    # 2.计算过期时间(将分钟转换为毫秒)
    expiration_time = now + settings.token_expire_time * 60 * 1000

    # 3.更新用户信息中的时间字段
    # 登录时间
    login_user["loginTime"] = now
    # 过期时间
    login_user["expireTime"] = expiration_time

    # 4.准备JWT的声明数据
    # ensure_ascii=False: 用户信息里的中文原样存储, 不转成\uXXXX转义, 减小token体积
    claims = {"user_key": json.dumps(login_user, ensure_ascii=False)}

    # 5.构建JWT token并且返回(用密钥签名, 防止造假)
    return jwt.encode(claims, settings.token_secret, algorithm="HS256")


def parse_token(token: str) -> dict | None:
    """
    解析token, 获取声明数据(claims)
    功能: 校验签名并还原出token里存储的数据
    :param token: JWT字符串本体(不带"Bearer "前缀)
    :return: 声明数据字典; 签名错误/格式错误等任何异常情况一律返回None
    """
    try:
        return jwt.decode(token, settings.token_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        # 签名错误/token过期/格式错误等情况
        return None


def get_login_user(token: str | None) -> dict | None:
    """
    获取用户身份信息
    功能: 从token中解析出用户信息
    :param token: JWT字符串本体, 未登录时为None
    :return: 用户信息字典; 没有token/token无效/token里没有用户数据时返回None
    """
    if not token:
        # 没有token, 说明用户未登录
        return None
    # 1.解析token, 获取声明数据
    claims = parse_token(token)
    if claims is None:
        # 签名不对或格式错误, 视为无效token
        return None
    # 2.从声明数据中获取存储的用户JSON字符串, 并且反序列化为字典
    user_json = claims.get("user_key")
    # 用isinstance判断: 既挡住None/空串, 又把类型收窄成str, 消除json.loads的类型警告
    if not isinstance(user_json, str):
        return None
    return json.loads(user_json)


def verify_token(login_user: dict) -> bool:
    """
    验证token是否过期
    功能: 拿token签发时写进去的过期时间和当前时间比大小
    :param login_user: 从token解析出的用户信息字典
    :return: True=未过期, False=已过期
    """
    return login_user.get("expireTime", 0) > int(time.time() * 1000)


def get_token(authorization: str | None) -> str | None:
    """
    从请求头Authorization的值中提取token
    前端传的格式: "Bearer xxxxx.yyyyy.zzzzz"
    我们要把"Bearer "前缀去掉, 只留token本体
    :param authorization: Authorization请求头的原始值, 未携带请求头时为None
    :return: token本体; 请求头为空时返回None
    """
    if not authorization:
        return None
    if authorization.startswith("Bearer "):
        return authorization[7:]
    return authorization
