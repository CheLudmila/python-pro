from rest_framework.permissions import (
    SAFE_METHODS, BasePermission, DjangoModelPermissions, DjangoModelPermissionsOrAnonReadOnly,
)

# Everyone may read; writing needs the same Django permissions as on the website and in the admin.
PublicReadModelWrite = DjangoModelPermissionsOrAnonReadOnly


class ModelPermissions(DjangoModelPermissions):
    """Reading needs the ``view`` permission too."""

    perms_map = {
        **DjangoModelPermissions.perms_map,
        "GET": ["%(app_label)s.view_%(model_name)s"],
        "HEAD": ["%(app_label)s.view_%(model_name)s"],
    }


def needs(permission):
    """Build a class that requires one named permission, e.g. ``needs("catalog.ship_order")``."""

    class HasPermission(BasePermission):
        def has_permission(self, request, view):
            return request.user.has_perm(permission)

    return HasPermission


class IsOwnerOrReadOnly(BasePermission):
    """Only the owner (``obj.user``) may change an object; others who can see it may only read it."""

    def has_object_permission(self, request, view, obj):
        return request.method in SAFE_METHODS or obj.user == request.user
