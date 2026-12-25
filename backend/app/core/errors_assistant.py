from app.core.exceptions import AppError


class AssistantNotConfiguredError(AppError):
    status_code, code = 503, "ASSISTANT_NOT_CONFIGURED"


class AssistantUpstreamError(AppError):
    status_code, code = 502, "ASSISTANT_UPSTREAM_ERROR"


class AssistantDailyLimitError(AppError):
    status_code, code = 429, "ASSISTANT_DAILY_LIMIT"


class ConversationBusyError(AppError):
    status_code, code = 409, "CONVERSATION_BUSY"


class ActionStaleError(AppError):
    status_code, code = 409, "ACTION_STALE"


class ActionAlreadyDecidedError(AppError):
    status_code, code = 409, "ACTION_ALREADY_DECIDED"


class ActionExpiredError(AppError):
    status_code, code = 410, "ACTION_EXPIRED"


class UnsupportedFileError(AppError):
    status_code, code = 400, "UNSUPPORTED_FILE"


class FileTooLargeError(AppError):
    status_code, code = 413, "FILE_TOO_LARGE"


class AssistantQuotaExhaustedError(AppError):
    status_code, code = 429, "ASSISTANT_QUOTA_EXHAUSTED"


class TurnNotRunningError(AppError):
    status_code, code = 409, "TURN_NOT_RUNNING"


class AutopilotDisabledError(AppError):
    status_code, code = 409, "AUTOPILOT_DISABLED"
