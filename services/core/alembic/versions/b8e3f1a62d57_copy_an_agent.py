"""Let people make their own copy of an agent.

Adds where a copy came from and whether an agent may be copied. Existing agents may be copied by the people who can
use them; an owner or administrator can turn that off per agent.
"""

import sqlalchemy as sa
from alembic import op

revision = "b8e3f1a62d57"
down_revision = "a7d2c9e41f38"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("persona", sa.Column("allow_copy", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("persona", sa.Column("copied_from_id", sa.Integer(), nullable=True))
    op.add_column("persona", sa.Column("copied_from_version", sa.Integer(), nullable=True))
    op.create_foreign_key("fk_persona_copied_from", "persona", "persona", ["copied_from_id"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    op.drop_constraint("fk_persona_copied_from", "persona", type_="foreignkey")
    op.drop_column("persona", "copied_from_version")
    op.drop_column("persona", "copied_from_id")
    op.drop_column("persona", "allow_copy")
