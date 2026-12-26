"""Fill the catalog with demo data: ``python manage.py seed_demo``.

Titles and authors are real; publishers, prices, stock, years of the "editions" and ISBNs are invented
(979-9 is not assigned to any country). Every second book is also sold as an e-book: a file with a few words
instead of the text. Covers are drawn on the fly, so no pictures are stored in git.
"""

import random
from datetime import timedelta
from decimal import Decimal
from io import BytesIO

from django.contrib.auth.models import Group
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from PIL import Image, ImageDraw

from accounts.models import Address, User
from auctions.models import Lot
from auctions.rules import publish
from catalog import demo_english as english
from catalog.fields import isbn13_check_digit
from catalog.models import (
    Author, Book, Category, DeliveryMethod, LoyaltyTier, News, Offer, PromoCode, Promotion, Publisher, reduced,
)

CATEGORIES = {
    "ukrainian-classics": "Українська класика",
    "world-classics": "Світова класика",
    "science-fiction": "Фантастика",
    "detective": "Детективи",
    "children": "Дитячі книги",
    "programming": "Програмування",
    "self-development": "Саморозвиток",
}

PUBLISHERS = {
    "Демо-книга": "Вигадане видавництво української та світової класики.",
    "Синя сова": "Вигадане видавництво фантастики, детективів і дитячих книг.",
    "Byte & Page": "Вигадане видавництво технічної літератури.",
    "Крок уперед": "Вигадане видавництво книг про саморозвиток.",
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
    ("Атомні звички", ["Джеймс Клір"], "self-development", "Крок уперед", "uk", 2018, 323,
     "390.00", 14, True, "Як маленькі щоденні зміни поступово дають великий результат."),
    ("Тіло веде лік", ["Бессел ван дер Колк"], "self-development", "Крок уперед", "uk", 2014, 520,
     "520.00", 8, True, "Як травма впливає на мозок і тіло та які способи допомагають відновитися."),
    ("Кайдзен", ["Сара Гарві"], "self-development", "Крок уперед", "uk", 2019, 272,
     "340.00", 9, True, "Японський підхід до змін: крок за кроком, без різких ривків."),
    ("7 звичок надзвичайно ефективних людей", ["Стівен Кові"], "self-development", "Крок уперед", "uk", 1989, 374,
     "450.00", 11, True, "Принципи особистої та професійної ефективності."),
    ("Мислення швидке й повільне", ["Деніел Канеман"], "self-development", "Крок уперед", "uk", 2011, 528,
     "480.00", 7, True, "Дві системи мислення та помилки, яких ми не помічаємо."),
    ("Сила звички", ["Чарлз Дахіґґ"], "self-development", "Крок уперед", "uk", 2012, 408,
     "360.00", 10, True, "Як формуються звички та як їх змінити."),
    ("Як здобувати друзів і впливати на людей", ["Дейл Карнегі"], "self-development", "Крок уперед", "uk", 1936, 283,
     "290.00", 15, True, "Класична книга про спілкування та повагу до співрозмовника."),
    ("Людина в пошуках справжнього сенсу", ["Віктор Франкл"], "self-development", "Крок уперед", "uk", 1946, 192,
     "280.00", 12, True, "Психіатр, який пережив концтабори, розповідає про пошук сенсу життя."),
    ("Витончене мистецтво забивати на все", ["Марк Менсон"], "self-development", "Крок уперед", "uk", 2016, 224,
     "320.00", 13, True, "Про те, як обирати, що справді варте уваги."),
    ("Ікіґай", ["Ектор Ґарсія", "Франсеск Міральєс"], "self-development", "Крок уперед", "uk", 2016, 208,
     "310.00", 6, True, "Японська ідея життя, наповненого змістом."),
    ("Сила моменту тепер", ["Екгарт Толле"], "self-development", "Крок уперед", "uk", 1997, 224,
     "330.00", 5, True, "Про вміння жити в теперішньому."),
    ("Налаштуйся на зміни", ["Керол Двек"], "self-development", "Крок уперед", "uk", 2006, 288,
     "350.00", 9, True, "Чим настанова на розвиток відрізняється від настанови на сталість."),
    ("Твердість характеру", ["Анджела Дакворт"], "self-development", "Крок уперед", "uk", 2016, 353,
     "370.00", 4, True, "Чому наполегливість часто важливіша за талант."),
    ("Потік", ["Мігай Чиксентмігаї"], "self-development", "Крок уперед", "uk", 1990, 317,
     "360.00", 7, True, "Психологія стану, коли справа захоплює повністю."),
    ("Емоційний інтелект", ["Деніел Ґоулман"], "self-development", "Крок уперед", "uk", 1995, 376,
     "420.00", 10, True, "Чому вміння розуміти емоції важить не менше за IQ."),
    ("Чотири угоди", ["Дон Міґель Руїс"], "self-development", "Крок уперед", "uk", 1997, 144,
     "240.00", 16, True, "Чотири прості правила особистої свободи."),
    ("Есенціалізм", ["Ґреґ Маккеон"], "self-development", "Крок уперед", "uk", 2014, 266,
     "340.00", 3, True, "Менше, але краще: як зосередитися на головному."),
    ("Глибока робота", ["Кел Ньюпорт"], "self-development", "Крок уперед", "uk", 2016, 295,
     "350.00", 8, True, "Як працювати зосереджено, коли все відволікає."),
    ("Магічне прибирання", ["Марі Кондо"], "self-development", "Крок уперед", "uk", 2014, 192,
     "300.00", 0, True, "Японський метод наведення ладу вдома."),
    ("Багатий тато, бідний тато", ["Роберт Кійосакі"], "self-development", "Крок уперед", "uk", 1997, 243,
     "330.00", 12, True, "Два погляди на гроші та фінансову освіту."),
    ("Сила інтровертів", ["Сьюзен Кейн"], "self-development", "Крок уперед", "uk", 2012, 368,
     "380.00", 6, True, "Про сильні сторони тихих людей у гучному світі."),
    ("Психологія грошей", ["Морґан Гаузел"], "self-development", "Крок уперед", "uk", 2020, 272,
     "360.00", 11, True, "Короткі історії про те, як ми насправді ставимося до грошей."),
    ("Магія ранку", ["Гел Елрод"], "self-development", "Крок уперед", "uk", 2012, 176,
     "270.00", 9, True, "Ранкові ритуали для продуктивного дня."),
    ("Як перестати хвилюватися й почати жити", ["Дейл Карнегі"], "self-development", "Крок уперед", "uk", 1948, 348,
     "290.00", 2, True, "Практичні поради, як упоратися з тривогою."),
    ("Чому ми спимо", ["Метью Вокер"], "self-development", "Крок уперед", "uk", 2017, 368,
     "400.00", 7, True, "Наукова розповідь про сон і його вплив на здоров'я."),
    ("Цифровий мінімалізм", ["Кел Ньюпорт"], "self-development", "Крок уперед", "uk", 2019, 295,
     "340.00", 0, True, "Як повернути собі увагу та час у світі екранів."),
    ("Думай і багатій", ["Наполеон Гілл"], "self-development", "Крок уперед", "uk", 1937, 256,
     "310.00", 10, True, "Класична книга про цілі, наполегливість і успіх."),
]

# name, description, price, free from, needs an address
DELIVERY = [
    ("Самовивіз", "З магазину, у робочий час", "0", None, False),
    ("Поштове відділення", "2–4 дні", "80", "1000", True),
    ("Кур'єр", "Наступного дня", "150", "2000", True),
]

PROMO_CODES = [("WELCOME10", "percent", "10", "0"), ("MINUS100", "fixed", "100", "800")]

# Bought in total, UAH: percent
LOYALTY_TIERS = {1000: 1, 2000: 2, 5000: 5, 10000: 10}
# name, English name, percent, days, category, ISBN number of a book
PROMOTIONS = [
    ("Зимовий розпродаж", "Winter sale", 20, 30, "self-development", None),
    ("Книга тижня", "Book of the week", 30, 7, None, 1),
]

NEWS = {
    "title": "У магазині з'явилися електронні книги",
    "title_en": "The shop now has e-books",
    "text": "Файл можна завантажити одразу після оплати. Шукайте їх за фільтром «Є електронна версія».",
    "text_en": "You can download the file right after the payment. Use the filter “Available as an e-book”.",
}

OFFER_PROMOTION = ("П'ять книг місяця", "Five books of the month", 25, 30, [2, 5, 7, 9, 11])
OFFER = {
    "title": "П'ять книг місяця зі знижкою",
    "title_en": "Five books of the month on sale",
    "text": "Щомісяця ми вибираємо п'ять книг, які варто прочитати.\nЗнижка вже врахована в ціні.",
    "text_en": "Every month we choose five books worth reading.\nThe discount is already included in the price.",
}

# number of the book, time for entries, time for the bidding, terms
LOTS = [
    (1, timedelta(minutes=10), timedelta(minutes=10), {
        "min_bid": Decimal("1000"), "step_kind": Lot.StepKind.PERCENT, "step_value": Decimal("5"),
        "text": "Вигаданий рідкісний примірник із підписом автора. Торги почнуться за 10 хвилин після створення даних.",
        "text_en": "An invented rare copy signed by the author. The bidding starts in 10 minutes after the setup.",
    }),
    (3, timedelta(days=7), timedelta(days=1), {
        "min_bid": Decimal("2500"), "step_kind": Lot.StepKind.FIXED, "step_value": Decimal("200"),
        "text": "Вигадане перше видання в оригінальній оправі. Стан добрий, є сліди часу на обкладинці.",
        "text_en": "An invented first edition in its original binding. Good condition, the cover shows its age.",
    }),
]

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


def draw_cover(seed, width=400, height=600):
    """An abstract cover; the same number always gives the same picture."""
    rng = random.Random(seed)
    background, *colors = PALETTES[seed % len(PALETTES)]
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


def ebook_text(number, book):
    return ContentFile("\n".join([
        f"Книга {number}", "", book.title, book.author_names, "",
        "Це навчальний магазин, тому замість тексту книги тут лише цей файл.", "",
    ]).encode())


class Command(BaseCommand):
    help = (
        "Add demo categories, publishers, authors and books. Safe to repeat: existing records are not changed, "
        "only their empty English texts are filled in and missing e-books are added."
    )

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

    def add_birthday(self):
        """The demo customer has a birthday on the day of the first run, so there is a bonus to try."""
        User.objects.filter(username="demo_customer", birth_date=None).update(
            birth_date=timezone.localdate().replace(year=1996),
        )

    def fill_english(self):
        """Give the demo records their English texts; a text entered by the staff is kept."""
        tables = [
            (Category, "name", ["name_en"], {name: [text] for name, text in english.CATEGORIES.items()}),
            (Author, "name", ["name_en", "bio_en"], english.AUTHORS),
            (Publisher, "name", ["name_en", "description_en"], english.PUBLISHERS),
            (DeliveryMethod, "name", ["name_en", "description_en"], english.DELIVERY),
            (Book, "title", ["title_en", "description_en"], english.BOOKS),
        ]
        for model, key, fields, rows in tables:
            for value, texts in rows.items():
                for field, text in zip(fields, texts, strict=True):
                    if text:
                        model.objects.filter(**{key: value, field: ""}).update(**{field: text})

    def add_ebooks(self):
        """Every second demo book gets an electronic edition for 60% of its price."""
        for number in range(1, len(BOOKS) + 1, 2):
            book = Book.objects.filter(isbn=demo_isbn(number), ebook_price=None, ebook_file="").first()
            if book:
                book.ebook_price = reduced(book.price, 40).quantize(Decimal("1"))
                book.ebook_file.save(f"book-{number:02}.txt", ebook_text(number, book), save=False)
                book.save(update_fields=["ebook_price", "ebook_file"])

    def add_offer(self):
        """One marketing page with a promotion of its own."""
        if Offer.objects.exists():
            return
        name, name_en, percent, days, numbers = OFFER_PROMOTION
        promotion, created = Promotion.objects.get_or_create(name=name, defaults={
            "name_en": name_en, "percent": percent, "ends_at": timezone.now() + timedelta(days=days),
        })
        if created:
            promotion.books.set(Book.objects.filter(isbn__in=[demo_isbn(number) for number in numbers]))
        offer = Offer(slug="books-of-the-month", promotion=promotion, **OFFER)
        offer.image.save("demo-offer.png", draw_cover(3, 1600, 700))

    def add_lots(self):
        """Two auctions: one takes entries for ten minutes, the other for a week."""
        if Lot.objects.exists():
            return
        now = timezone.now()
        for number, entries, bidding, terms in LOTS:
            book = Book.objects.filter(isbn=demo_isbn(number), stock__gt=0).first()
            if book:
                publish(Lot.objects.create(
                    book=book, entries_from=now, entries_until=now + entries, starts_at=now + entries,
                    ends_at=now + entries + bidding, **terms,
                ))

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
        if not LoyaltyTier.objects.exists():
            LoyaltyTier.objects.bulk_create(
                LoyaltyTier(min_total=total, percent=percent) for total, percent in LOYALTY_TIERS.items()
            )
        for name, name_en, percent, days, category, number in PROMOTIONS:
            promotion, created = Promotion.objects.get_or_create(name=name, defaults={
                "name_en": name_en, "percent": percent, "ends_at": timezone.now() + timedelta(days=days),
            })
            if created and category:
                promotion.categories.add(categories[category])
            if created and number:
                promotion.books.add(Book.objects.get(isbn=demo_isbn(number)))
        if not News.objects.exists():
            News.objects.create(**NEWS)
        self.fill_english()
        self.add_ebooks()
        self.add_offer()
        self.add_lots()
        self.add_birthday()
        self.stdout.write(self.style.SUCCESS(f"Demo books added: {created_count} of {len(BOOKS)}."))
