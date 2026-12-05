"""
模型统一导出
作用: 保证定义模型时 Base 只被创建一次, 所有模型共享一个 Base
"""
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """所有模型类的基类"""
    pass


from models.user import User
from models.relation import UserRole, RoleMenu
from schemas.role import Role
from models.menu import Menu
from models.chat import ChatSession, ChatMessage
from models.extract import ExtractTemplate
from models.graph import GraphNode, GraphEdge
from models.team import TeamTask

from models.rag import KnowledgeBase, KnowledgeDoc, KnowledgeChunk
from models.agent import AgentTask
from models.harness import HarnessTask
from models.agentic_rag import AgenticRagTask
from models.search import SearchTask
from models.research import ResearchReport
from models.image import ImageAsset, ImageTask
from models.audio import AudioAsset, AudioTask
from models.cu import CuTask, CuStep

__all__ = ["Base", "User", "UserRole", "Role", "RoleMenu", "Menu", "ChatSession",
           "ChatMessage", "ExtractTemplate", "KnowledgeBase", "KnowledgeDoc", "KnowledgeChunk",
           "GraphNode", "GraphEdge", "AgentTask", "TeamTask", "HarnessTask", "AgenticRagTask",
           "SearchTask", "ResearchReport", "ImageAsset", "ImageTask", "AudioAsset", "AudioTask",
           "CuTask", "CuStep"]
