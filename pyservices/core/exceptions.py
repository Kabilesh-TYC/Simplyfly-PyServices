"""Domain exceptions (PRD database §10.14).

Messages are safe to show: they never contain secrets, tokens, bodies, bank values or personal data.
"""


class DomainError(Exception):
    code: str = "error"  # base; message safe to show


class StaleRecord(DomainError):
    code = "stale"


class WrongState(DomainError):
    code = "wrong_state"


class NotFound(DomainError):
    code = "not_found"


class PlaintextTooLong(DomainError):
    code = "too_long"  # carries the byte limit, never the value (B23)


class InvalidBankValue(DomainError):
    code = "invalid_bank_value"


class DecryptionFailed(DomainError):
    code = "decryption_failed"


class FileTooLarge(DomainError):
    code = "file_too_large"


class FileContentDeleted(DomainError):
    code = "content_deleted"


class BlobMissing(DomainError):
    code = "blob_missing"


class SettingInvalid(DomainError):
    code = "invalid_setting"  # key + message

    def __init__(self, key: str, message: str) -> None:
        super().__init__(f"{key}: {message}")
        self.key = key
        self.message = message


class SettingsInvalid(DomainError):
    code = "invalid_settings"  # list of SettingInvalid

    def __init__(self, errors: list[SettingInvalid]) -> None:
        super().__init__("; ".join(str(error) for error in errors))
        self.errors = errors


class UnknownPermission(DomainError):
    code = "unknown_permission"


class PermissionInvalid(DomainError):
    code = "permission_invalid"


class ConfigMissing(DomainError):
    code = "config_missing"  # carries the .env key name only (§3, B16)
