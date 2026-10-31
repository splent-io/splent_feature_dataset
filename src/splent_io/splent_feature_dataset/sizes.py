"""Sizes as a person reads them, for the pages and API v1: the framework's
format_size (splent_framework.sizes), the one way every page says a size."""

from splent_framework.sizes import format_size


def human_size(size: int) -> str:
    """100 bytes, 1.5 KB, 2 MB or 1.2 GB (splent_framework.sizes)."""
    return format_size(size)
