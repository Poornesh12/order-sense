from sqlalchemy import Select, false
from sqlalchemy.orm import InstrumentedAttribute

from app.core.dependencies import CurrentUser


def scope_to_routes(stmt: Select, actor: CurrentUser, route_column: InstrumentedAttribute) -> Select:
    """Restrict a query to the actor's routes. Admins (route_ids=None) see everything."""
    if actor.route_ids is None:
        return stmt
    if not actor.route_ids:
        return stmt.where(false())
    return stmt.where(route_column.in_(sorted(actor.route_ids)))
