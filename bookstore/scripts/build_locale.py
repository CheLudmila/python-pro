"""Rebuild locale/<lang>/LC_MESSAGES/django.po and django.mo without GNU gettext.

Usage (from the ``bookstore`` folder)::

    python scripts/build_locale.py

With GNU gettext installed the standard ``manage.py makemessages -l uk -l en``
and ``manage.py compilemessages`` produce equivalent files. This script keeps
the Ukrainian translations in one reviewed table so the catalogs can be
regenerated on machines (e.g. Windows) that have no ``xgettext``/``msgfmt``.
"""

from pathlib import Path

import polib

ROOT = Path(__file__).resolve().parent.parent
LOCALE = ROOT / "locale"

UK_PLURALS = (
    "nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : "
    "n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);"
)

# msgid -> Ukrainian translation
SINGULAR = {
    "Name": "Назва",
    "Name in English": "Назва англійською",
    "Full name in English": "Повне ім'я англійською",
    "Biography in English": "Біографія англійською",
    "Title in English": "Назва англійською",
    "Description in English": "Опис англійською",
    "Slug": "Slug",
    "Category": "Категорія",
    "Categories": "Категорії",
    "Title": "Назва",
    "Author": "Автор",
    "Price, UAH": "Ціна, грн",
    "Description": "Опис",
    "Stock": "Залишок",
    "Book": "Книга",
    "Books": "Книги",
    "Email": "Email",
    "Created": "Створено",
    "Paid": "Оплачено",
    "Order": "Замовлення",
    "Orders": "Замовлення",
    "Book title": "Назва книги",
    "Quantity": "Кількість",
    "Unit price, UAH": "Ціна за одиницю, грн",
    "Order item": "Позиція замовлення",
    "Order items": "Позиції замовлення",
    "Email address": "Електронна пошта",
    "Title or author": "Назва або автор",
    "All categories": "Усі категорії",
    "In stock only": "Лише в наявності",
    "Email for confirmation": "Email для підтвердження",
    "Number of books": "Кількість книг",
    "Not enough copies in stock.": "На складі недостатньо примірників.",
    "Enter a whole quantity greater than zero.": "Введіть цілу кількість, більшу за нуль.",
    "Order created": "Замовлення створено",
    "Order No. %(order)s has been created. Amount due: %(total)s UAH.":
        "Замовлення № %(order)s створено. Сума до оплати: %(total)s грн.",
    "Check book availability and quantities in your cart.":
        "Перевірте наявність книг і кількість у кошику.",
    "Stripe payment is not available yet.": "Оплата Stripe поки недоступна.",
    "The payment period has expired. Create a new order from the catalog.":
        "Термін оплати минув. Створіть нове замовлення через каталог.",
    "Stripe is processing the payment. Refresh the page in a few seconds.":
        "Stripe обробляє оплату. Оновіть сторінку за кілька секунд.",
    "Could not open Stripe Checkout. Please try again.":
        "Не вдалося відкрити Stripe Checkout. Спробуйте ще раз.",
    "Book not found.": "Книгу не знайдено.",
    "Authentication required.": "Потрібна автентифікація.",
    # staff
    "Manual change": "Ручна зміна",
    "Sales report": "Звіт про продажі",
    "From": "Від",
    "To": "До",
    "The start of the period must not be later than its end.": "Початок періоду не може бути пізніше за кінець.",
    "Revenue, UAH": "Виторг, грн",
    "Amount, UAH": "Сума, грн",
    "Average order, UAH": "Середнє замовлення, грн",
    "Download CSV": "Завантажити CSV",
    "Paid orders by payment date, without cancelled ones.":
        "Оплачені замовлення за датою оплати, без скасованих.",
    "By day": "За днями",
    "Best-selling books": "Найпопулярніші книги",
    "There were no sales in this period.": "За цей період продажів не було.",
    # reviews and wishlist
    "Customer": "Покупець",
    "Rating": "Оцінка",
    "Review": "Відгук",
    "Reviews": "Відгуки",
    "Visible": "Показувати",
    "Wishlist": "Обране",
    "Wishlist item": "Обрана книга",
    "Wishlist items": "Обрані книги",
    "Add to wishlist": "Додати в обране",
    "The book is in your wishlist.": "Книга в обраному.",
    "The book has been removed from your wishlist.": "Книгу прибрано з обраного.",
    "“%(title)s” is in your cart.": "«%(title)s» у кошику.",
    "Something went wrong. Refresh the page and try again.": "Щось пішло не так. Оновіть сторінку й спробуйте ще раз.",
    "Remove from wishlist": "Прибрати з обраного",
    "You can review a book after you have received it.": "Відгук можна залишити після отримання книги.",
    "You have already reviewed this book.": "Ви вже залишили відгук про цю книгу.",
    "A review cannot be moved to another book.": "Відгук не можна перенести на іншу книгу.",
    "Thank you for your review.": "Дякуємо за відгук.",
    "Choose a rating from 1 to 5; the text must not be longer than 2000 characters.":
        "Оберіть оцінку від 1 до 5; текст має бути не довшим за 2000 символів.",
    "Your review has been deleted.": "Відгук видалено.",
    "The shop has hidden your review.": "Магазин приховав ваш відгук.",
    "Save review": "Зберегти відгук",
    "There are no reviews yet.": "Відгуків ще немає.",
    # delivery and promo codes
    "Free from, UAH": "Безкоштовно від, грн",
    "Cost of the books from which delivery is free. Empty: never free.":
        "Вартість книг, від якої доставка безкоштовна. Порожньо — завжди платна.",
    "Needs an address": "Потрібна адреса",
    "Active": "Активний",
    "Position": "Порядок",
    "Delivery method": "Спосіб доставки",
    "Delivery methods": "Способи доставки",
    "Percent": "Відсоток",
    "Fixed amount, UAH": "Фіксована сума, грн",
    "Code": "Код",
    "Discount type": "Тип знижки",
    "Discount": "Знижка",
    "Minimum order, UAH": "Мінімальне замовлення, грн",
    "Valid from": "Діє з",
    "Valid until": "Діє до",
    "Maximum number of uses": "Найбільша кількість використань",
    "Once per customer": "Один раз на покупця",
    "Used": "Використано",
    "Promo code": "Промокод",
    "Promo codes": "Промокоди",
    "A percentage must be between 0.01 and 100.": "Відсоток має бути від 0,01 до 100.",
    "The end of the period must be later than its start.": "Кінець періоду має бути пізніше за початок.",
    "This promo code already exists.": "Такий промокод уже існує.",
    "Delivery, UAH": "Доставка, грн",
    "Discount, UAH": "Знижка, грн",
    "Tracking number": "Номер відправлення",
    "Delivery": "Доставка",
    "To pay": "До сплати",
    "Calculate the cost": "Розрахувати вартість",
    "Order No. %(order)s": "Замовлення № %(order)s",
    "This promo code does not exist or is not valid now.": "Такого промокоду немає або він зараз не діє.",
    "This promo code works for orders from %(sum)s UAH.": "Промокод діє для замовлень від %(sum)s грн.",
    "This promo code has been used up.": "Промокод уже вичерпано.",
    "You have already used this promo code.": "Ви вже використали цей промокод.",
    "Choose a delivery method.": "Оберіть спосіб доставки.",
    "Choose a delivery address.": "Оберіть адресу доставки.",
    "It is used by orders. Make it inactive instead.": "Це використано в замовленнях. Зробіть неактивним.",
    # customer account
    "An account with this email address already exists.": "Обліковий запис із цією адресою вже існує.",
    "Enter a phone number, for example +380 44 123 45 67.":
        "Введіть номер телефону, наприклад +380 44 123 45 67.",
    "Recipient": "Отримувач",
    "Phone": "Телефон",
    "City": "Місто",
    "Street, building, apartment": "Вулиця, будинок, квартира",
    "Postal code": "Поштовий індекс",
    "Default address": "Основна адреса",
    "Address": "Адреса",
    "Addresses": "Адреси",
    "Current password": "Поточний пароль",
    "Needed only to change the email address.": "Потрібен лише для зміни електронної пошти.",
    "Enter your current password to change the email address.":
        "Щоб змінити електронну пошту, введіть поточний пароль.",
    "Your profile has been saved.": "Профіль збережено.",
    "Your password has been changed.": "Пароль змінено.",
    "The address has been deleted.": "Адресу видалено.",
    "My orders": "Мої замовлення",
    "Profile": "Профіль",
    "Password": "Пароль",
    "Change password": "Змінити пароль",
    "Forgot your password?": "Забули пароль?",
    "Password reset": "Відновлення пароля",
    "Enter the email address of your account and we will send you a link.":
        "Введіть електронну пошту свого облікового запису, і ми надішлемо посилання.",
    "Send the link": "Надіслати посилання",
    "If there is an account with this email address, we have sent a link to it. Check the spam folder too.":
        "Якщо обліковий запис із цією адресою існує, ми надіслали на неї посилання. Перевірте також спам.",
    "New password": "Новий пароль",
    "This link has already been used or has expired.": "Посилання вже використано або воно застаріло.",
    "Request a new link": "Надіслати нове посилання",
    "Make default": "Зробити основною",
    "You have no saved addresses.": "Збережених адрес немає.",
    "Add address": "Додати адресу",
    "All": "Усі",
    "Total": "Разом",
    "Details": "Докладніше",
    "There are no orders here yet.": "Тут ще немає замовлень.",
    "Hello, %(name)s!": "Вітаємо, %(name)s!",
    "Follow this link to set a new password:": "Перейдіть за посиланням, щоб задати новий пароль:",
    "If you did not ask for it, ignore this email: your password stays the same.":
        "Якщо ви цього не просили, не зважайте на лист: пароль залишиться тим самим.",
    "Your cart has changed. Check it and create the order again.":
        "Кошик змінився. Перевірте його та створіть замовлення ще раз.",
    # order lifecycle
    "Status": "Статус",
    "Shipped": "Відправлено",
    "Delivered": "Доставлено",
    "Cancelled": "Скасовано",
    "Date": "Дата",
    "Changed by": "Хто змінив",
    "Note": "Примітка",
    "Status change": "Зміна статусу",
    "Status history": "Історія статусів",
    "Cancellation": "Скасування",
    "Change": "Зміна",
    "Reason": "Причина",
    "Stock movement": "Рух залишку",
    "Stock movements": "Рух залишків",
    "Cancel order": "Скасувати замовлення",
    "The order has been cancelled.": "Замовлення скасовано.",
    "The payment period has expired": "Термін оплати минув",
    "The order has just changed. Refresh the page and try again.":
        "Замовлення щойно змінилося. Оновіть сторінку та спробуйте ще раз.",
    "An order with the status “%(current)s” cannot become “%(new)s”.":
        "Замовлення зі статусом «%(current)s» не може отримати статус «%(new)s».",
    "Could not stop the payment in Stripe. Please try again later.":
        "Не вдалося зупинити оплату в Stripe. Спробуйте пізніше.",
    "The order is being paid, so it cannot be cancelled now.":
        "Замовлення саме оплачується, тому зараз скасувати його не можна.",
    "A paid order can only be cancelled by the shop. Please contact us.":
        "Оплачене замовлення може скасувати лише магазин. Зверніться до нас.",
    "Orders updated: %(count)s.": "Оновлено замовлень: %(count)s.",
    "%(order)s: refund the money in Stripe.": "%(order)s: поверніть гроші у Stripe.",
    "Mark as shipped": "Позначити як відправлені",
    "Mark as delivered": "Позначити як доставлені",
    "Cancel and return the books to the stock": "Скасувати й повернути книги на склад",
    # authors, publishers and book details
    "Full name": "Повне ім'я",
    "Biography": "Біографія",
    "Authors": "Автори",
    "Publisher": "Видавництво",
    "Publishers": "Видавництва",
    "Website": "Вебсайт",
    "ISBN": "ISBN",
    "Publication year": "Рік видання",
    "Language": "Мова",
    "Number of pages": "Кількість сторінок",
    "Cover": "Обкладинка",
    "Ukrainian": "Українська",
    "English": "Англійська",
    "Polish": "Польська",
    "German": "Німецька",
    "French": "Французька",
    "The cover must not be larger than 2 MB.": "Обкладинка має бути не більшою за 2 МБ.",
    "Enter a valid ISBN-10 or ISBN-13.": "Введіть правильний ISBN-10 або ISBN-13.",
    "The publication year is too far in the future.": "Рік видання занадто далеко в майбутньому.",
    "All authors": "Усі автори",
    "All publishers": "Усі видавництва",
    "All languages": "Усі мови",
    "Price from": "Ціна від",
    "Price to": "Ціна до",
    "Sort by": "Сортування",
    "Price: low to high": "Спочатку дешевші",
    "Price: high to low": "Спочатку дорожчі",
    "Recently added": "Нещодавно додані",
    "New authors": "Нові автори",
    "Names separated by commas, if they are not in the list.": "Імена через кому, якщо їх немає у списку.",
    "An author's name must not be longer than %(max)s characters.":
        "Ім'я автора має бути не довшим за %(max)s символів.",
    "Choose an author or enter a new one.": "Оберіть автора або введіть нового.",
    "No authors yet.": "Авторів ще немає.",
    "No publishers yet.": "Видавництв ще немає.",
    # REST API
    "Carts": "Кошики",
    "Cart item": "Позиція кошика",
    "Cart items": "Позиції кошика",
    "Enter an email address for the confirmation.": "Вкажіть email для підтвердження.",
    "A category that contains books cannot be deleted.": "Категорію, у якій є книги, видалити не можна.",
    "An author who has books cannot be deleted.": "Автора, у якого є книги, видалити не можна.",
    "A publisher that has books cannot be deleted.": "Видавництво, у якого є книги, видалити не можна.",
    "Only an order that awaits payment can be changed.": "Змінити можна лише замовлення, яке очікує оплати.",
    "An order with a started payment cannot be deleted.":
        "Замовлення, оплату якого розпочато, видалити не можна.",
    # templates
    "Bookstore": "Книжковий магазин",
    "Cart": "Кошик",
    "Add book": "Додати книгу",
    "Admin": "Адмінка",
    "Log out": "Вийти",
    "Log in": "Увійти",
    "Register": "Реєстрація",
    "Book catalog": "Каталог книг",
    "Apply": "Застосувати",
    "Reset all": "Скинути все",
    "Find": "Знайти",
    "Catalog": "Каталог",
    "Dark theme": "Темна тема",
    "Offer": "Пропозиція",
    "Offers": "Пропозиції",
    "All offers": "Усі пропозиції",
    "Books of the offer": "Книги пропозиції",
    "This offer has ended.": "Ця пропозиція завершилася.",
    "There are no offers now.": "Зараз пропозицій немає.",
    "Customers do not see this offer yet.": "Покупці ще не бачать цієї пропозиції.",
    "Picture": "Картинка",
    "The picture must not be larger than 5 MB.": "Картинка має бути не більшою за 5 МБ.",
    "The address of the page.": "Адреса сторінки.",
    "Its books are shown on the page, and the offer ends together with it.":
        "Її книги показуються на сторінці, і пропозиція завершується разом із нею.",
    "News": "Новини",
    "News item": "Новина",
    "Text": "Текст",
    "Text in English": "Текст англійською",
    "Show from": "Показувати з",
    "Show until": "Показувати до",
    "After that the news stays only on the page of news. Empty: until it is closed.":
        "Після цього новина лишається тільки на сторінці новин. Порожньо: доки її не закриють.",
    "Closed by customers": "Закрили покупці",
    "Close the news": "Закрити новину",
    "There is no news yet.": "Новин поки немає.",
    "Only a damaged or a wrong book can be returned.": "Повернути можна лише пошкоджену або не ту книгу.",
    "Books of good quality cannot be returned or exchanged. You can return a damaged or misprinted book and a book "
        "you did not order.":
        "Книги належної якості не повертаються й не обмінюються. Можна повернути пошкоджену книгу, книгу з "
        "друкарським браком або ту, якої ви не замовляли.",
    "E-books cannot be returned.": "Електронні книги не повертаються.",
    "E-book": "Електронна книга",
    "e-book": "електронна",
    "E-book price, UAH": "Ціна електронної книги, грн",
    "E-book file": "Файл електронної книги",
    "The e-book is sold when it has both a price and a file.":
        "Електронна книга продається, якщо вказано і ціну, і файл.",
    "Enter both the price and the file of the e-book or neither of them.":
        "Вкажіть і ціну, і файл електронної книги або не вказуйте нічого.",
    "The e-book must not be larger than 20 MB.": "Електронна книга має бути не більшою за 20 МБ.",
    "This book has no electronic edition.": "Ця книга не має електронного видання.",
    "You have already bought or ordered this e-book.": "Ви вже купили або замовили цю електронну книгу.",
    "One copy of an e-book is enough.": "Досить одного примірника електронної книги.",
    "You can download the e-books on the page of the order and in “My e-books”.":
        "Завантажити електронні книги можна на сторінці замовлення та в розділі «Мої електронні книги».",
    "Available as an e-book": "Є електронна версія",
    "My e-books": "Мої електронні книги",
    "Bought": "Куплено",
    "Download": "Завантажити",
    "You have not bought any e-books yet.": "Ви ще не купували електронних книг.",
    "Choose an e-book": "Вибрати електронну книгу",
    "You can download the e-books after the payment. They cannot be returned.":
        "Електронні книги можна завантажити після оплати. Вони не повертаються.",
    "This e-book is not for sale or you already have it":
        "Ця електронна книга не продається або вже є у вас",
    "Add the e-book to cart": "Додати електронну книгу в кошик",
    "You can download the file right after the payment. E-books cannot be returned.":
        "Файл можна завантажити одразу після оплати. Електронні книги не повертаються.",
    "Sale": "Акції",
    "Promotion": "Акція",
    "Promotions": "Акції",
    "Discount, %": "Знижка, %",
    "All books of these categories. A promotion without books and categories changes nothing.":
        "Усі книги цих категорій. Акція без книг і категорій нічого не змінює.",
    "The discount must be between 1 and 90 percent.": "Знижка має бути від 1 до 90 відсотків.",
    "Loyalty discount tier": "Рівень накопичувальної знижки",
    "Loyalty discount tiers": "Рівні накопичувальної знижки",
    "Loyalty discount": "Накопичувальна знижка",
    "Loyalty discount, %": "Накопичувальна знижка, %",
    "Bought in total, UAH": "Куплено за весь час, грн",
    "Regular price": "Звичайна ціна",
    "On sale only": "Лише акційні",
    "until %(date)s": "до %(date)s",
    "With the discount": "Зі знижкою",
    "The prices have changed. Check your cart and create the order again.":
        "Ціни змінилися. Перевірте кошик і створіть замовлення ще раз.",
    "The promo code was not used: your prices are already better without it.":
        "Промокод не використано: без нього ваші ціни вже вигідніші.",
    "My discount": "Моя знижка",
    "You have bought books for": "Ви купили книг на",
    "Progress to the next discount": "Скільки лишилося до наступної знижки",
    "%(left)s UAH more to a discount of %(percent)s%%": "Ще %(left)s грн до знижки %(percent)s%%",
    "You have the largest discount.": "У вас найбільша знижка.",
    "Paid orders count, without delivery and returned books. The discount does not expire. It is not added to a "
    "sale or a promo code: every book gets the best discount for you.":
        "Рахуються оплачені замовлення без доставки й повернених книг. Знижка не згорає. Вона не додається до "
        "акції чи промокоду: для кожної книги діє найвигідніша для вас знижка.",
    "All books": "Усі книги",
    "More": "Ще",
    "My shop": "Мій магазин",
    "For the staff": "Для працівників",
    "New here?": "Ще не з нами?",
    "Create an account": "Створити кабінет",
    "Filters": "Фільтри",
    "Close": "Закрити",
    "from": "від",
    "to": "до",
    "from %(price)s UAH": "від %(price)s грн",
    "to %(price)s UAH": "до %(price)s грн",
    "Remove the filter: %(name)s": "Прибрати фільтр: %(name)s",
    "UAH": "грн",
    "In stock": "У наявності",
    "Out of stock": "Немає в наявності",
    "No books found.": "Книг не знайдено.",
    "Pages": "Сторінки",
    "Previous": "Назад",
    "Next": "Далі",
    "The book was removed from the catalog": "Книгу видалено з каталогу",
    "Not available in this quantity": "Недоступна в цій кількості",
    "Remove": "Видалити",
    "Total %(total)s UAH": "Разом %(total)s грн",
    "Create order": "Створити замовлення",
    "Log in to check out": "Увійти для оформлення",
    "Clear cart": "Очистити кошик",
    "Your cart is empty.": "Кошик порожній.",
    "Back to catalog": "До каталогу",
    "No. %(number)s": "№ %(number)s",
    "Awaiting payment": "Очікує оплати",
    "Under consideration": "Розглядається",
    "Approved, waiting for the books": "Схвалено, чекаємо на книги",
    "Rejected": "Відхилено",
    "Cancelled by the buyer": "Скасовано покупцем",
    "Books received": "Книги отримано",
    "Damaged or misprinted book": "Книга пошкоджена або з браком",
    "Not the book I ordered": "Не та книга, яку я замовляв(-ла)",
    "I changed my mind": "Книга мені не підходить",
    "Other reason": "Інша причина",
    "Comment": "Коментар",
    "To refund, UAH": "До повернення, грн",
    "Answer of the shop": "Відповідь магазину",
    "Decision": "Рішення",
    "Return": "Повернення",
    "Returns": "Повернення",
    "Returned book": "Повернена книга",
    "Returned books": "Повернені книги",
    "Only a delivered order can be returned.": "Повернути можна лише доставлене замовлення.",
    "The return period of %(days)s days is over.": "Строк повернення (%(days)s днів) минув.",
    "The shop is already considering a return request for this order.":
        "Магазин уже розглядає заявку на повернення за цим замовленням.",
    "All books of this order have already been returned.": "Усі книги цього замовлення вже повернено.",
    "You cannot return more copies than you have.": "Не можна повернути більше примірників, ніж у вас є.",
    "Choose at least one book to return.": "Виберіть щонайменше одну книгу для повернення.",
    "Explain to the buyer why the return is rejected.": "Поясніть покупцеві, чому повернення відхилено.",
    "A return with the status “%(current)s” cannot become “%(new)s”.":
        "Повернення зі статусом «%(current)s» не може стати «%(new)s».",
    "You can return up to %(count)s.": "Можна повернути до %(count)s.",
    "The return request has been sent.": "Заявку на повернення надіслано.",
    "The return request has been cancelled.": "Заявку на повернення скасовано.",
    "The return is now: %(status)s.": "Статус повернення: %(status)s.",
    "Refund %(sum)s UAH in Stripe.": "Поверніть %(sum)s грн у Stripe.",
    "Return books": "Повернути книги",
    "You can request a return until %(date)s. The price of the books is refunded with your "
        "discount; the delivery is not refunded.":
        "Подати заявку можна до %(date)s. Вартість книг повертається з урахуванням вашої знижки, "
        "вартість доставки не повертається.",
    "Send the request": "Надіслати заявку",
    "There are no returns here yet.": "Тут ще немає повернень.",
    "Number": "Номер",
    "Buyer": "Покупець",
    "Return No. %(number)s": "Повернення № %(number)s",
    "Answer to the buyer": "Відповідь покупцеві",
    "Required if you reject the return.": "Обов'язкова, якщо ви відхиляєте повернення.",
    "Approve": "Схвалити",
    "Reject": "Відхилити",
    "Damaged books will not go back on sale.": "Пошкоджені книги не повернуться в продаж.",
    "The books will go back on sale.": "Книги повернуться в продаж.",
    "Cancel the return": "Скасувати повернення",
    "Refunds": "Повернення коштів",
    "Revenue without refunds, UAH": "Виторг без повернень, грн",
    "The same book is listed twice.": "Ту саму книгу вказано двічі.",
    "Order paid": "Замовлення оплачено",
    "We have received the payment for order No. %(order)s: %(total)s UAH.":
        "Ми отримали оплату замовлення № %(order)s: %(total)s грн.",
    "Order shipped": "Замовлення відправлено",
    "Order No. %(order)s is on its way to you.": "Замовлення № %(order)s уже прямує до вас.",
    "Order delivered": "Замовлення доставлено",
    "Order No. %(order)s has been delivered.": "Замовлення № %(order)s доставлено.",
    "Order cancelled": "Замовлення скасовано",
    "Order No. %(order)s has been cancelled.": "Замовлення № %(order)s скасовано.",
    "Return request received": "Заявку на повернення отримано",
    "We have received your return request No. %(number)s and will answer it soon.":
        "Ми отримали вашу заявку на повернення № %(number)s і скоро відповімо.",
    "Return approved": "Повернення схвалено",
    "Return No. %(number)s is approved. Please send us the books.":
        "Повернення № %(number)s схвалено. Будь ласка, надішліть нам книги.",
    "Return rejected": "Повернення відхилено",
    "Unfortunately, return No. %(number)s is rejected.": "На жаль, повернення № %(number)s відхилено.",
    "Returned books received": "Повернені книги отримано",
    "We have received the books of return No. %(number)s.": "Ми отримали книги за поверненням № %(number)s.",
    "Tracking number: %(number)s": "Номер відправлення: %(number)s",
    "If a book is damaged or is not the one you ordered, you can return it within %(days)s days.":
        "Якщо книга пошкоджена або це не та книга, яку ви замовляли, її можна повернути протягом %(days)s днів.",
    "Reason: %(reason)s": "Причина: %(reason)s",
    "The shop will refund %(sum)s UAH.": "Магазин поверне %(sum)s грн.",
    "Amount to refund: %(sum)s UAH": "Сума до повернення: %(sum)s грн",
    "Answer of the shop: %(answer)s": "Відповідь магазину: %(answer)s",
    "Back in stock: %(title)s": "Знову в наявності: %(title)s",
    "“%(title)s” is in stock again. Price: %(price)s UAH.":
        "Книга «%(title)s» знову в наявності. Ціна: %(price)s грн.",
    "Hello!": "Вітаємо!",
    "Stock alert": "Підписка на наявність",
    "Stock alerts": "Підписки на наявність",
    "This book is already in stock.": "Ця книга вже є в наявності.",
    "Add an email address to your profile first.": "Спершу додайте електронну пошту у профілі.",
    "We will write to %(email)s when the book is in stock.":
        "Ми напишемо на %(email)s, коли книга з'явиться в наявності.",
    "We will not write to you about this book.": "Ми не писатимемо вам про цю книгу.",
    "You will get an email when the book is in stock.": "Ви отримаєте лист, коли книга з'явиться в наявності.",
    "Do not notify me": "Не повідомляти",
    "Notify me when available": "Повідомити про наявність",
    "Log in to get an email when the book is in stock": "Увійдіть, щоб отримати лист, коли книга з'явиться",
    "Pay with Stripe": "Оплатити через Stripe",
    "Pay with a demo card": "Оплатити тестовою карткою",
    "Demo payment": "Тестова оплата",
    "Demo payment is not available.": "Тестова оплата недоступна.",
    "This is a learning shop: no money is taken. Never enter a real card here.":
        "Це навчальний магазин: гроші не списуються. Ніколи не вводьте тут справжню картку.",
    "Demo cards": "Тестові картки",
    "Any future date and any 3 digits of the CVC will do.":
        "Підійде будь-яка майбутня дата й будь-які 3 цифри CVC.",
    "The payment goes through": "Оплата проходить",
    "The bank declined the card. Try another one.": "Банк відхилив картку. Спробуйте іншу.",
    "There is not enough money on the card.": "На картці недостатньо коштів.",
    "Card number": "Номер картки",
    "Valid until (MM/YY)": "Діє до (ММ/РР)",
    "CVC": "CVC",
    "Only the demo cards are accepted here.": "Тут приймаються лише тестові картки.",
    "Enter the month and the year as MM/YY.": "Введіть місяць і рік у форматі ММ/РР.",
    "The card has expired.": "Термін дії картки минув.",
    "Enter the 3 digits of the CVC.": "Введіть 3 цифри CVC.",
    "The order has been paid.": "Замовлення оплачено.",
    "Pay": "Оплатити",
    "Back to the order": "До замовлення",
    "This book is no longer in your cart.": "Цієї книги вже немає у вашому кошику.",
    "Update": "Оновити",
    "Edit book": "Редагування книги",
    "New book": "Нова книга",
    "Save": "Зберегти",
    "Cancel": "Скасувати",
    "Add to cart": "До кошика",
    "Edit": "Редагувати",
    "Delete": "Видалити",
    "Delete book": "Видалення книги",
    "Delete “%(title)s” from the catalog?": "Видалити «%(title)s» з каталогу?",
    "Sign up": "Зареєструватися",
}

# (msgid, msgid_plural) -> uk forms
PLURAL = {
    ("%(counter)s review", "%(counter)s reviews"): [
        "%(counter)s відгук", "%(counter)s відгуки", "%(counter)s відгуків",
    ],
    ("%(counter)s book", "%(counter)s books"): ["%(counter)s книга", "%(counter)s книги", "%(counter)s книг"],
    ("Show %(counter)s book", "Show %(counter)s books"): [
        "Показати %(counter)s книгу", "Показати %(counter)s книги", "Показати %(counter)s книг",
    ],
    ("%(counter)s book found", "%(counter)s books found"): [
        "Знайдено %(counter)s книгу",
        "Знайдено %(counter)s книги",
        "Знайдено %(counter)s книг",
    ],
}


def build(lang):
    po = polib.POFile()
    po.metadata = {
        "Project-Id-Version": "bookstore 1.0",
        "Language": lang,
        "MIME-Version": "1.0",
        "Content-Type": "text/plain; charset=UTF-8",
        "Content-Transfer-Encoding": "8bit",
        "Plural-Forms": UK_PLURALS if lang == "uk" else "nplurals=2; plural=(n != 1);",
    }
    for msgid, uk in SINGULAR.items():
        po.append(polib.POEntry(msgid=msgid, msgstr=uk if lang == "uk" else ""))
    for (singular, plural), forms in PLURAL.items():
        entry = polib.POEntry(msgid=singular, msgid_plural=plural)
        entry.msgstr_plural = (
            dict(enumerate(forms)) if lang == "uk" else {0: "", 1: ""}
        )
        po.append(entry)
    path = LOCALE / lang / "LC_MESSAGES"
    path.mkdir(parents=True, exist_ok=True)
    po.save(str(path / "django.po"))
    po.save_as_mofile(str(path / "django.mo"))
    return po


if __name__ == "__main__":
    for language in ("uk", "en"):
        catalog = build(language)
        print(f"{language}: {len(catalog)} entries")
