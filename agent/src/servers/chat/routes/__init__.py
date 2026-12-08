"""FastAPI routers for the chat server API."""

from .admin import router as admin_router
from .attachments import router as attachments_router
from .audit import router as audit_router
from .audit import team_audit_router
from .auth import router as auth_router
from .brain import router as brain_router
from .chats import router as chats_router
from .documents import router as documents_router
from .health import router as health_router
from .models import router as models_router
from .oauth_apps import router as oauth_apps_router
from .prompts import router as prompts_router
from .roles import router as roles_router
from .team_knowledge import team_knowledge_router
from .team_sharing import team_sharing_router
from .teams import admin_teams_router, invites_router, teams_router
from .resources import router as resources_router
from .scheduled_tasks import router as scheduled_tasks_router
from .self_model import router as self_model_router
from .skills import router as skills_router
from .user import router as user_router
from .user_management import router as user_management_router

__all__ = [
    "health_router",
    "resources_router",
    "prompts_router",
    "user_router",
    "chats_router",
    "admin_router",
    "audit_router",
    "team_audit_router",
    "auth_router",
    "user_management_router",
    "roles_router",
    "teams_router",
    "team_sharing_router",
    "team_knowledge_router",
    "admin_teams_router",
    "invites_router",
    "models_router",
    "oauth_apps_router",
    "scheduled_tasks_router",
    "self_model_router",
    "brain_router",
    "documents_router",
    "attachments_router",
    "skills_router",
]

