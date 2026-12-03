"""add user_consents table

Revision ID: c8d1e2f3a4b5
Revises: fad2ae4a369a
Create Date: 2026-12-03 17:15:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c8d1e2f3a4b5'
down_revision: Union[str, None] = 'fad2ae4a369a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """약관·개인정보 및 만 14세 미만 법정대리인 동의 이력 테이블을 생성합니다."""
    op.create_table(
        'user_consents',
        sa.Column('consent_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('terms_agreed', sa.Boolean(), nullable=False),
        sa.Column('privacy_agreed', sa.Boolean(), nullable=False),
        sa.Column('policy_version', sa.String(length=50), nullable=False),
        sa.Column('agreed_at', sa.DateTime(), nullable=False),
        sa.Column('is_under_14', sa.Boolean(), nullable=False),
        sa.Column('guardian_consent', sa.Boolean(), nullable=True),
        sa.Column('guardian_name', sa.String(length=100), nullable=True),
        sa.Column('guardian_contact', sa.String(length=100), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.user_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('consent_id'),
    )
    op.create_index(op.f('ix_user_consents_consent_id'), 'user_consents', ['consent_id'], unique=False)
    op.create_index(op.f('ix_user_consents_user_id'), 'user_consents', ['user_id'], unique=False)


def downgrade() -> None:
    """약관·개인정보 및 법정대리인 동의 이력 테이블을 제거합니다."""
    op.drop_index(op.f('ix_user_consents_user_id'), table_name='user_consents')
    op.drop_index(op.f('ix_user_consents_consent_id'), table_name='user_consents')
    op.drop_table('user_consents')
