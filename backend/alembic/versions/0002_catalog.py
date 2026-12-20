"""catalog: accounts, products, menus, menu items, delivery locations, service exceptions

Revision ID: 0002_catalog
Revises: 0001_foundation
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_catalog"
down_revision: str | None = "0001_foundation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('accounts',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('code', sa.String(length=32), nullable=False),
    sa.Column('name', sa.String(length=128), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default='true', nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_accounts')),
    sa.UniqueConstraint('code', name=op.f('uq_accounts_code'))
    )
    op.create_table('menus',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('code', sa.String(length=32), nullable=False),
    sa.Column('name', sa.String(length=128), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default='true', nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_menus')),
    sa.UniqueConstraint('code', name=op.f('uq_menus_code'))
    )
    op.create_table('products',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('sku', sa.String(length=32), nullable=False),
    sa.Column('name', sa.String(length=128), nullable=False),
    sa.Column('description', sa.Text(), server_default='', nullable=False),
    sa.Column('category', sa.String(length=64), nullable=False),
    sa.Column('unit', sa.String(length=32), server_default='each', nullable=False),
    sa.Column('allergens', sa.ARRAY(sa.String(length=32)), server_default='{}', nullable=False),
    sa.Column('shelf_life_days', sa.Integer(), server_default='1', nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default='true', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_products')),
    sa.UniqueConstraint('sku', name=op.f('uq_products_sku'))
    )
    op.create_index(op.f('ix_products_category'), 'products', ['category'], unique=False)
    op.create_index('ix_products_name_trgm', 'products', ['name'], unique=False, postgresql_using='gin', postgresql_ops={'name': 'gin_trgm_ops'})
    op.create_table('delivery_locations',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('code', sa.String(length=32), nullable=False),
    sa.Column('name', sa.String(length=128), nullable=False),
    sa.Column('account_id', sa.Integer(), nullable=False),
    sa.Column('route_id', sa.Integer(), nullable=False),
    sa.Column('menu_id', sa.Integer(), nullable=False),
    sa.Column('address', sa.String(length=255), server_default='', nullable=False),
    sa.Column('delivery_notes', sa.Text(), server_default='', nullable=False),
    sa.Column('delivery_weekdays', sa.ARRAY(sa.SmallInteger()), nullable=False),
    sa.Column('cutoff_days_before', sa.SmallInteger(), server_default='1', nullable=False),
    sa.Column('cutoff_time', sa.Time(), server_default=sa.text("'14:00'"), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default='true', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['account_id'], ['accounts.id'], name=op.f('fk_delivery_locations_account_id_accounts')),
    sa.ForeignKeyConstraint(['menu_id'], ['menus.id'], name=op.f('fk_delivery_locations_menu_id_menus')),
    sa.ForeignKeyConstraint(['route_id'], ['routes.id'], name=op.f('fk_delivery_locations_route_id_routes')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_delivery_locations')),
    sa.UniqueConstraint('code', name=op.f('uq_delivery_locations_code'))
    )
    op.create_index(op.f('ix_delivery_locations_account_id'), 'delivery_locations', ['account_id'], unique=False)
    op.create_index(op.f('ix_delivery_locations_menu_id'), 'delivery_locations', ['menu_id'], unique=False)
    op.create_index(op.f('ix_delivery_locations_route_id'), 'delivery_locations', ['route_id'], unique=False)
    op.create_table('menu_items',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('menu_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('unit_price', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('min_qty', sa.Integer(), nullable=True),
    sa.Column('max_qty', sa.Integer(), nullable=True),
    sa.Column('par_qty', sa.Integer(), nullable=True),
    sa.Column('is_available', sa.Boolean(), server_default='true', nullable=False),
    sa.CheckConstraint('max_qty IS NULL OR max_qty > 0', name=op.f('ck_menu_items_max_qty_positive')),
    sa.CheckConstraint('min_qty IS NULL OR max_qty IS NULL OR min_qty <= max_qty', name=op.f('ck_menu_items_min_le_max')),
    sa.CheckConstraint('min_qty IS NULL OR min_qty >= 0', name=op.f('ck_menu_items_min_qty_non_negative')),
    sa.CheckConstraint('par_qty IS NULL OR par_qty >= 0', name=op.f('ck_menu_items_par_qty_non_negative')),
    sa.CheckConstraint('unit_price >= 0', name=op.f('ck_menu_items_unit_price_non_negative')),
    sa.ForeignKeyConstraint(['menu_id'], ['menus.id'], name=op.f('fk_menu_items_menu_id_menus'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['product_id'], ['products.id'], name=op.f('fk_menu_items_product_id_products')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_menu_items')),
    sa.UniqueConstraint('menu_id', 'product_id', name=op.f('uq_menu_items_menu_id'))
    )
    op.create_index(op.f('ix_menu_items_product_id'), 'menu_items', ['product_id'], unique=False)
    op.create_table('service_exceptions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('delivery_location_id', sa.Integer(), nullable=True),
    sa.Column('date', sa.Date(), nullable=False),
    sa.Column('reason', sa.String(length=128), nullable=False),
    sa.ForeignKeyConstraint(['delivery_location_id'], ['delivery_locations.id'], name=op.f('fk_service_exceptions_delivery_location_id_delivery_locations'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_service_exceptions')),
    sa.UniqueConstraint('delivery_location_id', 'date', name=op.f('uq_service_exceptions_delivery_location_id'), postgresql_nulls_not_distinct=True)
    )


def downgrade() -> None:
    op.drop_table('service_exceptions')
    op.drop_index(op.f('ix_menu_items_product_id'), table_name='menu_items')
    op.drop_table('menu_items')
    op.drop_index(op.f('ix_delivery_locations_route_id'), table_name='delivery_locations')
    op.drop_index(op.f('ix_delivery_locations_menu_id'), table_name='delivery_locations')
    op.drop_index(op.f('ix_delivery_locations_account_id'), table_name='delivery_locations')
    op.drop_table('delivery_locations')
    op.drop_index('ix_products_name_trgm', table_name='products', postgresql_using='gin', postgresql_ops={'name': 'gin_trgm_ops'})
    op.drop_index(op.f('ix_products_category'), table_name='products')
    op.drop_table('products')
    op.drop_table('menus')
    op.drop_table('accounts')
