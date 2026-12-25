"""Fill the catalog with demo data: ``python manage.py seed_demo``.

Titles and authors are real; publishers, prices, stock, years of the "editions" and ISBNs are invented
(979-9 is not assigned to any country). Covers are drawn on the fly, so no pictures are stored in git.
"""

import random
from decimal import Decimal
from io import BytesIO

from django.contrib.auth.models import Group
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from PIL import Image, ImageDraw

from accounts.models import Address, User
from catalog.fields import isbn13_check_digit
from catalog.models import Author, Book, Category, DeliveryMethod, PromoCode, Publisher

CATEGORIES = {
    "ukrainian-classics": "Українська класика",
    "world-classics": "Світова класика",
    "science-fiction": "Фантастика",
    "detective": "Детективи",
    "children": "Дитячі книги",
    "programming": "Програмування",
}

PUBLISHERS = {
    "Демо-книга": "Вигадане видавництво української та світової класики.",
    "Синя сова": "Вигадане видавництво фантастики, детективів і дитячих книг.",
    "Byte & Page": "Вигадане видавництво технічної літератури.",
}

AUTHORS = {
    "Тарас Шевченко": "Український поет і художник (1814–1861).",
    "Леся Українка": "Українська письменниця, поетка й драматургиня (1871–1913).",
    "Іван Франко": "Український письменник, поет і вчений (1856–1916).",
    "Михайло Коцюбинський": "Український письменник, майстер імпресіоністичної прози (1864–1913).",
    "Джордж Орвелл": "Англійський письменник і публіцист (1903–1950).",
    "Джейн Остін": "Англійська письменниця (1775–1817).",
    "Артур Конан Дойл": "Британський письменник, автор творів про Шерлока Холмса (1859–1930).",
    "Аґата Крісті": "Англійська письменниця, авторка детективів (1890–1976).",
    "Герберт Веллс": "Англійський письменник, один із засновників наукової фантастики (1866–1946).",
    "Террі Пратчетт": "Англійський письменник-фантаст (1948–2015).",
    "Льюїс Керрол": "Англійський письменник і математик (1832–1898).",
    "Роберт Мартін": "Американський інженер-програміст і автор книг про якість коду.",
}

# title, authors, category, publisher, language, year, pages, price, stock, has a cover, description
BOOKS = [
    ("Кобзар", ["Тарас Шевченко"], "ukrainian-classics", "Демо-книга", "uk", 2021, 720, "450.00", 12, True,
     "Збірка поетичних творів Тараса Шевченка."),
    ("Гайдамаки", ["Тарас Шевченко"], "ukrainian-classics", "Демо-книга", "uk", 2019, 192, "180.00", 4, True,
     "Історична поема про повстання 1768 року."),
    ("Лісова пісня", ["Леся Українка"], "ukrainian-classics", "Демо-книга", "uk", 2022, 160, "210.00", 9, True,
     "Драма-феєрія про кохання Мавки й Лукаша."),
    ("Кассандра", ["Леся Українка"], "ukrainian-classics", "Демо-книга", "uk", 2020, 176, "195.00", 0, False,
     "Драматична поема про троянську пророчицю, якій ніхто не вірить."),
    ("Захар Беркут", ["Іван Франко"], "ukrainian-classics", "Демо-книга", "uk", 2023, 224, "230.00", 7, True,
     "Історична повість про карпатську громаду й монгольську навалу."),
    ("Перехресні стежки", ["Іван Франко"], "ukrainian-classics", "Демо-книга", "uk", 2018, 368, "265.00", 3, True,
     "Роман про адвоката, який повертається до міста своєї юності."),
    ("Тіні забутих предків", ["Михайло Коцюбинський"], "ukrainian-classics", "Демо-книга", "uk", 2021, 144,
     "190.00", 15, True, "Повість про життя гуцулів і кохання Івана та Марічки."),
    ("Intermezzo", ["Михайло Коцюбинський"], "ukrainian-classics", "Демо-книга", "uk", 2017, 96, "120.00", 1, False,
     "Новела про втому від міста й відновлення серед природи."),
    ("1984", ["Джордж Орвелл"], "world-classics", "Демо-книга", "uk", 2022, 352, "320.00", 20, True,
     "Антиутопія про суспільство тотального стеження."),
    ("Колгосп тварин", ["Джордж Орвелл"], "world-classics", "Демо-книга", "uk", 2020, 128, "185.00", 11, True,
     "Сатирична повість про ферму, де владу взяли тварини."),
    ("Гордість і упередження", ["Джейн Остін"], "world-classics", "Демо-книга", "uk", 2021, 416, "340.00", 8, True,
     "Роман про Елізабет Беннет і містера Дарсі."),
    ("Emma", ["Джейн Остін"], "world-classics", "Демо-книга", "en", 2016, 474, "390.00", 2, True,
     "Роман англійською мовою про дівчину, яка любить влаштовувати чужі долі."),
    ("Етюд у багряних тонах", ["Артур Конан Дойл"], "detective", "Синя сова", "uk", 2019, 208, "220.00", 6, True,
     "Перша справа Шерлока Холмса й доктора Ватсона."),
    ("Собака Баскервілів", ["Артур Конан Дойл"], "detective", "Синя сова", "uk", 2020, 240, "245.00", 0, True,
     "Шерлок Холмс розслідує родинне прокляття на болотах Девону."),
    ("Вбивство у «Східному експресі»", ["Аґата Крісті"], "detective", "Синя сова", "uk", 2023, 288, "290.00", 14,
     True, "Еркюль Пуаро шукає вбивцю в поїзді, що застряг у снігу."),
    ("Смерть на Нілі", ["Аґата Крісті"], "detective", "Синя сова", "uk", 2022, 320, "295.00", 5, True,
     "Еркюль Пуаро розслідує злочин на круїзному пароплаві."),
    ("Війна світів", ["Герберт Веллс"], "science-fiction", "Синя сова", "uk", 2018, 224, "215.00", 10, True,
     "Роман про вторгнення марсіан на Землю."),
    ("The Time Machine", ["Герберт Веллс"], "science-fiction", "Синя сова", "en", 2015, 118, "175.00", 3, False,
     "Повість англійською мовою про подорож у далеке майбутнє."),
    ("Колір магії", ["Террі Пратчетт"], "science-fiction", "Синя сова", "uk", 2021, 304, "310.00", 9, True,
     "Перша книга циклу про Дискосвіт."),
    ("Добрі передвісники", ["Террі Пратчетт", "Ніл Ґейман"], "science-fiction", "Синя сова", "uk", 2023, 432,
     "380.00", 6, True, "Ангел і демон намагаються скасувати кінець світу."),
    ("Аліса в Країні Див", ["Льюїс Керрол"], "children", "Синя сова", "uk", 2022, 160, "260.00", 18, True,
     "Казка про дівчинку, яка побігла за Білим Кроликом."),
    ("Аліса в Задзеркаллі", ["Льюїс Керрол"], "children", "Синя сова", "uk", 2022, 176, "260.00", 13, True,
     "Продовження пригод Аліси у світі по той бік дзеркала."),
    ("Чистий код", ["Роберт Мартін"], "programming", "Byte & Page", "uk", 2019, 448, "620.00", 7, True,
     "Як писати код, який легко читати й змінювати."),
    ("Clean Architecture", ["Роберт Мартін"], "programming", "Byte & Page", "en", 2017, 432, "890.00", 2, True,
     "Книга англійською мовою про будову програмних систем."),
    ("Design Patterns", ["Еріх Гамма", "Річард Гелм", "Ральф Джонсон", "Джон Вліссідес"], "programming",
     "Byte & Page", "en", 2014, 395, "950.00", 0, True,
     "Класична книга англійською мовою про 23 патерни проєктування."),
]

# name, description, price, free from, needs an address
DELIVERY = [
    ("Самовивіз", "З магазину, у робочий час", "0", None, False),
    ("Поштове відділення", "2–4 дні", "80", "1000", True),
    ("Кур'єр", "Наступного дня", "150", "2000", True),
]

PROMO_CODES = [("WELCOME10", "percent", "10", "0"), ("MINUS100", "fixed", "100", "800")]

# username: group; the customer also gets an address
DEMO_USERS = {
    "demo_customer": None, "demo_editor": "Catalog editors", "demo_manager": "Order managers",
    "demo_warehouse": "Warehouse",
}

PALETTES = [
    ("#264653", "#2a9d8f", "#e9c46a", "#f4a261"),
    ("#1d3557", "#457b9d", "#a8dadc", "#e63946"),
    ("#3d405b", "#81b29a", "#f2cc8f", "#e07a5f"),
    ("#22223b", "#4a4e69", "#c9ada7", "#f2e9e4"),
    ("#582f0e", "#7f4f24", "#b6ad90", "#a4ac86"),
]


def demo_isbn(number):
    first12 = f"9799{number:08}"
    return first12 + isbn13_check_digit(first12)


def draw_cover(seed):
    """An abstract cover; the same number always gives the same picture."""
    rng = random.Random(seed)
    background, *colors = PALETTES[seed % len(PALETTES)]
    width, height = 400, 600
    image = Image.new("RGB", (width, height), background)
    draw = ImageDraw.Draw(image)
    for _index in range(7):
        x, y, size = rng.randrange(width), rng.randrange(height), rng.randrange(60, 220)
        box, color = (x - size // 2, y - size // 2, x + size // 2, y + size // 2), rng.choice(colors)
        if rng.random() < 0.6:
            draw.ellipse(box, fill=color)
        else:
            draw.polygon([(box[0], box[3]), (x, box[1]), (box[2], box[3])], fill=color)
    draw.rectangle((0, 0, 14, height), fill=colors[-1])
    draw.rectangle((30, 16, width - 17, height - 17), outline=colors[-1], width=3)
    buffer = BytesIO()
    image.save(buffer, "PNG", optimize=True)
    return ContentFile(buffer.getvalue())


class Command(BaseCommand):
    help = "Add demo categories, publishers, authors and books. Safe to repeat: existing records are not changed."

    def add_arguments(self, parser):
        parser.add_argument(
            "--users-password",
            help="Also create demo_customer, demo_editor, demo_manager and demo_warehouse with this password. "
                 "Only for test installations.",
        )

    def create_users(self, password):
        for name, group in DEMO_USERS.items():
            user, created = User.objects.get_or_create(username=name, defaults={
                "email": f"{name}@example.com", "is_staff": group is not None,
            })
            if not created:
                continue
            user.set_password(password)
            user.save()
            if group:
                user.groups.add(Group.objects.get(name=group))
            else:
                Address.objects.create(
                    user=user, recipient="Демо Покупець", phone="+380441234567", city="Київ",
                    street="вул. Хрещатик, 1", postal_code="01001",
                )

    @transaction.atomic
    def handle(self, *args, **options):
        if options["users_password"]:
            self.create_users(options["users_password"])
        categories = {
            slug: Category.objects.get_or_create(slug=slug, defaults={"name": name})[0]
            for slug, name in CATEGORIES.items()
        }
        publishers = {
            name: Publisher.objects.get_or_create(name=name, defaults={"description": description})[0]
            for name, description in PUBLISHERS.items()
        }
        created_count = 0
        for number, row in enumerate(BOOKS, start=1):
            title, authors, category, publisher, language, year, pages, price, stock, has_cover, description = row
            book, created = Book.objects.get_or_create(isbn=demo_isbn(number), defaults={
                "title": title, "category": categories[category], "publisher": publishers[publisher],
                "language": language, "year": year, "pages": pages, "price": Decimal(price), "stock": stock,
                "description": description,
            })
            if not created:
                continue
            created_count += 1
            for name in authors:
                author = Author.objects.filter(name=name).first()
                book.authors.add(author or Author.objects.create(name=name, bio=AUTHORS.get(name, "")))
            if has_cover:
                book.cover.save(f"demo-{number:02}.png", draw_cover(number))
        for position, (name, description, price, free_from, needs_address) in enumerate(DELIVERY):
            DeliveryMethod.objects.get_or_create(name=name, defaults={
                "description": description, "price": Decimal(price), "position": position,
                "free_from": free_from and Decimal(free_from), "needs_address": needs_address,
            })
        for code, kind, value, min_total in PROMO_CODES:
            PromoCode.objects.get_or_create(code=code, defaults={
                "kind": kind, "value": Decimal(value), "min_total": Decimal(min_total),
            })
        self.stdout.write(self.style.SUCCESS(f"Demo books added: {created_count} of {len(BOOKS)}."))
