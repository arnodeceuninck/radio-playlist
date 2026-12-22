"""Keep the radios in the database, and when each playlist was updated

Revision ID: b7e2d95c4a16
Revises: a3c1f7d20b54
Create Date: 2026-12-22 16:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b7e2d95c4a16'
down_revision: Union[str, None] = 'a3c1f7d20b54'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # The new table can already exist, since importing Database calls create_all
    inspector = sa.inspect(op.get_bind())

    if 'updated_at' not in [col['name'] for col in inspector.get_columns('playlist')]:
        op.add_column('playlist', sa.Column('updated_at', sa.DateTime(), nullable=True))
        op.add_column('playlist', sa.Column('last_song_id', sa.Integer(), sa.ForeignKey('song.id'), nullable=True))

    if 'station' not in inspector.get_table_names():
        op.create_table(
            'station',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('name', sa.String(), nullable=False, unique=True),
            sa.Column('enabled', sa.Boolean(), nullable=False),
        )


def downgrade() -> None:
    op.drop_table('station')
    op.drop_column('playlist', 'last_song_id')
    op.drop_column('playlist', 'updated_at')
