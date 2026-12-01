import bcrypt

from core.exception_handler import ServiceError

"""
密码加密与校验工具
bcrypt特点:
1.同一个密码每次加密的结果都不一样(自带随机盐)
2.无法从密文反推出明文
3.校验时用checkpw对比明文和密文
"""


def encrypt_password(password: str) -> str:
    """
    密码加密
    :param password: 明文密码
    :return: 加密后的密码字符串
    """
    # 1.把明文编码成字节
    password_bytes = password.encode("utf-8")
    # 2.生成盐并且加密(括号中的数字越大越安全, 但是越大也越慢)
    salt = bcrypt.gensalt(rounds=12)
    # 3.加密并解码成字符串返回
    return bcrypt.hashpw(password_bytes, salt).decode("utf-8")


def matches_password(password: str, hashed: str) -> bool:
    """
    校验密码是否正确
    :param password: 用户输入的明文密码
    :param hashed: 数据库中存储的密文
    :return: true=密码正确, false=密码不同
    """
    try:
        # 从密文中提取盐, 重新计算一遍, 对比结果
        return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("utf-8"))
    except ValueError:
        # 密文格式不正确(比如数据库里存的是旧数据), 直接返回密码错误
        return False


def get_user_id(current_user: dict) -> int:
    """
    从当前登录用户信息中获取用户ID
    :param current_user:
    :return:
    """
    user_id = current_user.get("userId")
    if user_id is None:
        raise ServiceError("获取用户信息失败")
    return user_id
