"""Errors the web layer turns into a plain 503. Kept outside app/aws so importing the local application never imports AWS code."""


class StorageUnavailable(Exception):
    """AWS could not be reached or refused the request. `str()` is a message safe to show to a user; `reason` is a short code."""

    def __init__(self, message, reason="storage_unavailable", detail=""):
        super().__init__(message)
        self.reason, self.detail = reason, detail
