"""Remember the added track per play, track details and rejected matches

Revision ID: a3c1f7d20b54
Revises: 0f6362a6de6c
Create Date: 2026-12-22 15:40:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a3c1f7d20b54'
down_revision: Union[str, None] = '0f6362a6de6c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # The new tables can already exist, since importing Database calls create_all
    inspector = sa.inspect(op.get_bind())
    tables = inspector.get_table_names()

    if 'spotify_id' not in [col['name'] for col in inspector.get_columns('radio_song')]:
        op.add_column('radio_song', sa.Column('spotify_id', sa.String(), nullable=True))

    if 'ix_radio_song_song_id' not in [index['name'] for index in inspector.get_indexes('radio_song')]:
        op.create_index('ix_radio_song_song_id', 'radio_song', ['song_id'])

    if 'spotify_track' not in tables:
        op.create_table(
            'spotify_track',
            sa.Column('id', sa.String(), primary_key=True),
            sa.Column('name', sa.String(), nullable=False),
            sa.Column('artist', sa.String(), nullable=False),
            sa.Column('image_url', sa.String(), nullable=True),
        )

    if 'rejected_match' not in tables:
        op.create_table(
            'rejected_match',
            sa.Column('song_id', sa.Integer(), sa.ForeignKey('song.id'), primary_key=True),
            sa.Column('spotify_id', sa.String(), primary_key=True),
        )


def downgrade() -> None:
    op.drop_table('rejected_match')
    op.drop_table('spotify_track')
    op.drop_index('ix_radio_song_song_id', 'radio_song')
    op.drop_column('radio_song', 'spotify_id')
