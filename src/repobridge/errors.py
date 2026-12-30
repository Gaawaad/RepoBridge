"""Errors whose message can be shown to the user as it is."""


class AppError(Exception):
    pass


class Cancelled(AppError):
    """The user stopped the operation."""
