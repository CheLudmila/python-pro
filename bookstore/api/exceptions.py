from rest_framework import status
from rest_framework.exceptions import APIException


class Conflict(APIException):
    """409: the request is valid, but the current state of the object does not allow it."""

    status_code = status.HTTP_409_CONFLICT
    default_code = "conflict"
