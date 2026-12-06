"""
抽取模板服务
作用: 模板的入库与CRUD; compile_schema动态编译(JSON Schema文本 -> Pydantic类)
"""
import json
from typing import Any, Literal

from langchain_core.output_parsers import PydanticOutputParser
from pydantic import create_model, Field, BaseModel
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from core.exception_handler import ServiceError
from models import ExtractTemplate
from schemas.extract import RunBody, TemplateUpdate, TemplateCreate, TemplateOut
from services import extract_templates, extract_engine
from utils.page import start_page, get_data_table

# JSON Schema类型名 -> Python类型(动态编译支持的基础类型清单)
_JSON_TYPES = {"string": str, "integer": int, "number": float, "boolean": bool}


def compile_schema(schema_json: str) -> type[BaseModel]:
    """
    JSON Schema文本 -> Pydantic类(动态编译)
    保存时用它校验Schema合法性(编译通过=合法), 运行时用它实例化抽取结果
    """
    try:
        spec = json.loads(schema_json)
    except json.JSONDecodeError:
        raise ServiceError("Schema不是合法的JSON文本")

    if not isinstance(spec, dict) or not spec.get("properties"):
        raise ServiceError("Schema必须是一个含properties字段的对象")

    fields = {}
    required = spec.get("required") or []
    for name, prop in spec["properties"].items():
        desc = prop.get("description", "")

        if prop.get("type") == "array":
            # 列表字段: 元素类型来自items声明(缺省按字符串列表), 空列表就是缺失形态
            item_type: Any = _JSON_TYPES.get(prop.get("items", {}).get("type"), str)
            fields[name] = (list[item_type], Field(default_factory=list, description=desc))  # type: ignore
            continue

        if "enum" in prop:
            # 枚举字段: Literal限定取值(堵住模型自创, 与内置Schema同款思路)
            ftype = Literal[tuple(prop["enum"])]
        else:
            ftype = _JSON_TYPES.get(prop.get("type"))
            if ftype is None:
                raise ServiceError(
                    f"字段{name}的类型不支持: {prop.get('type')}(可用: string/integer/number/boolean/enum)")

        if name in required:
            fields[name] = (ftype, Field(description=prop.get("description", "")))
        else:
            # 非必填: 可空+默认None(缺失策略与内置Schema一致, 缺失交给钩子点名)
            fields[name] = (ftype | None, Field(default=None, description=prop.get("description", "")))

    return create_model("CompiledSchema", **fields)


def _to_out(t: ExtractTemplate) -> dict:
    """ORM对象 -> 驼峰dict"""
    return TemplateOut.model_validate(t).model_dump(by_alias=True)


def _get_template(db: Session, template_id: int) -> ExtractTemplate:
    """按ID取模板, 不存在直接报业务异常"""
    t = db.get(ExtractTemplate, template_id)
    if t is None:
        raise ServiceError("模板不存在")

    return t


def _check_scene_free(db: Session, scene: str, exclude_id: int | None = None):
    """场景查重: 一个场景只允许一个模板(exclude_id用于编辑时排除自己)"""
    stmt = select(ExtractTemplate).where(ExtractTemplate.scene == scene)

    if exclude_id is not None:
        stmt = stmt.where(ExtractTemplate.id != exclude_id)

    if db.execute(stmt).scalar_one_or_none() is not None:
        raise ServiceError(f"场景{scene}已有模板, 一个场景只允许一个模板")


def create_template(db: Session, body: TemplateCreate) -> dict:
    """新建模板: 场景查重 -> Schema校验(编译一遍, 编译通过=合法) -> 入库"""
    _check_scene_free(db, body.scene)
    compile_schema(body.schema_text)
    t = ExtractTemplate(
        name=body.name, scene=body.scene, system_prompt=body.system_prompt,
        schema_text=body.schema_text, example=body.example,
    )

    db.add(t)
    db.commit()
    db.refresh(t)

    return _to_out(t)


def update_template(db: Session, template_id: int, body: TemplateUpdate) -> dict:
    """编辑模板: 改场景要查重, 改Schema要重新校验, 版本号自增(审计链)"""
    t = _get_template(db, template_id)

    if body.scene and body.scene != t.scene:
        _check_scene_free(db, body.scene, exclude_id=t.id)

    if body.schema_text and body.schema_text != t.schema_text:
        compile_schema(body.schema_text)

    # 传了才改, 没传保持原值
    if body.name:
        t.name = body.name

    if body.scene:
        t.scene = body.scene

    if body.system_prompt:
        t.system_prompt = body.system_prompt

    if body.schema_text:
        t.schema_text = body.schema_text

    if body.example is not None:
        t.example = body.example

    t.version += 1  # 版本自增: 每次编辑都留痕, 抽取结果可追溯到当时的版本
    db.commit()
    db.refresh(t)

    return _to_out(t)


def toggle_template(db: Session, template_id: int) -> dict:
    """启用/停用翻转(停用的模板不能正式跑, 试跑不受限)"""
    t = _get_template(db, template_id)
    t.is_enabled = 0 if t.is_enabled == 1 else 1
    db.commit()
    db.refresh(t)

    return _to_out(t)


def list_templates(db: Session, page_num: int | None, page_size: int | None, scene: str | None) -> dict:
    """模板分页列表(可按场景过滤)"""
    page_num, page_size = start_page(page_num, page_size)
    stmt = select(ExtractTemplate)
    if scene:
        stmt = stmt.where(ExtractTemplate.scene == scene)

    # 数据总数(子查询计数, 与阶段00分页惯例一致)
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar() or 0
    stmt = stmt.order_by(ExtractTemplate.id.desc()).offset((page_num - 1) * page_size).limit(page_size)
    rows = list(db.execute(stmt).scalars().all())

    return get_data_table([_to_out(t) for t in rows], total)


def get_template(db: Session, template_id: int) -> dict:
    """模板详情(编辑器回显用)"""
    return _to_out(_get_template(db, template_id))


def _do_extract(template: ExtractTemplate, text: str) -> dict:
    """公共抽取主体: 编译Schema -> 组装引擎模板 -> 引擎五段管线 -> 驼峰返回"""
    schema_cls = compile_schema(template.schema_text)
    # 格式说明由编译出的类现场翻译(与第04课build_template同构: 示例拼进system)
    parser = PydanticOutputParser(pydantic_object=schema_cls)
    system = f"{template.system_prompt}\n示例: {template.example}" if template.example else template.system_prompt
    r = extract_engine.extract(text, {
        "system": system,
        "schema": schema_cls,
        "format_instructions": parser.get_format_instructions(),
    })

    return {
        "templateId": template.id,  # 模板定位
        "templateName": template.name,
        "scene": template.scene,
        "templateVersion": template.version,  # 审计位: 本次结果出自模板第几版(第3章结果表随行落库)
        "status": r["status"],  # 三档: valid / repaired / failed
        "data": r["data"],  # 抽取结果
        "missing": r["missing"],  # 缺失字段清单(降级依据)
        "rawContent": r["raw_content"],  # 模型原始输出(证据)
        "usage": r["usage"],  # 全程账单
        "elapsedMs": r["elapsed_ms"],
        "trace": r["trace"],  # 证据链(failed原因看尾条)
    }


def trial_template(db: Session, template_id: int, text: str) -> dict:
    """试跑: 不守门(停用模板也能试), 给管理员调模板用; 结果不落库"""
    return _do_extract(_get_template(db, template_id), text)


def run_extract(db: Session, body: RunBody) -> dict:
    """正式抽取: 只跑启用模板(守门); 单条即时返回, 批量建任务是第3章的事"""
    t = _get_template(db, body.template_id)
    if t.is_enabled != 1:
        raise ServiceError(f"模板{t.name}已停用, 不能正式抽取(可先试跑验证)")

    return _do_extract(t, body.text)


def seed_builtin_templates(db: Session) -> dict:
    """种子导入: 内置四场景一键入库; 已存在的场景跳过(不覆盖运营的修改), 天然幂等"""
    imported, skipped = 0, []
    for scene, cfg in extract_templates._SCENE_CONFIGS.items():
        exists = db.execute(
            select(ExtractTemplate).where(ExtractTemplate.scene == scene)
        ).scalar_one_or_none()
        if exists is not None:
            skipped.append(scene)
            continue

        db.add(ExtractTemplate(
            name=extract_templates.SEED_NAMES[scene],
            scene=scene,
            system_prompt=cfg["system"],
            schema_text=extract_templates.SEED_SCHEMAS[scene],
            example=cfg["example"],
        ))
        imported += 1
    db.commit()

    return {"imported": imported, "skipped": skipped}
