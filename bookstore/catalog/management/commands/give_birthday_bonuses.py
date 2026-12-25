"""Give birthday bonuses and e-mail their owners: ``python manage.py give_birthday_bonuses``."""

from django.core.management.base import BaseCommand

from accounts.models import User
from catalog.bonuses import give_birthday_bonus


class Command(BaseCommand):
    help = "Give birthday bonuses. Safe to repeat: a customer gets one a year."

    def handle(self, *args, **options):
        users = User.objects.filter(is_active=True, birth_date__isnull=False)
        self.stdout.write(f"Birthday bonuses given: {sum(give_birthday_bonus(user) for user in users.iterator())}.")
