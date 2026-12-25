"""Domain errors for catalog and ordering (spec 02)."""

from app.core.exceptions import AppError


class InvalidDeliveryDateError(AppError):
    status_code, code = 400, "INVALID_DELIVERY_DATE"


class ProductNotOnMenuError(AppError):
    status_code, code = 400, "PRODUCT_NOT_ON_MENU"


class InvalidQuantityError(AppError):
    status_code, code = 400, "INVALID_QUANTITY"


class OrderExistsError(AppError):
    status_code, code = 409, "ORDER_EXISTS"


class VersionConflictError(AppError):
    status_code, code = 409, "VERSION_CONFLICT"


class CutoffPassedError(AppError):
    status_code, code = 409, "ORDER_CUTOFF_PASSED"


class OrderNotDraftError(AppError):
    status_code, code = 409, "ORDER_NOT_DRAFT"


class OrderNotPlacedError(AppError):
    status_code, code = 409, "ORDER_NOT_PLACED"


class OrderEmptyError(AppError):
    status_code, code = 400, "ORDER_EMPTY"


class EventTooLargeError(AppError):
    status_code, code = 422, "EVENT_TOO_LARGE"


class ProductUnavailableOnDateError(AppError):
    status_code, code = 422, "PRODUCT_UNAVAILABLE_ON_DATE"
