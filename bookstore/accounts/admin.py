from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import AdminUserCreationForm

from .models import Address, User


class UserAddForm(AdminUserCreationForm):
    class Meta(AdminUserCreationForm.Meta):
        model = User


class AddressInline(admin.StackedInline):
    model = Address
    extra = 0
    readonly_fields = ("is_default",)


@admin.register(User)
class AccountAdmin(UserAdmin):
    add_form = UserAddForm
    inlines = (AddressInline,)
    fieldsets = (*UserAdmin.fieldsets, (None, {"fields": ("birth_date",)}))

    def get_inlines(self, request, obj):
        return self.inlines if obj else ()
