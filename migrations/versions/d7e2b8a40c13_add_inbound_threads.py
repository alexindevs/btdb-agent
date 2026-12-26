"""add inbound threads

Revision ID: d7e2b8a40c13
Revises: c4a1d9e07b52
Create Date: 2026-12-21 23:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd7e2b8a40c13'
down_revision: Union[str, Sequence[str], None] = 'c4a1d9e07b52'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('threads', schema=None) as batch_op:
        batch_op.add_column(sa.Column('kind', sa.String(), server_default='checkin', nullable=False))
        batch_op.add_column(sa.Column('sender', sa.String(), nullable=True))
        batch_op.alter_column('member_id', existing_type=sa.Integer(), nullable=True)


def downgrade() -> None:
    with op.batch_alter_table('threads', schema=None) as batch_op:
        batch_op.alter_column('member_id', existing_type=sa.Integer(), nullable=False)
        batch_op.drop_column('sender')
        batch_op.drop_column('kind')
