"""What the current request says, for the services, which do not read it."""

from typing import NamedTuple

from flask import has_request_context, request
from flask_login import current_user


class Visitor(NamedTuple):
    """Who opens or downloads a dataset: their account, None without one, and
    the cookie that tells them apart, None on their first visit."""

    user_id: int | None
    cookie: str | None


def current_visitor(cookie_name: str) -> Visitor:
    return Visitor(
        user_id=current_user.id if current_user.is_authenticated else None,
        cookie=request.cookies.get(cookie_name),
    )


def uploaded_files():
    """The files the current request carries, or None out of one (a test, a
    command)."""
    return request.files if has_request_context() else None
