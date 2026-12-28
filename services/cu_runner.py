"""
网页机器人执行循环
作用: 把"计划 -> 开浏览器 -> 截图识别 -> 决策 -> 审批 -> 执行 -> 验证"串成一条可落库、可续跑的流水线
设计原因: 执行循环要同时管浏览器、模型、数据库和人工审批, 单独成模块避免路由/服务层变成大杂烩
"""
import threading
import time
from pathlib import Path

from core import logger
from core.config import settings
from core.exception_handler import ServiceError
from db.session import SessionLocal
from models import CuTask
from services import cu_service, cu_model
from services.cu_browser import CuBrowser, CuBrowserError
from services.cu_model import CuDecision, CuModelError
from services.llm_client import LLMServiceError

# 动作中文名: 时间线标题/审批卡展示用
_ACTION_LABELS = {"click": "点击", "fill": "填写", "wait": "等待", "done": "完成", "fail": "放弃"}
# 终态: 这些状态不再继续跑
_TERMINAL_STATUSES = ("done", "failed", "rejected")


class ApprovalGate:
    """
    审批闸门
    一个任务暂停时挂一个: 后端线程在 Event 上等, 审批接口把人的决定塞进来
    """

    def __init__(self):
        # 等待事件: 审批接口 set 之后, 后台线程立刻醒
        self._event = threading.Event()
        # 保护决定字段, 避免审批接口和后台线程同时读写
        self._lock = threading.Lock()
        self.approved = False
        self.reason = ""
        self.decided = False

    def decide(self, approved: bool, reason: str) -> bool:
        """写入人的决定; 返回 False 表示这张审批单已经被处理过"""
        with self._lock:
            if self.decided:
                return False
            self.decided = True
            self.approved = bool(approved)
            self.reason = reason or ""
            self._event.set()
            return True

    def wait(self, timeout: float) -> bool:
        """等审批: 返回 False 表示超时"""
        return self._event.wait(timeout)


# 活动任务: 同一任务不允许两个线程同时跑
_ACTIVE: set[int] = set()

# 审批闸门: task_id -> ApprovalGate, 仅进程内有效; 进程重启后走数据库续跑
_GATES: dict[int, ApprovalGate] = {}

# 模块级锁: 活动集合和闸门字典都靠它保护
_LOCK = threading.Lock()


def _register_gate(task_id: int, gate: ApprovalGate) -> None:
    """注册闸门: 必须先于"任务状态落 waiting_approval"执行, 否则审批接口会误判为无活动暂停点"""
    with _LOCK:
        _GATES[task_id] = gate


def _unregister_gate(task_id: int, gate: ApprovalGate | None = None) -> None:
    """注销闸门; 传 gate 时只注销自己那一个, 避免误删后来者"""
    with _LOCK:
        current = _GATES.get(task_id)
        if current is not None and (gate is None or current is gate):
            _GATES.pop(task_id, None)


def _get_gate(task_id: int) -> ApprovalGate | None:
    """取审批闸门: 审批接口先看它, 有闸门就纯内存唤醒"""
    with _LOCK:
        return _GATES.get(task_id)


def _is_active(task_id: int) -> bool:
    """任务是否有活动线程"""
    with _LOCK:
        return task_id in _ACTIVE


def _clear_state_file(task_id: int) -> None:
    """删除登录态文件: 任务完成/拒绝后不长期保留 cookie"""
    try:
        (Path(settings.cu_state_dir) / f"{task_id}.json").unlink(missing_ok=True)
    except Exception:
        pass


def _error_message(exc: Exception) -> str:
    """把异常翻译成可展示的人话; 不把底层堆栈/请求体带出去"""
    message = getattr(exc, "message", None) or str(exc) or type(exc).__name__

    return str(message)[:500]


def _decision_view(decision: CuDecision) -> dict:
    """
    决策出参的脱敏版本
    原始 text 可能是 $DEMO_PASSWORD 占位符, 直接落库没问题; 但为了UI干净统一显示 ***
    """
    data = decision.model_dump(by_alias=True)
    data["text"] = cu_model.display_text(decision.text)

    return data


def _resolve_by_name(elements: list[dict], name: str) -> dict | None:
    """按名称找视觉元素: 先精确, 再包含匹配; 续跑时用它刷新已批准动作的坐标"""
    name = (name or "").strip()
    if not name:
        return None

    for element in elements:
        if (element.get("name") or "") == name:
            return element

    for element in elements:
        candidate = element.get("name") or ""
        if candidate and (name in candidate or candidate in name):
            return element

    return None


def _resolve_element(decision: CuDecision, elements: list[dict]) -> dict | None:
    """
    决策 -> 视觉元素
    优先按编号, 编号不合法再按名称; 执行层只认视觉坐标, 不认决策模型自己编的坐标
    """
    index = decision.element_index
    if index is not None and 1 <= int(index) <= len(elements):
        return elements[int(index) - 1]

    return _resolve_by_name(elements, decision.element_name)


class _SegmentRunner:
    """
    一次执行段: 从打开浏览器到 done/failed/rejected/等审批
    续跑会新建一个段, 凭 storage_state + last_url 接着跑
    """

    def __init__(self, task_id: int, resume: bool = False):
        self.task_id = task_id
        self.resume = bool(resume)
        self.db = None
        self.task: CuTask | None = None
        self.browser: CuBrowser | None = None
        self.context = None
        self.page = None
        # 当前轮次/截图序号: 续跑时从库里最大值接着编
        self.round_no = 0
        self.shot_seq = 1
        # 本段计时与审批等待耗时(审批干等不计入执行耗时)
        self.started = 0.0
        self.waiting_ms = 0.0
        # 最近动作与连续无变化轮数, 喂给决策模型避免原地打转
        self.history: list[dict] = []
        self.no_change = 0

    def run(self) -> None:
        """执行段主流程: 准备 -> 浏览器循环 -> 收尾; 所有异常都要落 failed"""
        self.db = SessionLocal()
        try:
            self.task = self.db.get(CuTask, self.task_id)
            if self.task is None:
                logger.warning(f"网页机器人任务不存在: task={self.task_id}")
                return

            if self.task.status in _TERMINAL_STATUSES:
                return

            self.started = time.perf_counter()
            self.round_no = cu_service.latest_round(self.db, self.task_id)
            self.shot_seq = int(self.task.current_step or 0) + 1
            self.history, self.no_change = self._load_history()
            self.task.status = "running"
            self.task.error_msg = None
            self.db.commit()
            logger.info(f"网页机器人执行段开始: task={self.task_id}, resume={self.resume}, round={self.round_no}")

            # 产品顺序: 先生成计划, 再开浏览器; 计划失败就无需启动浏览器
            self._ensure_plan()
            if self.resume:
                self._add_resume_step()
            self._close_stale_pending()

            self.browser = CuBrowser()
            with self.browser:
                self._open_page()
                try:
                    self._execute_approved_if_any()
                    self._loop()
                except (CuBrowserError, CuModelError, LLMServiceError, ServiceError) as e:
                    self._fail(_error_message(e), page=self.page)
                except Exception as e:
                    logger.exception(f"网页机器人执行异常: task={self.task_id}")
                    self._fail(f"未预期异常: {type(e).__name__}", page=self.page)
                finally:
                    # 只有正常完成/用户拒绝才删登录态; 失败保留, 方便续跑
                    if self.task is not None and self.task.status in ("done", "rejected"):
                        self.browser.clear_state(self.task_id)

            status = self.task.status if self.task else "unknown"
            logger.info(f"网页机器人执行段结束: task={self.task_id}, status={status}")
        except (CuBrowserError, CuModelError, LLMServiceError, ServiceError) as e:
            self._fail(_error_message(e))
        except Exception as e:
            logger.exception(f"网页机器人启动异常: task={self.task_id}")
            self._fail(f"未预期异常: {type(e).__name__}")
        finally:
            _unregister_gate(self.task_id)
            if self.db is not None:
                try:
                    self.db.close()
                except Exception:
                    pass

    # ---------- 准备阶段 ----------

    def _load_history(self) -> tuple[list[dict], int]:
        """
        从库里捞最近动作, 续跑时也能接上上下文
        连续无变化从尾部往前数, 让续跑一上来就知道模型是不是在打转
        """
        steps = cu_service.get_steps(self.db, self.task_id)
        actions = [step for step in steps if step.kind == "action"]
        history = [{
            "round": step.round_no,
            "action": step.action,
            "target": step.target_name or "",
            "changed": step.changed,
        } for step in actions[-6:]]
        no_change = 0
        for step in reversed(actions):
            if step.changed is False:
                no_change += 1
            else:
                break
        return history, min(no_change, 3)

    def _ensure_plan(self) -> None:
        """没有计划就先让计划模型生成; 已有计划(续跑)直接复用, 不重复烧token"""
        if self.task.plan:
            return

        plan, usage = cu_model.make_plan(self.task.goal, self.task.start_url)
        cu_service.add_usage(self.task, usage)
        self.task.plan = plan.model_dump(by_alias=True)
        cu_service.add_step(
            self.db, self.task, 0, "plan", "生成执行计划",
            detail={"plan": self.task.plan, "usage": usage},
            task_status="running",
        )

    def _add_resume_step(self) -> None:
        """续跑留痕: 前端时间线能看出这是第几次接着跑、从哪个页面接"""
        self.task.resume_count = int(self.task.resume_count or 0) + 1
        cu_service.add_step(
            self.db, self.task, self.round_no, "resume", "续跑任务",
            detail={
                "resumeCount": self.task.resume_count,
                "lastUrl": self.task.last_url,
                "remainingSteps": max(0, settings.cu_max_steps - self.round_no),
            },
            task_status="running",
        )

    def _close_stale_pending(self) -> None:
        """
        续跑时如果还挂着一张未签字的审批单(进程中断残留), 先作废
        安全原则: 没人签过字的危险动作, 续跑也不能偷偷执行
        """
        if not self.resume:
            return

        pending = cu_service.pending_approval(self.db, self.task_id)
        if pending is None:
            return

        cu_service.mark_approval(
            self.db, self.task, pending, "failed",
            reason="审批随进程中断, 未执行", executed=False,
        )

    def _open_page(self) -> None:
        """恢复登录态并打开上次停留的页面; 没有历史就回起始页"""
        state_file = self.browser.state_path(self.task_id)
        storage = str(state_file) if state_file.exists() else None
        url = self.task.last_url or self.task.start_url or settings.cu_target_url
        self.context, self.page = self.browser.new_page(storage, url)
        logger.info(f"网页机器人页面已打开: task={self.task_id}, url={url}, channel={self.browser.channel_used}")

    # ---------- 续跑补执行已批准动作 ----------

    def _execute_approved_if_any(self) -> None:
        """
        进程重启后, 人的批准还躺在库里: 续跑段先把这一下补执行
        为什么重新截图识别: 浏览器是新的, 页面可能已经滚动/变化, 不能盲点旧坐标
        """
        if not self.resume:
            return
        approval = cu_service.approved_unexecuted(self.db, self.task_id)
        if approval is None:
            return

        action_data = dict((approval.detail or {}).get("action") or {})
        action = action_data.get("action")
        if action not in ("click", "fill", "wait"):
            cu_service.mark_approval(
                self.db, self.task, approval, "failed",
                reason="批文缺少可执行动作快照", executed=False,
            )

            return

        round_no = max(self.round_no, int(approval.round_no or 0))
        self.round_no = round_no
        before = self._shot("resume_before")
        info = self._page_info()
        elements, usage = cu_model.observe(str(before[1]), info)
        cu_service.add_usage(self.task, usage)
        cu_service.add_step(
            self.db, self.task, round_no, "observe", "续跑 · 重新识别页面",
            detail={
                "elements": elements,
                "count": len(elements),
                "usage": usage,
                "resumedApprovalSeq": approval.seq,
                "browserChannel": self.browser.channel_used,
            },
            screenshot_path=before[0], page_url=info.get("url") or "",
            page_title=info.get("title") or "",
        )

        target_name = action_data.get("targetName") or action_data.get("elementName") or ""
        element = _resolve_by_name(elements, target_name) if target_name else None
        if action != "wait" and element is None:
            # 找不到原目标就不能拿旧坐标硬点: 宁可失败让用户重新下达
            cu_service.mark_approval(
                self.db, self.task, approval, "failed",
                reason="续跑时未找到已批准的目标元素", executed=False,
            )
            self._fail("续跑时未找到已批准的目标元素", page=self.page)

            return
        if element is not None:
            action_data["x"] = element.get("x")
            action_data["y"] = element.get("y")
            action_data["targetName"] = element.get("name")

        try:
            self._execute_and_record(
                action_data, element, before, info, danger=True,
                round_no=round_no, approval_seq=approval.seq, resumed=True,
            )
        finally:
            try:
                cu_service.mark_approval_executed(self.db, approval)
            except Exception:
                logger.exception(f"标记续跑审批已执行失败: task={self.task_id}, seq={approval.seq}")

        if self.no_change >= 3:
            self._fail("页面连续3轮没有变化", page=self.page)

    # ---------- 主循环 ----------

    def _loop(self) -> None:
        """截图 -> 识别 -> 决策 -> (审批) -> 执行 -> 验证, 直到终态或轮数上限"""
        while self.task.status not in _TERMINAL_STATUSES:
            if self.round_no >= settings.cu_max_steps:
                self._fail(f"达到最大执行轮数({settings.cu_max_steps})", page=self.page)
                return
            self.round_no += 1
            round_no = self.round_no

            # 1. 观察: 截图 + 视觉模型找元素
            before = self._shot("before")
            info = self._page_info()
            elements, usage = cu_model.observe(str(before[1]), info)
            cu_service.add_usage(self.task, usage)
            cu_service.add_step(
                self.db, self.task, round_no, "observe", f"第{round_no}轮 · 观察页面",
                detail={
                    "elements": elements,
                    "count": len(elements),
                    "usage": usage,
                    "browserChannel": self.browser.channel_used,
                },
                screenshot_path=before[0], page_url=info.get("url") or "",
                page_title=info.get("title") or "",
            )

            # 2. 决策: 把目标/计划/当前页/元素/最近动作一起给模型
            last_changed = self.history[-1]["changed"] if self.history else None
            decision, usage = cu_model.decide(
                self.task.goal, self.task.plan, info, elements, self.history,
                str(before[1]), last_changed, self.no_change,
            )
            cu_service.add_usage(self.task, usage)
            element = _resolve_element(decision, elements)
            target_name = element["name"] if element else decision.element_name
            danger, danger_reason = cu_model.is_dangerous(decision, target_name)
            decision_view = _decision_view(decision)
            action_label = _ACTION_LABELS.get(decision.action, decision.action)
            title = f"第{round_no}轮 · 决策: {action_label}"
            if target_name and decision.action in ("click", "fill"):
                title += f" {target_name}"

            cu_service.add_step(
                self.db, self.task, round_no, "decision", title,
                detail={
                    "decision": decision_view,
                    "element": element,
                    "danger": danger,
                    "dangerReason": danger_reason,
                    "usage": usage,
                },
                action=decision.action, target_name=target_name,
                target_x=element["x"] if element else None,
                target_y=element["y"] if element else None,
                input_text=decision_view.get("text") or None,
                danger=danger,
            )

            # 3. 终局动作
            if decision.action == "done":
                self._finish_done(decision, page=self.page)
                return

            if decision.action == "fail":
                self._fail(decision.reason or decision.expect or "模型判断无法继续", page=self.page)
                return

            # 4. 等待动作: 不需要元素, 直接执行并验证
            if decision.action == "wait":
                action_data = {
                    "action": "wait", "targetName": "等待", "x": None, "y": None,
                    "text": "", "textDisplay": "", "seconds": decision.seconds,
                    "expect": decision.expect,
                }
                self._execute_and_record(action_data, None, before, info, danger=False, round_no=round_no)
                if self.no_change >= 3:
                    self._fail("页面连续3轮没有变化", page=self.page)
                    return

                continue

            # 5. click/fill: 必须有视觉元素; 填表必须有内容
            if element is None:
                self._fail("决策没有选中有效元素", page=self.page)
                return

            if decision.action == "fill" and not (decision.text or "").strip():
                self._fail("决策要求填写但内容为空", page=self.page)
                return

            action_data = {
                "action": decision.action,
                "targetName": element["name"],
                "x": element["x"],
                "y": element["y"],
                "text": decision.text or "",
                "textDisplay": cu_model.display_text(decision.text),
                "seconds": decision.seconds,
                "expect": decision.expect,
            }

            # 6. 危险动作: 先暂停等审批; 普通动作直接执行
            if danger:
                self._handle_approval(action_data, element, before, info, round_no,
                                      danger_reason, decision_view)
                if self.task.status in _TERMINAL_STATUSES:
                    return

                if self.no_change >= 3:
                    self._fail("页面连续3轮没有变化", page=self.page)
                    return

                continue

            self._execute_and_record(action_data, element, before, info, danger=False, round_no=round_no)
            if self.no_change >= 3:
                self._fail("页面连续3轮没有变化", page=self.page)

                return

    # ---------- 危险动作审批 ----------

    def _handle_approval(self, action_data: dict, element: dict, before: tuple[str, Path],
                         before_info: dict, round_no: int, danger_reason: str,
                         decision_view: dict) -> None:
        """
        暂停等审批
        顺序很重要: 先注册闸门, 再落 waiting_approval; 这样审批接口在任意时刻都能找到暂停点
        """
        gate = ApprovalGate()
        _register_gate(self.task_id, gate)
        approval = None
        got = False
        try:
            raw_text = action_data.get("text") or ""
            display = cu_model.display_text(raw_text)
            # 审批快照要留给重启后续跑: 占位符可保留; 普通文本可保留;
            # 只有"看起来是真实凭据但又不是占位符"的文本才清空, 守住凭据不落库
            keep_text = raw_text if (
                cu_model.is_credential_placeholder(raw_text) or
                (raw_text and display != "***")
            ) else ""
            snapshot = {
                "action": action_data.get("action"),
                "targetName": action_data.get("targetName") or "",
                "elementName": action_data.get("targetName") or "",
                "x": action_data.get("x"),
                "y": action_data.get("y"),
                "text": keep_text,
                "textDisplay": display,
                "seconds": action_data.get("seconds") or 0,
                "expect": action_data.get("expect") or "",
            }
            approval = cu_service.add_step(
                self.db, self.task, round_no, "approval",
                (f"第{round_no}轮 · 等待审批: "
                 f"{_ACTION_LABELS.get(action_data.get('action'), '')} {snapshot['targetName']}").strip(),
                status="pending",
                detail={
                    "action": snapshot,
                    "dangerReason": danger_reason,
                    "decision": decision_view,
                    "screenshot": before[0],
                    "pageUrl": before_info.get("url") or "",
                    "executed": False,
                },
                action=action_data.get("action"),
                target_name=snapshot["targetName"],
                target_x=snapshot["x"],
                target_y=snapshot["y"],
                input_text=display or None,
                danger=True,
                screenshot_path=before[0],
                page_url=before_info.get("url") or "",
                page_title=before_info.get("title") or "",
                task_status="waiting_approval",
            )
            # 审批期间线程会一直等, 先把登录态存好: 进程重启也能恢复
            self.browser.save_storage_state(self.context, self.task_id)
            wait_started = time.perf_counter()
            got = gate.wait(settings.cu_approval_timeout_s)
            self.waiting_ms += (time.perf_counter() - wait_started) * 1000
        finally:
            _unregister_gate(self.task_id, gate)

        if approval is None:
            return

        if not got:
            # 超时不是"拒绝": 审批单标失败, 任务按失败收尾, 登录态保留可续跑
            cu_service.mark_approval(
                self.db, self.task, approval, "failed",
                reason="等待人工审批超时", executed=False,
            )
            self._fail("等待人工审批超时", page=self.page)

            return
        if not gate.approved:
            cu_service.mark_approval(
                self.db, self.task, approval, "rejected",
                reason=gate.reason, executed=False,
            )
            self._finish_rejected(gate.reason, page=self.page)

            return

        # 批准: 放行并执行; 无论执行成败都标记"已尝试", 避免续跑自动重放危险动作
        cu_service.mark_approval(
            self.db, self.task, approval, "approved",
            reason=gate.reason, executed=False, task_status="running",
        )
        try:
            self._execute_and_record(
                action_data, element, before, before_info, danger=True,
                round_no=round_no, approval_seq=approval.seq,
            )
        finally:
            try:
                cu_service.mark_approval_executed(self.db, approval)
            except Exception:
                logger.exception(f"标记审批已执行失败: task={self.task_id}, seq={approval.seq}")

    # ---------- 执行与验证 ----------

    def _execute_and_record(self, action_data: dict, element: dict | None, before: tuple[str, Path],
                            before_info: dict, danger: bool, round_no: int | None = None,
                            approval_seq: int | None = None, resumed: bool = False) -> dict:
        """
        执行一个动作 -> 截图 -> 比较变化 -> 落 action 步骤
        round_no 允许调用方显式传入: 续跑补执行已批准动作时, 动作属于上一轮审批
        """
        if round_no is None:
            round_no = self.round_no

        result = self._execute_action(action_data, before, before_info)
        action = action_data.get("action")
        target_name = action_data.get("targetName") or ""
        label = _ACTION_LABELS.get(action, action or "")
        title = f"第{round_no}轮 · {'续跑执行' if resumed else '执行'}{label}"
        if target_name and action != "wait":
            title += f" {target_name}"

        # 动作明细里只留占位符或普通文本; 看起来像真实凭据又不是占位符的文本清空
        raw_text = action_data.get("text") or ""
        display = result.get("textDisplay") or ""
        safe_text = raw_text if (
            cu_model.is_credential_placeholder(raw_text) or
            (raw_text and display != "***")
        ) else ""

        cu_service.add_step(
            self.db, self.task, round_no, "action", title,
            detail={
                "action": action,
                "targetName": target_name,
                "x": result.get("x"),
                "y": result.get("y"),
                "text": safe_text,
                "textDisplay": display,
                "credential": result.get("credential"),
                "changed": result["changed"],
                "urlChanged": result["urlChanged"],
                "titleChanged": result["titleChanged"],
                "beforeScreenshot": result["beforeRel"],
                "afterScreenshot": result["afterRel"],
                "approvalSeq": approval_seq,
                "resumedApproval": bool(resumed),
            },
            action=action,
            target_name=target_name,
            target_x=result.get("x"),
            target_y=result.get("y"),
            input_text=display or None,
            danger=danger,
            screenshot_path=result["afterRel"],
            page_url=result["pageUrl"],
            page_title=result["pageTitle"],
            changed=result["changed"],
            diff_ratio=result["diffRatio"],
            duration_ms=result["durationMs"],
        )

        self.history.append({
            "round": round_no, "action": action,
            "target": target_name, "changed": result["changed"],
        })
        self.history = self.history[-6:]
        self.no_change = 0 if result["changed"] else self.no_change + 1

        return result

    def _execute_action(self, action_data: dict, before: tuple[str, Path], before_info: dict) -> dict:
        """
        真正碰浏览器的一层: 点击/填写/等待 -> 稳定等待 -> 截图 -> 像素差异
        填写文本在这里才从 .env 换成真实值, 前面的日志/数据库只有占位符
        """
        action = action_data.get("action")
        x = action_data.get("x")
        y = action_data.get("y")
        raw_text = action_data.get("text") or ""
        text_display = cu_model.display_text(raw_text)
        credential = None
        started = time.perf_counter()

        if action == "click":
            if x is None or y is None:
                raise CuModelError("点击动作缺少坐标")

            self.browser.click(self.page, int(x), int(y))
        elif action == "fill":
            if x is None or y is None:
                raise CuModelError("填写动作缺少坐标")

            real_text, text_display, credential = cu_model.resolve_text(raw_text)
            if not real_text:
                raise CuModelError("填写内容为空")

            self.browser.fill(self.page, int(x), int(y), real_text)
        elif action == "wait":
            seconds = max(0, min(30, int(action_data.get("seconds") or 1)))
            self.browser.wait(self.page, seconds)
        else:
            raise CuModelError(f"不支持的动作: {action}")

        # 动作后给页面喘息时间, 再截"动作后"图
        self.browser.settle(self.page)
        after_rel, after_abs = self._shot("after")
        after_info = self._page_info()
        pixel_changed, ratio = CuBrowser.compare(before[1], after_abs)
        url_changed = (before_info.get("url") or "") != (after_info.get("url") or "")
        title_changed = (before_info.get("title") or "") != (after_info.get("title") or "")
        changed = bool(pixel_changed or url_changed or title_changed)

        return {
            "x": int(x) if x is not None else None,
            "y": int(y) if y is not None else None,
            "textDisplay": text_display,
            "credential": credential,
            "changed": changed,
            "diffRatio": ratio,
            "urlChanged": url_changed,
            "titleChanged": title_changed,
            "beforeRel": before[0],
            "afterRel": after_rel,
            "pageUrl": after_info.get("url") or "",
            "pageTitle": after_info.get("title") or "",
            "durationMs": round((time.perf_counter() - started) * 1000),
        }

    # ---------- 收尾 ----------

    def _finish_done(self, decision: CuDecision, page) -> None:
        """完成: 落结果 + 最终截图 + done 步骤"""
        result = (decision.reason or decision.expect or "目标已完成")[:500]
        self.task.result = result
        self.task.elapsed_ms = int(self.task.elapsed_ms or 0) + self._elapsed()
        shot = self._safe_shot("final")
        info = self._page_info()
        cu_service.add_step(
            self.db, self.task, self.round_no, "done", "任务完成",
            detail={
                "result": result,
                "successCriteria": (self.task.plan or {}).get("successCriteria"),
            },
            screenshot_path=shot,
            page_url=info.get("url") or "",
            page_title=info.get("title") or "",
            task_status="done",
        )

    def _finish_rejected(self, reason: str, page) -> None:
        """拒绝: 危险动作不执行, 任务直接终结为 rejected"""
        self.task.result = "用户拒绝执行该危险动作"
        self.task.elapsed_ms = int(self.task.elapsed_ms or 0) + self._elapsed()
        shot = self._safe_shot("rejected")
        info = self._page_info()
        cu_service.add_step(
            self.db, self.task, self.round_no, "done", "用户拒绝执行危险动作",
            status="rejected",
            detail={"reason": (reason or "")[:500]},
            screenshot_path=shot,
            page_url=info.get("url") or "",
            page_title=info.get("title") or "",
            task_status="rejected",
        )

    def _fail(self, message: str, page=None) -> None:
        """
        失败收尾: 尽量补一张现场截图, 落 error 步骤
        只做一次: 任务已经是终态就直接返回, 避免外层再补一遍重复步骤
        """
        message = (message or "未知错误")[:500]
        try:
            self.db.rollback()
            task = self.db.get(CuTask, self.task_id)
            if task is None:
                return

            if task.status in _TERMINAL_STATUSES:
                self.task = task
                return

            shot = None
            if page is not None and self.browser is not None:
                try:
                    shot = self._shot("error")[0]
                except Exception:
                    shot = None

            info = self._page_info() if page is not None else {}
            task.status = "failed"
            task.error_msg = message
            task.elapsed_ms = int(task.elapsed_ms or 0) + self._elapsed()
            cu_service.add_step(
                self.db, task, self.round_no, "error", "任务失败",
                status="failed", detail={"message": message}, error_msg=message,
                screenshot_path=shot,
                page_url=info.get("url") or "",
                page_title=info.get("title") or "",
                task_status="failed",
            )
            self.task = task
        except Exception:
            logger.exception(f"网页机器人失败收尾异常: task={self.task_id}")
            # 最后兜底: 至少把任务状态改掉, 步骤落不进去也不能让任务永远 running
            try:
                self.db.rollback()
                task = self.db.get(CuTask, self.task_id)
                if task is not None:
                    task.status = "failed"
                    task.error_msg = message
                    self.db.commit()
                    self.task = task
            except Exception:
                self.db.rollback()

    def _elapsed(self) -> int:
        """本段执行耗时(毫秒): 扣掉人工审批干等的时间"""
        if not self.started:
            return 0

        return max(0, round((time.perf_counter() - self.started) * 1000 - self.waiting_ms))

    # ---------- 小工具 ----------

    def _shot(self, label: str) -> tuple[str, Path]:
        """截图: 编号自增, 同任务内文件名唯一"""
        seq = self.shot_seq
        self.shot_seq += 1

        return self.browser.screenshot(self.page, self.task_id, seq, label)

    def _safe_shot(self, label: str) -> str | None:
        """收尾截图: 截不到也不影响任务状态落库"""
        try:
            return self._shot(label)[0]
        except Exception:
            return None

    def _page_info(self) -> dict:
        """当前页面地址/标题; 页面不可用时返回空字典"""
        if self.browser is None or self.page is None:
            return {}

        return self.browser.page_info(self.page)


def _thread_entry(task_id: int, resume: bool) -> None:
    """
    后台线程入口
    正常异常由 _SegmentRunner 自己收尾; 这里只兜最外层, 并保证活动标记一定释放
    """
    try:
        _SegmentRunner(task_id, resume).run()
    except Exception:
        logger.exception(f"网页机器人线程异常: task={task_id}")
    finally:
        with _LOCK:
            _ACTIVE.discard(task_id)


def start_task(task_id: int, resume: bool = False) -> bool:
    """
    启动一个执行段
    返回 False 表示该任务已有活动线程; 并发超限则抛 ServiceError 让路由层提示用户
    """
    with _LOCK:
        if task_id in _ACTIVE:
            return False

        if len(_ACTIVE) >= settings.cu_max_concurrent:
            raise ServiceError(
                f"同时执行的网页机器人任务过多(上限{settings.cu_max_concurrent}), 请稍后再试"
            )

        _ACTIVE.add(task_id)
        thread = threading.Thread(
            target=_thread_entry, args=(task_id, resume),
            daemon=True, name=f"cu-task-{task_id}",
        )

        try:
            thread.start()
        except Exception:
            _ACTIVE.discard(task_id)
            raise
    logger.info(f"网页机器人任务已排程: task={task_id}, resume={resume}")

    return True


def approve_task(task_id: int, approved: bool, reason: str) -> str:
    """
    审批入口: 优先唤醒进程内闸门; 进程重启过没有闸门时, 落库并启动续跑段补执行
    返回 live/resume/rejected, 方便路由层返回不同提示
    """
    gate = _get_gate(task_id)
    if gate is not None:
        gate.decide(approved, reason)

        return "live"

    # 有活动线程但没有闸门: 任务可能正在执行, 也可能在超时边界上, 不抢着改库
    if _is_active(task_id):
        raise ServiceError("任务正在执行中, 当前没有可审批的暂停点")

    db = SessionLocal()
    try:
        task = db.get(CuTask, task_id)
        if task is None:
            raise ServiceError("任务不存在")

        if task.status != "waiting_approval":
            raise ServiceError("该任务当前不在等待审批状态")

        pending = cu_service.pending_approval(db, task_id)
        if pending is None:
            raise ServiceError("没有待审批动作")

        if approved:
            cu_service.mark_approval(
                db, task, pending, "approved", reason=reason,
                executed=False, task_status="running",
            )

            try:
                started = start_task(task_id, resume=True)
            except Exception as e:
                task.status = "failed"
                task.error_msg = f"审批已记录, 但任务启动失败: {_error_message(e)}"
                db.commit()
                raise

            if not started:
                task.status = "failed"
                task.error_msg = "审批已记录, 但任务启动失败"
                db.commit()
                raise ServiceError("任务启动失败, 请稍后点续跑")
            logger.info(f"网页机器人审批通过并启动续跑: task={task_id}, seq={pending.seq}")

            return "resume"

        cu_service.mark_approval(
            db, task, pending, "rejected", reason=reason,
            executed=False, task_status="rejected",
        )
        task.result = "用户拒绝执行该危险动作"
        cu_service.add_step(
            db, task, pending.round_no, "done", "用户拒绝执行危险动作",
            status="rejected", detail={"reason": reason or ""},
            screenshot_path=pending.screenshot_path,
            page_url=pending.page_url, page_title=pending.page_title,
            task_status="rejected",
        )
        _clear_state_file(task_id)
        logger.info(f"网页机器人审批拒绝: task={task_id}, seq={pending.seq}")

        return "rejected"
    finally:
        db.close()


def resume_task(task_id: int) -> str:
    """
    续跑入口: 失败/断线/等待中(但无待审批单)的任务可以从库里的 last_url + storage_state 接着跑
    """
    if _is_active(task_id):
        raise ServiceError("任务正在执行中, 无需续跑")

    db = SessionLocal()
    try:
        task = db.get(CuTask, task_id)
        if task is None:
            raise ServiceError("任务不存在")

        if task.status not in ("failed", "waiting_approval", "running"):
            raise ServiceError("该任务已结束, 无需续跑")

        if task.status == "waiting_approval" and cu_service.pending_approval(db, task_id) is not None:
            raise ServiceError("请先批准或拒绝当前审批")

        if not start_task(task_id, resume=True):
            raise ServiceError("任务正在执行中, 无需续跑")
        logger.info(f"网页机器人续跑已排程: task={task_id}")

        return "started"
    finally:
        db.close()
