# 创建fastapi应用实例(整个后端就靠它干活)
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from loguru import logger

from core.config import settings
from core.exception_handler import register_exception_handlers
from routers import user, index, login, profile, role, menu, chat, extract, rag, agent, team, harness, agentic_rag, \
    search, research, image, audio, cu


# 生命周期管理器: 应用启动/关闭时自动执行(on_event写法已弃用, 官方推荐lifespan)
@asynccontextmanager
async def lifespan(app: FastAPI):
    # ---- 启动阶段(相当于以前的startup事件) ----
    banner = (
        "\n------------------------------------------\n"
        "  FastAPI权限系统 启动成功!\n"
        f"  接口文档地址: http://localhost:{settings.server_port}/docs\n"
        f"  后端首页地址: http://localhost:{settings.server_port}/\n"
        "------------------------------------------"
    )
    logger.info(banner)
    # yield 之前是启动逻辑, 之后是关闭逻辑
    yield
    # ---- 关闭阶段(相当于以前的shutdown事件): 目前暂无需要清理的资源 ----


app = FastAPI(title="FastAPI权限系统",
              docs_url="/docs",
              redoc_url="/redoc",
              lifespan=lifespan)

# 注册全局异常处理器
register_exception_handlers(app)

# 注册路由(以后每写一个路由文件, 就在这里注册一次)
app.include_router(index.router)
app.include_router(login.router)
app.include_router(user.router)
app.include_router(profile.router)
app.include_router(role.router)
app.include_router(menu.router)
app.include_router(chat.router)
app.include_router(extract.router)
app.include_router(rag.router)
app.include_router(agent.router)
app.include_router(team.router)
app.include_router(harness.router)
app.include_router(agentic_rag.router)
app.include_router(search.router)
app.include_router(research.router)
app.include_router(image.router)
app.include_router(audio.router)
app.include_router(audio.ws_router)
app.include_router(cu.router)

# 跨域配置
# 这个配置就是告诉浏览器: "允许外部网站访问我"
app.add_middleware(
    CORSMiddleware,
    # 1.允许哪些来源访问(正则.*表示允许所有来源)
    # 注意: 要配合下面的credentials=True, 必须用正则方式, 写allow_origins=["*"]是不生效的
    allow_origin_regex=".*",
    # 2.允许携带凭证(如cookies、HTTP认证信息)
    allow_credentials=True,
    # 3.允许哪些HTTP方法(GET POST PUT DELETE等等)
    allow_methods=["*"],
    # 4.允许携带哪些请求头
    allow_headers=["*"],
    # 5.预检请求的缓存时间(秒): 浏览器发送复杂请求前会先发OPTIONS预检请求, 1800秒内不用重复发
    max_age=1800,
)

# 静态资源挂载
# 比如访问 /profile/logo.png => 读取 ./file/logo.png
profile_dir = Path(settings.fast_profile)
profile_dir.mkdir(parents=True, exist_ok=True)
app.mount("/profile", StaticFiles(directory=profile_dir), name="profile")

# 媒体资源挂载: 图片/音频/机器人截图统一走 /media
media_dir = Path(settings.fast_profile)
media_dir.mkdir(parents=True, exist_ok=True)
app.mount("/media", StaticFiles(directory=media_dir), name="media")
