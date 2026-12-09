"""Roles table: named bundles of permissions

Revision ID: 028
Revises: 027
Create Date: 2026-12-23 00:00:00.000000

``roles`` holds site and team roles (``scope``). Built-ins are seeded: site ``admin`` (every
site permission) and ``user`` (none); team ``owner``, ``admin`` and ``member``.
``user_roles.role`` stays the role *name* (site scope); every distinct name already in use
that is not admin/user becomes a custom site role with no permissions. The permission
catalog itself lives in code (``services/permissions.py``). Not part of ``kg_nodes``.
"""

import json
import logging
import uuid

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

logger = logging.getLogger(__name__)

revision = "028"
down_revision = "027"
branch_labels = None
depends_on = None

_SITE = [
    "users.view", "users.manage", "roles.manage", "teams.manage", "invites.manage",
    "mcp.manage", "skills.manage", "settings.manage", "system.view", "audit.view",
]
_TEAM = [
    "team.members.manage", "team.invites.manage", "team.documents.write",
    "team.skills.manage", "team.mcp.manage", "team.knowledge.write",
    "team.settings.manage", "team.delete",
]
_BUILTINS = [
    ("site", "admin", "Full access to everything on the server", _SITE),
    ("site", "user", "A regular user with no administrative access", []),
    ("team", "owner", "Full control of the team", _TEAM),
    ("team", "admin", "Manages the team, except deleting it", [p for p in _TEAM if p != "team.delete"]),
    ("team", "member", "Can add documents to the team", ["team.documents.write"]),
]

_INSERT = text(
    "INSERT INTO roles (id, name, description, scope, builtin, permissions) "
    "VALUES (:id, :name, :description, :scope, :builtin, CAST(:permissions AS JSON))"
)


def upgrade() -> None:
    op.create_table(
        "roles",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=False, server_default=""),
        sa.Column("scope", sa.String(), nullable=False),
        sa.Column("builtin", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("permissions", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("scope IN ('site', 'team')", name="ck_roles_scope"),
    )
    op.execute(text("CREATE UNIQUE INDEX uq_roles_scope_lower_name ON roles (scope, lower(name))"))

    bind = op.get_bind()
    for scope, name, description, permissions in _BUILTINS:
        bind.execute(
            _INSERT,
            {
                "id": str(uuid.uuid4()), "name": name, "description": description,
                "scope": scope, "builtin": True, "permissions": json.dumps(permissions),
            },
        )
    # Free-text roles already assigned to users become custom site roles (no permissions).
    names = bind.execute(
        text("SELECT DISTINCT role FROM user_roles WHERE role IS NOT NULL")
    ).scalars().all()
    seen = {"admin", "user"}
    for name in names:
        key = (name or "").strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        bind.execute(
            _INSERT,
            {
                "id": str(uuid.uuid4()), "name": name,
                "description": "Imported from an existing role assignment",
                "scope": "site", "builtin": False, "permissions": "[]",
            },
        )


def downgrade() -> None:
    op.execute(text("DROP INDEX IF EXISTS uq_roles_scope_lower_name"))
    op.drop_table("roles")
