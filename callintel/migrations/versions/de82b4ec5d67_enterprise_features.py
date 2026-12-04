"""enterprise features: QA disputes and acknowledgements, moments, coaching sessions, cases

Revision ID: de82b4ec5d67
Revises: a1b2c3d4e5f7
Create Date: 2026-12-04 08:46:02.806261
"""
from alembic import op
import sqlalchemy as sa


revision = 'de82b4ec5d67'
down_revision = 'a1b2c3d4e5f7'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('cases',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('customer_ref', sa.String(length=200), nullable=True),
    sa.Column('title', sa.String(length=300), nullable=True),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('last_call_at', sa.DateTime(), nullable=True),
    sa.Column('closed_at', sa.DateTime(), nullable=True),
    sa.Column('closed_by', sa.String(length=80), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('cases', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_cases_customer_ref'), ['customer_ref'], unique=False)
        batch_op.create_index(batch_op.f('ix_cases_status'), ['status'], unique=False)

    op.create_table('coaching_sessions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('agent_ref', sa.String(length=200), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('scheduled_for', sa.DateTime(), nullable=True),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('agent_ack_at', sa.DateTime(), nullable=True),
    sa.Column('agent_comment', sa.Text(), nullable=True),
    sa.Column('created_by', sa.String(length=80), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('completed_at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('coaching_sessions', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_coaching_sessions_agent_ref'), ['agent_ref'], unique=False)
        batch_op.create_index(batch_op.f('ix_coaching_sessions_status'), ['status'], unique=False)

    op.create_table('moments',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('phrases', sa.JSON(), nullable=False),
    sa.Column('speaker', sa.String(length=12), nullable=False),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('created_by', sa.String(length=80), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('call_moments',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('moment_id', sa.Integer(), nullable=False),
    sa.Column('call_id', sa.Integer(), nullable=False),
    sa.Column('evidence', sa.JSON(), nullable=False),
    sa.Column('hits', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['call_id'], ['calls.id'], name='fk_cm_call', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['moment_id'], ['moments.id'], name='fk_cm_moment', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('moment_id', 'call_id', name='uq_call_moment')
    )
    with op.batch_alter_table('call_moments', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_call_moments_call_id'), ['call_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_call_moments_moment_id'), ['moment_id'], unique=False)

    op.create_table('coaching_session_calls',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('session_id', sa.Integer(), nullable=False),
    sa.Column('call_id', sa.Integer(), nullable=False),
    sa.Column('start', sa.Float(), nullable=True),
    sa.Column('note', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['call_id'], ['calls.id'], name='fk_sc_call', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['session_id'], ['coaching_sessions.id'], name='fk_sc_session', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('session_id', 'call_id', name='uq_session_call')
    )
    with op.batch_alter_table('coaching_session_calls', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_coaching_session_calls_call_id'), ['call_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_coaching_session_calls_session_id'), ['session_id'], unique=False)

    op.create_table('evaluation_acks',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('evaluation_id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=True),
    sa.Column('username', sa.String(length=80), nullable=True),
    sa.Column('comment', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['evaluation_id'], ['call_evaluations.id'], name='fk_acks_eval', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name='fk_acks_user', ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('evaluation_id', 'user_id', name='uq_ack_eval_user')
    )
    with op.batch_alter_table('evaluation_acks', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_evaluation_acks_evaluation_id'), ['evaluation_id'], unique=False)

    op.create_table('qa_disputes',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('call_id', sa.Integer(), nullable=False),
    sa.Column('criterion_evaluation_id', sa.Integer(), nullable=False),
    sa.Column('agent_ref', sa.String(length=200), nullable=True),
    sa.Column('raised_by_id', sa.Integer(), nullable=True),
    sa.Column('raised_by', sa.String(length=80), nullable=True),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('resolution_note', sa.Text(), nullable=True),
    sa.Column('resolved_by', sa.String(length=80), nullable=True),
    sa.Column('resolved_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['call_id'], ['calls.id'], name='fk_disputes_call', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['criterion_evaluation_id'], ['criterion_evaluations.id'], name='fk_disputes_item', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['raised_by_id'], ['users.id'], name='fk_disputes_user', ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('qa_disputes', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_qa_disputes_agent_ref'), ['agent_ref'], unique=False)
        batch_op.create_index(batch_op.f('ix_qa_disputes_call_id'), ['call_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_qa_disputes_criterion_evaluation_id'), ['criterion_evaluation_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_qa_disputes_status'), ['status'], unique=False)

    with op.batch_alter_table('calls', schema=None) as batch_op:
        batch_op.add_column(sa.Column('customer_ref', sa.String(length=200), nullable=True))
        batch_op.add_column(sa.Column('case_id', sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f('ix_calls_case_id'), ['case_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_calls_customer_ref'), ['customer_ref'], unique=False)
        batch_op.create_foreign_key('fk_calls_case', 'cases', ['case_id'], ['id'], ondelete='SET NULL')

    with op.batch_alter_table('coaching_tasks', schema=None) as batch_op:
        batch_op.add_column(sa.Column('session_id', sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f('ix_coaching_tasks_session_id'), ['session_id'], unique=False)
        batch_op.create_foreign_key('fk_coaching_session', 'coaching_sessions', ['session_id'], ['id'], ondelete='SET NULL')



def downgrade() -> None:
    with op.batch_alter_table('coaching_tasks', schema=None) as batch_op:
        batch_op.drop_constraint('fk_coaching_session', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_coaching_tasks_session_id'))
        batch_op.drop_column('session_id')

    with op.batch_alter_table('calls', schema=None) as batch_op:
        batch_op.drop_constraint('fk_calls_case', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_calls_customer_ref'))
        batch_op.drop_index(batch_op.f('ix_calls_case_id'))
        batch_op.drop_column('case_id')
        batch_op.drop_column('customer_ref')

    with op.batch_alter_table('qa_disputes', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_qa_disputes_status'))
        batch_op.drop_index(batch_op.f('ix_qa_disputes_criterion_evaluation_id'))
        batch_op.drop_index(batch_op.f('ix_qa_disputes_call_id'))
        batch_op.drop_index(batch_op.f('ix_qa_disputes_agent_ref'))

    op.drop_table('qa_disputes')
    with op.batch_alter_table('evaluation_acks', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_evaluation_acks_evaluation_id'))

    op.drop_table('evaluation_acks')
    with op.batch_alter_table('coaching_session_calls', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_coaching_session_calls_session_id'))
        batch_op.drop_index(batch_op.f('ix_coaching_session_calls_call_id'))

    op.drop_table('coaching_session_calls')
    with op.batch_alter_table('call_moments', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_call_moments_moment_id'))
        batch_op.drop_index(batch_op.f('ix_call_moments_call_id'))

    op.drop_table('call_moments')
    op.drop_table('moments')
    with op.batch_alter_table('coaching_sessions', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_coaching_sessions_status'))
        batch_op.drop_index(batch_op.f('ix_coaching_sessions_agent_ref'))

    op.drop_table('coaching_sessions')
    with op.batch_alter_table('cases', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_cases_status'))
        batch_op.drop_index(batch_op.f('ix_cases_customer_ref'))

    op.drop_table('cases')
