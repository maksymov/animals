from alembic import op
import sqlalchemy as sa

revision = "0001_profiles"
down_revision = None
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("player_profiles",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("animal", sa.String(32), nullable=False, server_default="fox"),
        sa.Column("score", sa.Integer(), nullable=False, server_default="0"),
        sa.CheckConstraint("score >= 0", name="ck_player_score_nonnegative"))

def downgrade():
    op.drop_table("player_profiles")
