"""
网页机器人浏览器执行器
作用: 把 Playwright 的启动、截图、点击、填写、等待、页面差异比较和登录态保存收在一层里
为什么单独成模块: runner 只关心"打开/执行/截图", 浏览器通道、回退和清理细节不污染任务编排
"""
import datetime
import re
import shutil
from pathlib import Path

from PIL import ImageChops, Image

from core import logger
from core.config import settings

# Playwright 延迟导入:
# 后端主进程在没有安装浏览器依赖时也应该能 import app.main, 真正跑任务时才提示安装
try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover - 只有依赖缺失时才会走到
    sync_playwright = None


class CuBrowserError(Exception):
    """
    浏览器层异常
    作用: 把 Playwright 的底层报错翻译成一句能直接展示给用户的中文
    """

    def __init__(self, message: str):
        self.message = message


def _safe_label(label: str) -> str:
    """
    截图文件名只保留字母数字下划线: label是内部固定值, 这里只是防御
    """
    return re.sub(r"[^0-9A-Za-z_]+", "_", label or "shot")


class CuBrowser:
    """
    Playwright 同步浏览器封装
    用法: with CuBrowser() as b: context, page = b.new_page(...)
    注意: 同步 API 必须在没有 asyncio 事件循环的线程里跑, runner 会放在后台线程
    """

    def __init__(self, headless: bool | None = None, channel: str | None = None,
                 width: int | None = None, height: int | None = None):
        # 配置允许调用方覆盖, 测试/调试时很方便; 不传就用 .env/默认值
        self.headless = settings.cu_headless if headless is None else headless
        self.channel = settings.cu_browser_channel if channel is None else channel
        self.width = settings.cu_viewport_width if width is None else width
        self.height = settings.cu_viewport_height if height is None else height

        # 运行时对象: 不启动前都是 None, 方便 close() 统一兜底
        self._playwright = None
        self._browser = None
        # 实际使用的通道(msedge/chromium): 落库/日志里能看出回退是否发生
        self.channel_used = ""

    def __enter__(self):
        """进入 with: 启动 Playwright 和浏览器"""
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        """离开 with: 无论成功失败都关浏览器, 不让进程留一堆 Edge 子进程"""
        self.close()
        # 返回 False: 不吞掉 with 里抛出的异常
        return False

    def start(self) -> None:
        """
        启动浏览器
        顺序: 本机 Edge(channel=msedge) -> Playwright 自带 chromium
        两者都失败就抛异常, 不自动下载浏览器(下载在网络差时会卡很久)
        """
        if self._browser is not None:
            return

        if sync_playwright is None:
            raise CuBrowserError("未安装 playwright, 请先执行 pip install playwright")

        try:
            self._playwright = sync_playwright().start()
        except Exception as e:
            raise CuBrowserError(f"Playwright 启动失败: {type(e).__name__}") from e

        errors = []
        # 第一优先: 本机 Edge; channel 让 Playwright 直接找系统安装的 Edge
        if self.channel:
            try:
                self._browser = self._playwright.chromium.launch(
                    channel=self.channel, headless=self.headless
                )
                self.channel_used = self.channel
                logger.info(f"网页机器人浏览器已启动: channel={self.channel_used}, headless={self.headless}")
                return
            except Exception as e:
                errors.append(f"{self.channel}:{type(e).__name__}")
                logger.warning(f"Edge 启动失败, 尝试回退 chromium: {type(e).__name__}")

        # 第二优先: 本机已缓存的 chromium(不主动下载, 没有就报错)
        try:
            self._browser = self._playwright.chromium.launch(headless=self.headless)
            self.channel_used = "chromium"
            logger.info(f"网页机器人浏览器已启动: channel={self.channel_used}, headless={self.headless}")
            return
        except Exception as e:
            errors.append(f"chromium:{type(e).__name__}")
            logger.error(f"chromium 启动失败: {type(e).__name__}")

        # 两条路都不通: 清理 Playwright 再抛人话
        self._stop_playwright()
        raise CuBrowserError(
            "浏览器启动失败(" + ", ".join(errors) +
            "); 请确认本机 Edge 可用, 或在网络可用时执行 playwright install chromium"
        )

    def new_page(self, storage_state_path: str | None = None, url: str | None = None):
        """
        创建浏览器上下文与页面
        storage_state_path: 上次保存的 cookie/localStorage, 续跑时恢复登录态
        url: 打开哪个页面; 为空时只建页面不导航
        """
        if self._browser is None:
            raise CuBrowserError("浏览器尚未启动")

        if not self._playwright:
            raise CuBrowserError("Playwright 尚未启动")

        # 固定视口 + 缩放1: 截图像素坐标才能和鼠标坐标一一对应
        context_args = {
            "viewport": {"width": self.width, "height": self.height},
            "device_scale_factor": 1,
            "locale": "zh-CN",
        }
        state_file = Path(storage_state_path) if storage_state_path else None
        if state_file and state_file.exists():
            context_args["storage_state"] = str(state_file)

        try:
            context = self._browser.new_context(**context_args)
        except Exception as e:
            # 登录态文件损坏时不能害得整个任务起不来: 丢掉状态, 重新登录
            if "storage_state" in context_args:
                logger.warning(f"登录态文件不可用, 改为全新上下文: {type(e).__name__}")
                context_args.pop("storage_state", None)
                context = self._browser.new_context(**context_args)
            else:
                raise CuBrowserError(f"创建浏览器上下文失败: {type(e).__name__}") from e

        page = context.new_page()
        # 默认超时: 单步动作不能无限等, 30秒导航/10秒元素操作足够本地应用
        page.set_default_timeout(10000)
        page.set_default_navigation_timeout(30000)
        if url:
            self.goto(page, url)

        return context, page

    def goto(self, page, url: str) -> None:
        """
        打开页面
        用 domcontentloaded 而不是 networkidle: Vite 的 HMR websocket 会让 networkidle 永远不安静
        """
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            # SPA 首屏渲染还要一点时间, 给 Vue 挂载留余量
            page.wait_for_timeout(800)
        except Exception as e:
            raise CuBrowserError(f"打开页面失败: {url}") from e

    def page_info(self, page) -> dict:
        """读取当前页面地址与标题; 页面已关时返回空值, 不把异常抛给上层"""
        try:
            return {"url": page.url, "title": page.title()}
        except Exception:
            return {"url": "", "title": ""}

    def screenshot(self, page, task_id: int, seq: int, label: str) -> tuple[str, Path]:
        """
        截图并返回 (数据库相对路径, 磁盘绝对路径)
        相对路径以 file 根目录为基准(例如 cu/202611/1/001_before.png), 前端拼 /media 访问
        """
        month = datetime.now().strftime("%Y%m")
        # 文件根目录: 默认 ./file; 从它下面算相对路径, 前端才能用 /media 直接取
        try:
            rel_root = Path(settings.fast_cu).resolve().relative_to(Path(settings.fast_profile).resolve())
        except ValueError:
            # 配置被改成不在 file 目录下时, 兜底用 cu 作为相对前缀
            rel_root = Path("cu")

        rel_dir = rel_root / month / str(task_id)
        abs_dir = Path(settings.fast_cu) / month / str(task_id)
        abs_dir.mkdir(parents=True, exist_ok=True)

        file_name = f"{seq:03d}_{_safe_label(label)}.png"
        abs_path = (abs_dir / file_name).resolve()
        try:
            # full_page=False: 只截当前视口, 保证 1440x900 与点击坐标同一空间
            page.screenshot(path=str(abs_path), full_page=False, timeout=15000)
        except Exception as e:
            raise CuBrowserError("页面截图失败") from e

        rel_path = (rel_dir / file_name).as_posix()
        logger.info(f"网页机器人截图: task={task_id}, seq={seq}, path={rel_path}")

        return rel_path, abs_path

    def click(self, page, x: int, y: int) -> None:
        """按视觉模型的中心点点击; 坐标越界直接拒绝, 避免点到视口外"""
        if not (0 <= int(x) < self.width and 0 <= int(y) < self.height):
            raise CuBrowserError(f"点击坐标超出视口: ({x},{y})")

        try:
            page.mouse.click(int(x), int(y))
        except Exception as e:
            # 不把底层异常原文带出来, 避免页面关闭等场景刷一屏驱动日志
            raise CuBrowserError("点击操作失败") from e

    def fill(self, page, x: int, y: int, text: str) -> None:
        """
        点击输入框后清空并输入
        先 Control+A 再 Backspace: Element Plus 的输入框里可能已有默认值/上次内容
        注意: text 可能是从 .env 取出的密码, 本方法绝不打日志
        """
        if not (0 <= int(x) < self.width and 0 <= int(y) < self.height):
            raise CuBrowserError(f"填写坐标超出视口: ({x},{y})")

        try:
            page.mouse.click(int(x), int(y))
            page.keyboard.press("Control+A")
            page.keyboard.press("Backspace")
            # delay=30: 逐字输入更接近真人, 也让前端 v-model 有机会逐字更新
            page.keyboard.type(text, delay=30)
        except Exception as e:
            raise CuBrowserError("填写操作失败") from e

    def wait(self, page, seconds: float) -> None:
        """显式等待: 动作是 wait 时按模型给的秒数歇一会, 上限30秒"""
        seconds = max(0.0, min(30.0, float(seconds or 0)))
        page.wait_for_timeout(int(seconds * 1000))

    def settle(self, page) -> None:
        """
        动作后的稳定等待
        点击登录后可能发生路由跳转, 先等固定时间再尝试等 DOM, 失败也不影响截图
        """
        try:
            page.wait_for_timeout(settings.cu_step_wait_ms)
            page.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:
            # 跳转过程中 DOM 状态可能瞬时不可查, 这里不是错误, 直接继续截图
            pass

    @staticmethod
    def compare(before_path: str | Path, after_path: str | Path) -> tuple[bool, float]:
        """
        比较动作前后截图的像素差异
        返回 (是否有明显变化, 差异像素占比)
        阈值 0.02%: 文字出现/表单校验提示都够触发, 又不会被抗锯齿噪点骗到
        """
        try:
            with Image.open(before_path) as before, Image.open(after_path) as after:
                # 截图尺寸变化(例如缩放)直接视为页面变化
                if before.size != after.size:
                    return True, 1.0
                diff = ImageChops.difference(before.convert("RGB"), after.convert("RGB"))
                # 转灰度后按直方图统计: 13 以上的亮度差才算"真的变了"
                histogram = diff.convert("L").histogram()
                changed_pixels = sum(histogram[13:])
                total_pixels = before.size[0] * before.size[1]
                ratio = changed_pixels / total_pixels if total_pixels else 0.0
                return ratio > 0.0002, round(ratio, 6)
        except Exception:
            # 图片打不开时不谎报"没变化", 交给上层按有变化继续
            return True, 1.0

    def state_path(self, task_id: int) -> Path:
        """登录态文件路径: 放在 .cu_state 下, 不在 /media 公开目录里"""
        state_dir = Path(settings.cu_state_dir)
        state_dir.mkdir(parents=True, exist_ok=True)

        return (state_dir / f"{task_id}.json").resolve()

    def save_storage_state(self, context, task_id: int) -> str:
        """保存 cookie/localStorage, 供进程重启后续跑恢复登录态"""
        path = self.state_path(task_id)
        try:
            context.storage_state(path=str(path))
        except Exception as e:
            # 保存失败只影响续跑能力, 不影响当前任务继续; 记 warning 不中断
            logger.warning(f"保存浏览器登录态失败: task={task_id}, {type(e).__name__}")

            return ""

        return str(path)

    def clear_state(self, task_id: int) -> None:
        """任务完成/拒绝后删掉登录态文件, 避免长期保留 cookie"""
        try:
            self.state_path(task_id).unlink(missing_ok=True)
        except Exception:
            pass

    def clear_task_screenshots(self, task_id: int) -> None:
        """删除某任务的所有截图: 只用于临时冒烟脚本的现场清理"""
        root = Path(settings.fast_cu)
        if not root.exists():
            return
        for month_dir in root.iterdir():
            if not month_dir.is_dir():
                continue
            target = month_dir / str(task_id)
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)

    def _stop_playwright(self) -> None:
        """只停 Playwright 驱动, 供启动失败时清理"""
        if self._playwright is not None:
            try:
                self._playwright.stop()
            except Exception:
                pass
            self._playwright = None

    def close(self) -> None:
        """统一收尾: 先关浏览器(会带走所有上下文), 再停 Playwright"""
        if self._browser is not None:
            try:
                self._browser.close()
            except Exception:
                pass
            self._browser = None
        self._stop_playwright()
        self.channel_used = ""
