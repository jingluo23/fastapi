"""
智能抽取-模板管理
作用: 模板的五个REST接口(新建/列表/详情/编辑/启停)
"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from core.deps import get_current_user
from db.session import get_db
from schemas.common import ajax_success
from schemas.extract import TemplateCreate, TemplateUpdate, TrialBody, RunBody
from services import extract_service

router = APIRouter(prefix="/api/extract", dependencies=[Depends(get_current_user)])


@router.post("/template")
def create_template(body: TemplateCreate, db: Session = Depends(get_db)):
    """新建模板(保存时校验Schema合法性; 场景重复拒收)"""
    return ajax_success(msg="新建成功", data=extract_service.create_template(db, body))


@router.get("/template")
def list_templates(
        page_num: int | None = Query(default=None, alias="pageNum"),
        page_size: int | None = Query(default=None, alias="pageSize"),
        scene: str | None = Query(default=None),
        db: Session = Depends(get_db),
):
    """模板分页列表(可按场景过滤)"""
    return extract_service.list_templates(db, page_num, page_size, scene)


@router.get("/template/{template_id}")
def get_template(template_id: int, db: Session = Depends(get_db)):
    """模板详情(编辑器回显用)"""
    return ajax_success(data=extract_service.get_template(db, template_id))


@router.put("/template/{template_id}")
def update_template(template_id: int, body: TemplateUpdate, db: Session = Depends(get_db)):
    """编辑模板(改Schema重新校验; 版本号自增)"""
    return ajax_success(msg="修改成功", data=extract_service.update_template(db, template_id, body))


@router.put("/template/{template_id}/toggle")
def toggle_template(template_id: int, db: Session = Depends(get_db)):
    """启用/停用翻转"""
    return ajax_success(msg="操作成功", data=extract_service.toggle_template(db, template_id))


@router.post("/template/{template_id}/trial")
def trial_template(template_id: int, body: TrialBody, db: Session = Depends(get_db)):
    """试跑模板(不守门, 停用也能试; 结果不落库)"""
    return ajax_success(data=extract_service.trial_template(db, template_id, body.text))


@router.post("/run")
def run_extract(body: RunBody, db: Session = Depends(get_db)):
    """正式抽取(只跑启用模板; 单条即时返回, 批量建任务是第3章)"""
    return ajax_success(data=extract_service.run_extract(db, body))


@router.post("/template/seed")
def seed_templates(db: Session = Depends(get_db)):
    """内置四场景种子导入(已存在的场景跳过, 可重复调用)"""
    return ajax_success(msg="种子导入完成", data=extract_service.seed_builtin_templates(db))
