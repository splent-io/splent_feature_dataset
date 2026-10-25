"""Sizes as a person reads them, for the pages and API v1."""


def human_size(size: int) -> str:
    """100 bytes, 1.5 KB, 2.25 MB or 1.0 GB, rounded to two decimals."""
    if size < 1024:
        return f"{size} bytes"
    if size < 1024**2:
        return f"{round(size / 1024, 2)} KB"
    if size < 1024**3:
        return f"{round(size / (1024**2), 2)} MB"
    return f"{round(size / (1024**3), 2)} GB"
