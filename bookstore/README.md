# Книжковий інтернет-магазин

[![Перевірки](https://github.com/CheLudmila/python-pro/actions/workflows/bookstore.yml/badge.svg)](https://github.com/CheLudmila/python-pro/actions/workflows/bookstore.yml)

Навчальний магазин на Django: від каталогу й кошика до оплати, доставки та звіту про продажі.
Усе, що можна зробити на сайті, доступне й через REST API за тими самими правилами.

![Каталог книг](docs/screenshots/catalog.jpg)

**Покупець:** пошук і фільтри, кошик гостя, який переходить у кошик користувача після входу, доставка,
промокоди, акції, накопичувальна знижка, оплата через Stripe, історія замовлень, адреси, відновлення пароля, обране, відгуки.

**Персонал:** каталог, статуси замовлень, номери відправлень, облік залишку, промокоди, акції, модерація відгуків,
звіт про продажі з CSV. Права поділено між групами.

**Технології:** Python 3.13, Django 6, Django REST Framework, PostgreSQL 17, Redis, Stripe, Docker Compose,
pytest, GitHub Actions. Інтерфейс — українською та англійською.

| Оформлення замовлення | Звіт про продажі |
|---|---|
| ![Кошик](docs/screenshots/checkout.jpg) | ![Звіт](docs/screenshots/sales_report.jpg) |

## Як влаштовано

```mermaid
erDiagram
    User ||--o{ Address : "має"
    User ||--o| Cart : "має"
    User ||--o{ Order : "оформлює"
    User ||--o{ Review : "пише"
    User ||--o{ WishlistItem : "зберігає"
    Cart ||--o{ CartItem : "містить"
    Category ||--o{ Book : "містить"
    Publisher |o--o{ Book : "видає"
    Author }o--o{ Book : "написав"
    Book ||--o{ Review : "отримує"
    Book ||--o{ WishlistItem : "у списках"
    User ||--o{ StockAlert : "чекає"
    Book ||--o{ StockAlert : "очікують"
    Book ||--o{ CartItem : "у кошиках"
    Book ||--o{ StockMovement : "рух залишку"
    Order ||--|{ OrderItem : "містить"
    Order ||--o{ OrderStatusHistory : "історія"
    Order |o--o{ StockMovement : "спричиняє"
    Order ||--o{ ReturnRequest : "повертають"
    ReturnRequest ||--|{ ReturnItem : "містить"
    OrderItem ||--o{ ReturnItem : "повернуто"
    DeliveryMethod |o--o{ Order : "доставляє"
    PromoCode |o--o{ Order : "знижує ціну"
    Promotion }o--o{ Book : "акційна ціна"
    Promotion }o--o{ Category : "акційна ціна"
```

Кілька рішень, на які варто звернути увагу:

- **Останній примірник не продається двічі.** Залишок списується під блокуванням рядків; це перевіряє тест,
  у якому шестеро покупців одночасно оформлюють замовлення на PostgreSQL.
- **Повторний клік не створює друге замовлення,** а кошик, змінений в іншій вкладці, не оформлюється наосліп.
- **Скасоване замовлення не можна оплатити:** спершу закривається сесія Stripe, потім повертається залишок.
- **Замовлення зберігає копії** цін, назв, адреси та знижки.
- **Правила — в одному місці:** `catalog/orders.py` (статуси), `catalog/pricing.py` (вартість),
  `catalog/checkout.py` (оформлення). Сайт, адмінка й API викликають той самий код.

## Запуск у Docker Compose

Запускайте команди з теки `bookstore`. Для нової інсталяції скопіюйте
`.env.example` у `.env` і задайте власні `POSTGRES_PASSWORD` та
`DJANGO_SECRET_KEY`.

```powershell
docker compose up --build --wait
```

Каталог доступний за адресою http://127.0.0.1:8000/. Під час запуску
`web` застосовує міграції Django та збирає статику. PostgreSQL зберігає
дані у томі `postgres_data`, а Django зберігає зібрану статику у
`static_data`. Redis використовується як кеш Django.

### Одноразове перенесення з SQLite

Спершу оновіть схему самого SQLite-файлу (`manage.py migrate` без `POSTGRES_HOST`), бо імпорт
читає його поточними моделями. Файли обкладинок з теки `media/` імпорт не переносить.

Виконайте імпорт у нову базу PostgreSQL до початку роботи з каталогом.
Джерело `bookstore.sqlite3` монтується в режимі читання. Перед імпортом
зупиніть процеси, які записують у цей SQLite-файл.

```powershell
$sqlite = (Resolve-Path ./bookstore.sqlite3).Path
docker compose build web
docker compose run --rm -e SQLITE_IMPORT_PATH=/legacy/bookstore.sqlite3 --volume "${sqlite}:/legacy/bookstore.sqlite3:ro" web sh /app/import-sqlite.sh
docker compose up --wait
```

Імпорт переносить каталог, облікові записи, групи, дозволи та службові
дані застосунку. Django створює історію міграцій у PostgreSQL під час
застосування схеми.

## Локальний запуск із SQLite у PowerShell

Потрібен Python 3.12 або новіший. Перейдіть у теку `bookstore` та виконайте:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py createsuperuser
.\.venv\Scripts\python.exe manage.py runserver
```

Відкрийте http://127.0.0.1:8000/ для перегляду каталогу. Увійдіть через
http://127.0.0.1:8000/admin/ з обліковими даними, які задали через
`createsuperuser`. Створіть категорію в адмінці, потім поверніться
до каталогу й натисніть «Додати книгу».

### PostgreSQL у Docker, сайт без Docker

Зручно для розробки: зміни в коді видно одразу, а базу можна відкрити в DBeaver. Потрібен файл `.env`.

```powershell
docker compose up -d db
docker compose exec db createdb -U bookstore bookstore_dev
```

Створіть поруч файл `.env.local` (він не потрапляє в Git; без нього сайт працює із SQLite):

```
POSTGRES_HOST=127.0.0.1
POSTGRES_PORT=5433
POSTGRES_DB=bookstore_dev
POSTGRES_USER=bookstore
POSTGRES_PASSWORD=той самий, що в .env
```

Далі `manage.py migrate` і `manage.py runserver`, як зазвичай. Порт 5433 змінює `POSTGRES_PUBLIC_PORT` у `.env`.
Для DBeaver: PostgreSQL, хост `127.0.0.1`, порт, база й користувач — ті самі.

## Демонстраційні дані

```powershell
.\.venv\Scripts\python.exe manage.py seed_demo
```

У Docker: `docker compose exec web python manage.py seed_demo`. Команда додає 52 книги українською й англійською, авторів,
видавництва, категорії й намальовані обкладинки. Повторний запуск не змінює наявні записи,
лише заповнює їхні порожні англійські тексти.
Назви та автори справжні; видавництва, ціни, залишки, роки видань та ISBN вигадані.
Команда також додає способи доставки та промокоди `WELCOME10` і `MINUS100`, дві акції та рівні накопичувальної знижки.

Для ручних перевірок і автотестів інтерфейсу можна створити ще й користувачів `demo_customer` (з адресою),
`demo_editor`, `demo_manager` і `demo_warehouse`. Пароль задаєте ви; не робіть цього на публічному сервері.

```powershell
.\.venv\Scripts\python.exe manage.py seed_demo --users-password "ваш-пароль"
```

## Публічний сервер

Задайте `DJANGO_DEBUG=0`, власний `DJANGO_SECRET_KEY` (без нього застосунок не запуститься),
`DJANGO_ALLOWED_HOSTS` і параметри SMTP. За HTTPS-проксі, який сам встановлює `X-Forwarded-Proto`, додайте
`DJANGO_HTTPS=1` і `DJANGO_CSRF_TRUSTED_ORIGINS=https://ваш-домен`: увімкнуться перехід на HTTPS, захищені
cookie та HSTS (`DJANGO_HSTS_SECONDS`, спершу 1 година).

## Облікові записи та права

- `/accounts/register/` створює обліковий запис без прав редагування.
- `/accounts/login/` виконує вхід за іменем користувача й паролем.
- Кнопка «Вийти» надсилає POST на `/accounts/logout/`.
- `/accounts/password-reset/` надсилає лист із посиланням для нового пароля.

У кабінеті (кнопка з іменем користувача) є «Мої замовлення» з фільтром за статусом, профіль, адреси
та зміна пароля. Щоб змінити email, треба ввести поточний пароль. У користувача з адресами завжди є
рівно одна основна адреса.

Email унікальний без урахування регістру; кілька облікових записів без email дозволені. Якщо в базі вже
є однакові адреси, міграція `accounts.0003` зупиниться й назве ці облікові записи: змініть їхні email
у попередній версії та повторіть `migrate`.

### Групи персоналу

| Група | Що може |
|---|---|
| `Catalog editors` | книги, автори, видавництва, категорії; приховати відгук |
| `Order managers` | усі замовлення, відправлення, скасування (також оплачених), доставка, промокоди, акції, пропозиції, новини, рівні знижки, відгуки, звіт, рішення щодо повернень |
| `Warehouse` | перегляд замовлень, номер відправлення, статуси «Відправлено» й «Доставлено», приймання повернень, рух залишків |

Групи створюють міграції. Сайт, адмінка й API перевіряють **ті самі дозволи Django**: немає дії, дозволеної
лише в одному з них. Щоб працівник міг увійти в `/admin/`, увімкніть йому ще й «Статус персоналу».
Сама ця позначка прав в API не дає. Призначає групи суперкористувач в адмінці.

Модель `accounts.User` успадковує `AbstractUser`. Команда `migrate`
створює базу `bookstore.sqlite3` під час локального запуску без
`POSTGRES_HOST`. Файл `db.sqlite3`, якщо він є, належить до попередньої
схеми з моделлю `auth.User`.

## Налагодження та журнал запитів

Django Debug Toolbar доступний на локальних HTML-сторінках в режимі DEBUG
з адрес `127.0.0.1` та `::1`. Щоб вимкнути панель для локального запуску,
встановіть `$env:DJANGO_DEBUG_TOOLBAR = '0'` перед запуском сервера.
`DJANGO_DEBUG=0` і `manage.py test` також вимикають панель.

Middleware пише в консоль HTTP-метод, ім’я маршруту, статус і тривалість
запиту в мілісекундах через логер `bookstore.requests`. Для запитів,
маршрут яких не визначився, використовується `<unresolved>`.

## Сторінки каталогу

| Адреса | CBV | Ім’я маршруту |
| --- | --- | --- |
| `/` | ListView | `catalog:book_list` |
| `/books/<pk>/` | DetailView | `catalog:book_detail` |
| `/books/add/` | CreateView | `catalog:book_create` |
| `/books/<pk>/edit/` | UpdateView | `catalog:book_update` |
| `/books/<pk>/delete/` | DeleteView | `catalog:book_delete` |
| `/authors/`, `/authors/<pk>/` | ListView | `catalog:author_list`, `catalog:author_detail` |
| `/publishers/`, `/publishers/<pk>/` | ListView | `catalog:publisher_list`, `catalog:publisher_detail` |

Пошук за назвою або автором, категорію, автора, видавництво, мову, межі ціни
й наявність можна поєднувати; список сортується за назвою, ціною, роком або новизною.
У списку відображаються 12 книг на сторінку; посилання пагінації
зберігають параметри фільтра. Змінювати каталог можуть користувачі
з відповідними правами Django. Видалення потребує підтвердження через POST.

Спільний шаблон із навігацією — `catalog/templates/catalog/base.html`.
Bootstrap CSS завантажується з CDN, а власний CSS —
`catalog/static/catalog/store.css` — підключено через тег `static`.

Тексти інтерфейсу перекладено у словнику `scripts/build_locale.py`. Назви й описи з бази мають окремі англійські
поля (`title_en`, `name_en`, `description_en`, `bio_en`), їх заповнюють в адмінці; порожнє поле замінює український
текст. API завжди повертає обидва варіанти.

Кошик і «Обране» працюють без перезавантаження сторінки: `catalog/static/catalog/store.js` надсилає форми
з атрибутом `data-live` у фоні й бере з відповіді сервера лише області `data-live-region`. Без JavaScript
ті самі форми працюють як звичайні. Так само оновлюються фільтри каталогу: вибране видно мітками над книгами,
а адреса сторінки змінюється, тож відфільтрований каталог можна зберегти чи надіслати.

Локальний запуск без Docker за замовчуванням використовує SQLite,
`DEBUG=True` і локальний ключ Django.

## Моделі

- `Category`: `name`, унікальний `slug` для URL.
- `Author`: `name`, `bio`.
- `Publisher`: унікальна `name`, `description`, `website`.
- `Book`: `title`, `authors`, `publisher`, `isbn`, `year`, `language`, `pages`, `cover`, `price`,
  `description`, `stock`, `category`, `ebook_price`, `ebook_file`.

Книга може мати кількох авторів (`ManyToManyField`) і одне видавництво. Видавництво з книгами
видалити не можна (`PROTECT`); автора з книгами не дають видалити API та адмінка.
ISBN можна вводити з дефісами або у форматі ISBN-10: у базі він зберігається як 13 цифр.
Обкладинка — зображення до 2 МБ у теці `media/covers/`; без неї сайт показує назву на тлі.

Міграції `0005`–`0007` переносять авторів зі старого текстового поля: одне значення стає
одним автором, бо «Прізвище, Ім'я» не відрізнити від двох імен. Книги з кількома
авторами після перенесення розділіть в адмінці.

Кожна книга належить одній категорії через `ForeignKey`. Зворотний зв'язок:
`category.books.all()`. Категорію з книгами видалити не можна (`PROTECT`).
Ціна зберігається як `DecimalField` з двома знаками після коми.
Нульові ціна та залишок дозволені, від'ємні значення заборонені валідацією
моделі та обмеженнями бази. Звичайний `save()` не викликає `full_clean()`;
для перевірки даних у власних скриптах викликайте його явно.

## Адмінка

- У категорії можна додавати й редагувати книги через `TabularInline`.
- Для категорій доступні пошук за назвою і slug, автоматичне заповнення slug
  та кількість книг, обчислена через `annotate`.
- Для книг доступні пошук за назвою, автором і описом, фільтри за категорією,
  автором та залишком, зміна ціни й залишку прямо у списку.
- Категорію книги можна обрати через автодоповнення.

## Django ORM

Запустіть shell:

```powershell
.\.venv\Scripts\python.exe manage.py shell
```

Створіть приклад даних (один раз):

```python
from decimal import Decimal
from catalog.models import Author, Book, Category

category = Category.objects.create(name="Програмування", slug="programming")
book = Book.objects.create(
    title="Вивчаємо Python",
    price=Decimal("450.00"),
    description="Навчальна книга",
    stock=10,
    category=category,
)
book.authors.add(Author.objects.create(name="Автор прикладу"))
```

`filter` — книги в наявності до 500 грн:

```python
books = Book.objects.filter(stock__gt=0, price__lte=Decimal("500.00"))
list(books)
```

`Q` — назва містить Python АБО автор містить «Автор», і книга є в наявності:

```python
from django.db.models import Q

books = Book.objects.filter(
    Q(title__icontains="Python") | Q(authors__name__icontains="Автор"),
    stock__gt=0,
).distinct()
list(books)
```

`annotate` — кількість книг і середня ціна для кожної категорії:

```python
from django.db.models import Avg, Count

stats = Category.objects.annotate(
    book_count=Count("books"),
    average_price=Avg("books__price"),
)
list(stats.values("name", "book_count", "average_price"))
```

Готові функції в `catalog/queries.py` повертають QuerySet для подальшого використання:

```python
from catalog.queries import available_books, search_books, category_statistics

list(available_books(max_price=Decimal("500.00")))
list(search_books("Python"))
list(category_statistics().values(
    "name", "book_count", "available_count", "average_price", "total_stock",
))
```

`available_count` — кількість найменувань у наявності, `total_stock` — сума
примірників. Порожня категорія має нульові лічильники та `average_price=None`.
Вбудований у SQLite `LIKE` не враховує регістр лише для латиниці, тому `catalog/apps.py`
замінює його: пошук «кобзар» знаходить «Кобзар».

## Міграції та перевірки

Початкова міграція вже збережена в `catalog/migrations/0001_initial.py`.
Після майбутніх змін моделей:

```powershell
.\.venv\Scripts\python.exe manage.py makemigrations
.\.venv\Scripts\python.exe manage.py migrate
```

Перевірка проєкту, узгодженості міграцій та всі тести:

```powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m pytest
```

Тести використовують окрему тимчасову базу й перевіряють ORM, обмеження
даних, пошук та фільтри адмінки й відображення інлайнів.

## Кошик, замовлення й оплата

Встановіть оновлені залежності та застосуйте міграції. Для Docker ці кроки
виконує `docker compose up --build` під час збірки й запуску.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py migrate
```

### Тестова оплата без Stripe

Локально (`DJANGO_DEBUG=1`) замовлення можна «оплатити» без ключів Stripe: натисніть «Оплатити тестовою карткою».
У Docker увімкніть її змінною `DJANGO_DEMO_PAYMENT=1` у `.env`. Якщо задано ключі Stripe, тестова оплата
вимикається сама. Не вмикайте її у справжньому магазині: вона не бере грошей.

| Картка | Результат |
|---|---|
| `4242 4242 4242 4242` | оплата проходить |
| `4000 0000 0000 0002` | банк відхиляє картку |
| `4000 0000 0000 9995` | недостатньо коштів |

Підійде будь-яка майбутня дата й будь-які 3 цифри CVC; інші картки не приймаються, дані картки не зберігаються.
В API те саме робить `POST /api/v1/orders/{id}/demo-payment/`: `402` — картку відхилено, `409` — замовлення
вже не можна оплатити.

### Оплата через Stripe

Для оплати через Stripe задайте `STRIPE_SECRET_KEY` із тестового середовища Stripe
і `STRIPE_WEBHOOK_SECRET` для webhook. Docker читає ці змінні з `.env`.
Для локального запуску через `manage.py` задайте їх у середовищі процесу.
Щоб отримувати тестові події локально, запустіть Stripe CLI
`stripe listen --events checkout.session.completed,checkout.session.async_payment_succeeded,checkout.session.expired --forward-to localhost:8000/stripe/webhook/`
і використайте виданий CLI секрет webhook. Перезапустіть Django після зміни змінних.

Відкрийте книгу в каталозі, додайте її до кошика, увійдіть, створіть
замовлення та натисніть «Оплатити через Stripe». Оплата виконується в гривнях.
Статус «Оплачено» з'являється після перевірки підписаної події Stripe.

### Статуси замовлення і склад

| Статус | Наступні статуси | Хто змінює |
|---|---|---|
| Очікує оплати (`new`) | `paid`, `cancelled` | Stripe або тестова оплата; покупець або персонал скасовує |
| Оплачено (`paid`) | `shipped`, `cancelled` | персонал |
| Відправлено (`shipped`) | `delivered` | персонал |
| Доставлено (`delivered`), скасовано (`cancelled`) | — | — |

Книги списуються із залишку під час створення замовлення й повертаються після скасування.
Кожна зміна потрапляє в «Рух залишків» і в історію статусів. Правила переходів — у `catalog/orders.py`;
змінюйте статус лише через нього. Персонал змінює статуси діями у списку замовлень в адмінці або через API.
Гроші за скасоване оплачене замовлення персонал повертає у Stripe вручну.

Неоплачене замовлення тримає книги `ORDER_RESERVATION_HOURS` годин (за замовчуванням 24). Потім його скасовує
`python manage.py cancel_expired_orders`: у Docker Compose її кожні 10 хвилин запускає сервіс `scheduler`,
без Docker додайте її до планувальника. Подія Stripe `checkout.session.expired` скасовує замовлення одразу.

Ручні зміни залишку теж записуються в «Рух залишків». Якщо редактор не змінював залишок, збереження книги
його не чіпає, навіть коли книгу тим часом купили.

### Повернення

Книги належної якості не повертаються й не обмінюються. Покупець може повернути пошкоджену книгу, книгу з
друкарським браком або не ту, яку замовляв. Заявку він подає зі сторінки доставленого замовлення: вибирає
книги, кількість і причину. Електронні книги не повертаються.

```mermaid
stateDiagram-v2
    [*] --> requested: покупець
    requested --> approved: менеджер
    requested --> rejected: менеджер, з поясненням
    requested --> cancelled: покупець
    approved --> received: склад
```

- Строк — `RETURN_DAYS` днів після доставки (за замовчуванням 14, останній день включно).
- Можна повернути частину книг. Одночасно на розгляді — одна заявка на замовлення; ті самі примірники
  вдруге не повернути. Відхилена або скасована заявка їх звільняє.
- Для відмови потрібне пояснення менеджера. Причини «Книга мені не підходить» та «Інша причина» лишилися
  тільки в старих заявках.
- Сума — вартість книг з урахуванням знижки замовлення; доставка не повертається. Сума всіх часткових
  повернень дорівнює сплаченому за книги до копійки.
- Коли склад отримує книги, вони повертаються в залишок («Рух залишків», причина «Повернення»).
  Пошкоджені книги в продаж не потрапляють.
- Самі гроші персонал повертає у Stripe вручну; сайт показує суму.

Персонал працює із заявками на `/returns/` або через API; в адмінці їх можна лише переглядати.
Усі правила — у `catalog/returns.py`.

### Звіт про продажі

`/reports/sales/` і `GET /api/v1/reports/sales/` (дозвіл `view_sales_report`): замовлення, виторг, знижки,
доставка, середній чек, продажі за днями й 10 найпопулярніших книг за період; на сайті є вивантаження в CSV.
Враховуються оплачені замовлення за датою оплати, крім скасованих. Повернення коштів показано окремо,
за датою отримання книг, разом із виторгом без повернень.

### Відгуки та обране

Відгук (оцінка 1–5 і текст) залишає покупець, замовлення якого з цією книгою має статус «Доставлено»;
один відгук на книгу. Персонал може приховати відгук: тоді він не впливає на оцінку, а бачать його лише
автор і персонал. За оцінкою можна сортувати каталог. Обране доступне в кабінеті та через API.

### Доставка і промокоди

Способи доставки й промокоди створює персонал в адмінці або через API; `seed_demo` додає приклади
(`WELCOME10`, `MINUS100`). Якщо активних способів доставки немає, замовлення оформлюється без вибору.

Вартість рахує `catalog/pricing.py`: книги − знижка + доставка. Доставка безкоштовна, якщо вартість книг
**після знижки** досягла порога «Безкоштовно від». Знижка не перевищує вартості книг. Замовлення на 0 грн
одразу стає оплаченим. Скасоване замовлення не рахується як використання промокоду.

Ціни, адреса й телефон копіюються в замовлення, тож подальші зміни в магазині чи кабінеті його не змінюють.

### Акції та накопичувальна знижка

- **Акція** знижує ціну вибраних книг і цілих категорій на 1–90 %, за бажанням у заданий період. Якщо на книгу
  діє кілька акцій, береться найбільша. Фільтри й сортування за ціною враховують акційну ціну.
- **Накопичувальна знижка** залежить від суми всіх оплачених замовлень покупця без доставки, скасованих замовлень
  і повернених книг. Вона не згорає. Рівні задаються в адмінці; демо-дані: 1000 грн — 1 %, 2000 — 2 %,
  5000 — 5 %, 10 000 — 10 %.
- **Знижки не додаються:** кожна книга отримує найвигіднішу з акції, накопичувальної знижки й промокоду. Промокод,
  який не дає більшої вигоди, не витрачається. Промокод на фіксовану суму не діє на акційні книги.
- Якщо ціна змінилася, поки кошик був відкритий, замовлення не створюється, а покупець бачить нову ціну.

### Пропозиції

Маркетингова сторінка `/offers/<адреса>/`: заголовок і текст двома мовами, картинка до 5 МБ, період і акція.
Їх створює персонал в адмінці або через API; `seed_demo` додає приклад «П'ять книг місяця зі знижкою».

- Книги й ціни беруться з акції, тож сторінка й кошик завжди показують однаково. Без акції це сторінка з текстом.
- Пропозиція чинна, доки триває її період і акція. Після цього вона зникає з меню та списку, а за старим
  посиланням видно, що вона завершилася.
- Майбутню пропозицію може відкрити лише персонал. Книги чинної в API: `/api/v1/books/?offer=<id>`.

### Новини

Новину (заголовок і текст двома мовами, період показу) персонал додає в адмінці або через API. До трьох
найновіших видно під шапкою на кожній сторінці, доки відвідувач їх не закриє.

- Покупець закриває новину назавжди й на всіх пристроях. Вибір гостя зберігається в його сеансі, а після входу
  переходить в обліковий запис.
- Після кінця періоду новина лишається на сторінці `/news/` (меню «Ще»); там є й закриті новини.
- Майбутні та неактивні новини бачить лише персонал. В адмінці видно, скільки покупців закрили новину.
- Текст показується як звичайний: HTML у ньому не виконується, адреси стають посиланнями.

### Електронні книги

Книга може мати електронне видання: окрему ціну й файл (EPUB, FB2, MOBI, PDF або TXT до 20 МБ). Їх задає
редактор у формі книги, адмінці або через API, обидва поля разом. `seed_demo` додає до кожної другої
демо-книги файл із простим текстом «Книга 1», «Книга 3» тощо.

- У кошику паперове й електронне видання — окремі рядки. Електронна книга завжди в одному примірнику; вдруге
  купити її не можна, доки попереднє замовлення не скасоване.
- Електронна книга не має залишку й доставки. Замовлення лише з електронних книг оформлюється без способу
  доставки та після оплати одразу стає «Доставлено». Поріг безкоштовної доставки рахує лише паперові книги.
- Акції, накопичувальна знижка та промокоди діють і на електронні книги.
- Завантажити файл може тільки покупець з оплаченого замовлення: на його сторінці, у «Мої електронні книги»
  або через API (`items.download`). Для всіх інших адреса відповідає 404. Після скасування доступ зникає.
- Файли лежать у `private/`, а не в `media/`: цю теку не можна віддавати вебсервером. У Docker вона має том
  `private_data`. Заміну файлу отримають і ті, хто вже купив; видалення книги з каталогу доступу не забирає.

### Листи покупцям

| Подія | Лист |
|---|---|
| Замовлення створено, оплачено, відправлено, доставлено, скасовано | на email із замовлення; є номер відправлення, причина скасування, сума до повернення |
| Заявку на повернення отримано, схвалено, відхилено; книги отримано | туди ж; є відповідь магазину й сума |
| Книга знову в наявності | на email із профілю |

Лист надсилається після збереження змін у базі, мовою, якою покупець оформлював замовлення. Якщо поштовий
сервер не відповів, зміна все одно лишається, а помилка записується в журнал. Тексти — у `catalog/emails.py`.

**«Повідомити про наявність»** — кнопка на сторінці книги, якої немає в наявності, для користувача з email.
Лист надходить один раз, коли залишок поповнив редактор, скасоване замовлення або повернення; після цього підписка
зникає. Якщо лист не вдалося надіслати, підписка лишається, а `python manage.py send_stock_alerts` повторює
спробу (у Docker Compose — кожні 10 хвилин). Книгу за підпискою не резервують.

За замовчуванням листи виводяться звичайним текстом у консоль, де запущено сервер. Посилання в них починаються з `SITE_URL`
(`http://127.0.0.1:8000`). Для доставки налаштуйте
`SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_USE_TLS`
і `DEFAULT_FROM_EMAIL` за параметрами поштового сервера.

## Інтернаціоналізація (uk / en)

Мова за замовчуванням — українська (`LANGUAGE_CODE = "uk"`), доступна й
англійська. `LocaleMiddleware` визначає мову за сесією/cookie/`Accept-Language`;
перемикач `UK | EN` у шапці надсилає форму на `i18n/setlang/`. Перекладено моделі
(`verbose_name`), форми, шаблони (`{% translate %}`, `{% blocktranslate %}`
із множиною), повідомлення у views та листи.
Вихідні рядки в коді — англійські, переклади — у `locale/uk/LC_MESSAGES/django.po`
(+ скомпільований `django.mo`).

Оновити каталоги без GNU gettext (Windows): відредагуйте таблицю в
`scripts/build_locale.py` і виконайте

```powershell
.\.venv\Scripts\python.exe scripts/build_locale.py
```

З встановленим gettext працюють стандартні
`manage.py makemessages -l uk -l en` та `manage.py compilemessages`.

## Async API

`catalog/async_views.py` — async views з async ORM (`aget`, `async for`,
`acount`, `aexists`, `request.auser()`):
`/api/books/?q=&in_stock=1`, `/api/books/<id>/`, `/api/stats/`, `/api/orders/`.

## REST API (Django REST Framework)

Документація Swagger UI — http://127.0.0.1:8000/api/docs/, схема OpenAPI — `/api/schema/`.
Код — у застосунку `api/`, тести — у `tests/test_api.py`. Після оновлення коду
встановіть залежності та застосуйте міграції (`cart_cartitem` створює таблиці кошика).

![Swagger UI: розділи books, cart, categories, orders, token](docs/screenshots/swagger_ui.png)

| Адреса | Методи | Доступ |
|---|---|---|
| `/api/v1/token/`, `token/refresh/`, `token/verify/` | POST | усі |
| `/api/v1/books/`, `books/<id>/` | GET | усі |
| | POST, PUT, PATCH, DELETE | дозвіл Django |
| `/api/v1/categories/`, `categories/<id>/` | GET | усі |
| | POST, PUT, PATCH, DELETE | дозвіл Django |
| `/api/v1/authors/`, `authors/<id>/` | GET | усі |
| | POST, PUT, PATCH, DELETE | дозвіл Django |
| `/api/v1/publishers/`, `publishers/<id>/` | GET | усі |
| | POST, PUT, PATCH, DELETE | дозвіл Django |
| `/api/v1/cart/` | GET | власник |
| `/api/v1/cart/clear/` | DELETE | власник |
| `/api/v1/cart/items/`, `cart/items/<id>/` | GET, POST, PATCH, DELETE | власник |
| `/api/v1/profile/` | GET, PATCH | власник |
| `/api/v1/addresses/`, `addresses/<id>/` | GET, POST, PATCH, DELETE | власник |
| `/api/v1/reviews/`, `reviews/<id>/` | GET | усі |
| | POST | покупець, який отримав книгу |
| | PATCH, DELETE | власник |
| `/api/v1/reviews/<id>/hide/`, `show/` | POST | дозвіл Django |
| `/api/v1/wishlist/`, `wishlist/<id>/` | GET, POST, DELETE | власник |
| `/api/v1/stock-alerts/`, `stock-alerts/<id>/` | GET, POST, DELETE | власник; лише книга, якої немає в наявності |
| `/api/v1/reports/sales/` | GET | дозвіл `view_sales_report` |
| `/api/v1/cart/quote/` | POST | власник; розрахунок без створення замовлення |
| `/api/v1/delivery-methods/`, `delivery-methods/<id>/` | GET | усі |
| | POST, PUT, PATCH, DELETE | дозвіл Django |
| `/api/v1/promo-codes/`, `promo-codes/<id>/` | усі | дозвіл Django |
| `/api/v1/news/`, `news/<id>/` | усі | дозвіл Django; `news/<id>/close/` — користувач |
| `/api/v1/offers/`, `offers/<id>/` | усі | дозвіл Django |
| `/api/v1/promotions/`, `promotions/<id>/` | усі | дозвіл Django |
| `/api/v1/loyalty/` | GET | вхід; своя накопичувальна знижка |
| `/api/v1/orders/`, `orders/<id>/` | GET | власник; дозвіл `view_order` — усі |
| | POST, PATCH, DELETE | власник |
| `/api/v1/orders/<id>/cancel/` | POST | власник, доки не оплачено; дозвіл `cancel_order` — будь-яке |
| `/api/v1/orders/<id>/ship/`, `deliver/` | POST | дозвіл Django |
| `/api/v1/returns/`, `returns/<id>/` | GET | власник; дозвіл `view_returnrequest` — усі |
| | POST | власник замовлення |
| `/api/v1/returns/<id>/cancel/` | POST | власник, доки немає рішення |
| `/api/v1/returns/<id>/approve/`, `reject/` | POST | дозвіл `decide_returnrequest` |
| `/api/v1/returns/<id>/receive/` | POST | дозвіл `receive_returnrequest` |

- **JWT.** Отримайте токен через `POST /api/v1/token/` (`username`, `password`) і передавайте
  заголовок `Authorization: Bearer <access>`. Access діє 15 хвилин, refresh — добу.
  У Swagger UI вставте access у вікно «Authorize». Після зміни пароля старі токени не діють.
- **Кошик.** Кошик користувача зберігається в базі (`Cart`, `CartItem`) і спільний для сайту й API.
  Кошик гостя лежить у сесії й додається до кошика користувача після входу.
- **Замовлення.** `POST /api/v1/orders/` створює замовлення з кошика й очищає його. Передайте
  `delivery_method`, `address` (id) і, за потреби, `promo_code`. Поле `email`
  необов'язкове: за замовчуванням береться email користувача. Змінити можна лише замовлення,
  яке очікує оплати, а замовлення з розпочатою оплатою — видалити (409).
- **Пагінація.** 20 записів на сторінку, `?page=2`.
- **Автори книги.** Для запису передайте `author_ids` (список) і, за потреби, `publisher_id`.
  У відповіді `authors` — список, `author` — ті самі імена одним рядком. Обкладинку (`cover`)
  надсилайте як `multipart/form-data`.
- **Фільтри книг.** `category` (slug), `author` (частина імені), `author_id`, `publisher` (id), `language`,
  `year_min`, `year_max`, `price_min`, `price_max`, `in_stock`, `search`,
  `ordering` (`title`, `price`, `stock`, `year`; `-price` — за спаданням).
- **Фільтри замовлень.** `status`, `paid`, `created_after`, `created_before`, `search`, `ordering`.
- **Throttling.** 100 запитів на годину для анонімів, 1000 — для користувачів, 10 спроб входу
  на хвилину. Змінюється через `API_THROTTLE_ANON`, `API_THROTTLE_USER`, `API_THROTTLE_LOGIN`.
- **CORS.** Дозволені джерела — у `CORS_ALLOWED_ORIGINS` через кому, лише для `/api/`.

Приклад у PowerShell:

```powershell
$api = "http://127.0.0.1:8000/api/v1"
$login = Get-Credential
$token = Invoke-RestMethod "$api/token/" -Method Post -Body @{ username = $login.UserName; password = $login.GetNetworkCredential().Password }
$headers = @{ Authorization = "Bearer $($token.access)" }
Invoke-RestMethod "$api/cart/items/" -Method Post -Headers $headers -Body @{ book_id = 1; quantity = 2 }
Invoke-RestMethod "$api/orders/" -Method Post -Headers $headers
```

## Тести

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest --cov
```

`pytest-django` + `factory-boy` (`tests/factories.py`); Stripe і пошта
мокаються (`unittest.mock.patch`, `mailoutbox`). Поріг coverage — 70%
(`.coveragerc`, фактично ≈98%).

Без `POSTGRES_HOST` тести працюють на SQLite й пропускають перевірки одночасних дій: SQLite не блокує рядки.
GitHub Actions (`.github/workflows/bookstore.yml`) на кожен PR запускає тести на SQLite й PostgreSQL, `ruff`,
перевірку міграцій і схеми API.

## Структура проєкту

| Шлях | Призначення |
|---|---|
| `catalog/` | каталог, кошик, замовлення (`orders.py`), вартість (`pricing.py`), оформлення й Stripe (`checkout.py`), відгуки (`community.py`), звіт (`reports.py`) |
| `api/` | REST API: серіалізатори, ViewSets, фільтри, права доступу |
| `accounts/` | кастомний `User`, адреси, вхід, реєстрація та кабінет покупця |
| `config/` | налаштування, URL, middleware логування запитів |
| `locale/` | переклади uk/en (`.po`/`.mo`) |
| `tests/` | pytest-тести, `factories.py` (factory-boy) |
| `docs/` | звіт coverage (`coverage_report.txt`, `htmlcov/`) |

Усі views мають docstrings (що робить, метод, права, коди відповіді). Звіт про покриття:
[docs/coverage_report.txt](docs/coverage_report.txt) — загалом ≈97%, моделі (`catalog/models.py`) за
AI-згенерованими тестами — 95% (вимога ≥ 60%).

## AI Usage

Для покращення проєкту використано **Claude Code** (Claude Sonnet 5.5). Усе згенероване перевірялось
вручну й тестами.

- **Code review** трьох складних views (`create_order`, `order_pay`, `stripe_webhook`) — оригінальний код,
  рекомендації AI, що прийнято/відхилено та фінальний код: [AI_REVIEW.md](AI_REVIEW.md).
  Прийнято: блокування книг при оформленні (`select_for_update`), явне округлення в копійки,
  логування розбіжностей у вебхуку.
- **Генерація тестів** для моделей `Category`, `Book`, `Order`, `OrderItem` — `tests/test_ai_models.py`
  (кожен тест містить коментар `Generated with AI, reviewed and modified`).
- **Документація** — docstrings для всіх views та цей README.
- **Список промптів** — [AI_PROMPTS.md](AI_PROMPTS.md).

### Скріншоти прогону тестів

![pytest: 167 passed, coverage 97%](docs/screenshots/pytest_result.png)

![HTML coverage report](docs/screenshots/coverage_report.png)
