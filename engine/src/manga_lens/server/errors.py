"""Errors raised while serving a request; the handler turns them into JSON responses."""
from __future__ import annotations


class HttpError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class ImageDecodeError(Exception):
    pass
