"""
程序基本配置
作用: 读取.env 文件中的配置项, 供整个项目使用
相当于整个系统的"配置读取中心"
"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # 告诉pydantic_settings: 去哪里读取配置文件
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    # 文件上传路径
    fast_profile: str = "./file"
    # 图像文件目录
    fast_image: str = "./file/image"
    # 音频文件目录
    fast_audio: str = "./file/audio"
    # 机器人截图目录
    fast_cu: str = "./file/cu"

    # 网页机器人(Computer Use)配置
    # 固定视口: 必须与视觉提示词约定的截图尺寸一致, 模型回报的坐标才能直接当鼠标坐标用
    cu_viewport_width: int = 1440
    cu_viewport_height: int = 900
    # 默认无头: 服务端不弹浏览器窗口, 截图与点击仍按完整视口进行
    cu_headless: bool = True
    # 优先用本机 Edge; 启动失败时由浏览器层回退到 Playwright 自带 chromium
    cu_browser_channel: str = "msedge"
    # 演示默认目标: 本系统前端登录页; 前端页面允许用户改成别的 http/https 地址
    cu_target_url: str = "http://localhost:90/login"
    # 单任务最多执行轮数: 防止模型原地打转, 也控制模型调用成本
    cu_max_steps: int = 12
    # 动作后等待页面稳定的毫秒数: 登录跳转与表单校验都需要一点时间
    cu_step_wait_ms: int = 1500
    # 人工审批等待上限(秒): 超时按失败收尾, 不留下永远挂着的浏览器线程
    cu_approval_timeout_s: int = 1800
    # 同时执行的网页机器人任务上限: 每个任务占一个浏览器线程, 不宜过多
    cu_max_concurrent: int = 2
    # 演示账号凭据: 只从 .env 读取; 代码、日志、数据库都只出现占位符或脱敏值
    cu_demo_username: str = ""
    cu_demo_password: str = ""
    # 浏览器登录态(cookie/localStorage)目录: 必须放在 /media 公开目录之外
    cu_state_dir: str = "./.cu_state"

    # 图片上传上限(字节): 10MB
    image_max_size: int = 10 * 1024 * 1024
    # 缩略图最长边(像素)
    image_thumb_size: int = 512

    # 数据库配置
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "fastapi"
    db_user: str = "root"
    db_password: str = ""

    # 后端端口
    server_port: int = 8080

    # token配置
    # 请求头的字段名: 前端需要在请求头携带此字段传递token
    token_header: str = "Authorization"
    # 令牌密钥: 前后端约定好的"暗号", 用于加密/解密token
    token_secret: str = ""
    # 令牌有效期(分钟), 过期后需要重新登录
    token_expire_time: int = 3000

    # deepseek开放平台的密钥
    deepseek_api_key: str = ""
    # deepseek的openai兼容接口地址
    deepseek_base_url: str = "https://api.deepseek.com"

    # 阿里云百炼平台的密钥
    embedding_api_key: str = ""
    # 百炼的openAI兼容接口地址
    embedding_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    # 向量模型名
    embedding_model: str = "text-embedding-v4"

    # 百炼文生图密钥: 为空时复用 embedding 的密钥
    dashscope_api_key: str = ""

    # 重排序模型名: 百炼的gte-rerank系列, 负责"召回后再精排"
    rerank_model: str = "gte-rerank-v2"
    # 重排序接口的域名: 注意rerank走的是DashScope原生接口, 不是openai兼容那个地址
    rerank_base_url: str = "https://dashscope.aliyuncs.com"
    # 重排序专用密钥: 默认留空, 为空时自动复用百炼的embedding密钥(同一个账号一家钥匙)
    rerank_api_key: str = ""

    @property
    def database_url(self) -> str:
        """
        数据库连接地址(psycopg2格式)
        拼接后的完整地址类似:
        postgresql+psycopg2://postgres:密码@localhost:3306/fastapi
        """
        return (
            f"postgresql+psycopg2://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )


# 创建全局配置对象: 其他文件直接 from core.config import settings 使用即可
settings = Settings()
