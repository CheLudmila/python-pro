"""English texts of the demo data (see ``seed_demo``), keyed by the Ukrainian ones."""

CATEGORIES = {
    "Українська класика": "Ukrainian classics",
    "Світова класика": "World classics",
    "Фантастика": "Science fiction and fantasy",
    "Детективи": "Detective stories",
    "Дитячі книги": "Children's books",
    "Програмування": "Programming",
    "Саморозвиток": "Self-development",
}

# name: (name, description)
PUBLISHERS = {
    "Демо-книга": ("Demo Book", "An invented publisher of Ukrainian and world classics."),
    "Синя сова": ("Blue Owl", "An invented publisher of fantasy, detective stories and children's books."),
    "Byte & Page": ("", "An invented publisher of technical books."),
    "Крок уперед": ("Step Forward", "An invented publisher of self-development books."),
}

DELIVERY = {
    "Самовивіз": ("Pickup", "From the shop, during working hours"),
    "Поштове відділення": ("Post office", "2–4 days"),
    "Кур'єр": ("Courier", "The next day"),
}

# name: (name, biography)
AUTHORS = {
    "Тарас Шевченко": ("Taras Shevchenko", "Ukrainian poet and artist (1814–1861)."),
    "Леся Українка": ("Lesya Ukrainka", "Ukrainian writer, poet and playwright (1871–1913)."),
    "Іван Франко": ("Ivan Franko", "Ukrainian writer, poet and scholar (1856–1916)."),
    "Михайло Коцюбинський": (
        "Mykhailo Kotsiubynsky", "Ukrainian writer, a master of impressionist prose (1864–1913).",
    ),
    "Джордж Орвелл": ("George Orwell", "English writer and journalist (1903–1950)."),
    "Джейн Остін": ("Jane Austen", "English writer (1775–1817)."),
    "Артур Конан Дойл": (
        "Arthur Conan Doyle", "British writer, the author of the Sherlock Holmes stories (1859–1930).",
    ),
    "Аґата Крісті": ("Agatha Christie", "English writer of detective stories (1890–1976)."),
    "Герберт Веллс": ("H. G. Wells", "English writer, one of the founders of science fiction (1866–1946)."),
    "Террі Пратчетт": ("Terry Pratchett", "English fantasy writer (1948–2015)."),
    "Льюїс Керрол": ("Lewis Carroll", "English writer and mathematician (1832–1898)."),
    "Роберт Мартін": ("Robert C. Martin", "American software engineer and author of books on code quality."),
    "Ніл Ґейман": ("Neil Gaiman", ""),
    "Еріх Гамма": ("Erich Gamma", ""),
    "Річард Гелм": ("Richard Helm", ""),
    "Ральф Джонсон": ("Ralph Johnson", ""),
    "Джон Вліссідес": ("John Vlissides", ""),
    "Джеймс Клір": ("James Clear", ""),
    "Бессел ван дер Колк": ("Bessel van der Kolk", ""),
    "Сара Гарві": ("Sarah Harvey", ""),
    "Стівен Кові": ("Stephen R. Covey", ""),
    "Деніел Канеман": ("Daniel Kahneman", ""),
    "Чарлз Дахіґґ": ("Charles Duhigg", ""),
    "Дейл Карнегі": ("Dale Carnegie", ""),
    "Віктор Франкл": ("Viktor E. Frankl", ""),
    "Марк Менсон": ("Mark Manson", ""),
    "Ектор Ґарсія": ("Héctor García", ""),
    "Франсеск Міральєс": ("Francesc Miralles", ""),
    "Екгарт Толле": ("Eckhart Tolle", ""),
    "Керол Двек": ("Carol S. Dweck", ""),
    "Анджела Дакворт": ("Angela Duckworth", ""),
    "Мігай Чиксентмігаї": ("Mihaly Csikszentmihalyi", ""),
    "Деніел Ґоулман": ("Daniel Goleman", ""),
    "Дон Міґель Руїс": ("Don Miguel Ruiz", ""),
    "Ґреґ Маккеон": ("Greg McKeown", ""),
    "Кел Ньюпорт": ("Cal Newport", ""),
    "Марі Кондо": ("Marie Kondo", ""),
    "Роберт Кійосакі": ("Robert T. Kiyosaki", ""),
    "Сьюзен Кейн": ("Susan Cain", ""),
    "Морґан Гаузел": ("Morgan Housel", ""),
    "Гел Елрод": ("Hal Elrod", ""),
    "Метью Вокер": ("Matthew Walker", ""),
    "Наполеон Гілл": ("Napoleon Hill", ""),
}

# title: (title, description); the title is empty when it is English already
BOOKS = {
    "Кобзар": ("Kobzar", "A collection of poems by Taras Shevchenko."),
    "Гайдамаки": ("Haidamaky", "A historical poem about the uprising of 1768."),
    "Лісова пісня": ("The Forest Song", "A fairy drama about the love of Mavka and Lukash."),
    "Кассандра": ("Cassandra", "A dramatic poem about the Trojan prophetess nobody believes."),
    "Захар Беркут": ("Zakhar Berkut", "A historical novel about a Carpathian community and the Mongol invasion."),
    "Перехресні стежки": ("Crossed Paths", "A novel about a lawyer who returns to the town of his youth."),
    "Тіні забутих предків": (
        "Shadows of Forgotten Ancestors", "A story about the life of the Hutsuls and the love of Ivan and Marichka.",
    ),
    "Intermezzo": ("", "A short story about being tired of the city and recovering in nature."),
    "1984": ("", "A dystopia about a society under total surveillance."),
    "Колгосп тварин": ("Animal Farm", "A satirical tale about a farm where the animals took power."),
    "Гордість і упередження": ("Pride and Prejudice", "A novel about Elizabeth Bennet and Mr Darcy."),
    "Emma": ("", "A novel in English about a girl who loves arranging other people's lives."),
    "Етюд у багряних тонах": ("A Study in Scarlet", "The first case of Sherlock Holmes and Dr Watson."),
    "Собака Баскервілів": (
        "The Hound of the Baskervilles", "Sherlock Holmes investigates a family curse on the moors of Devon.",
    ),
    "Вбивство у «Східному експресі»": (
        "Murder on the Orient Express", "Hercule Poirot looks for a murderer on a train stuck in the snow.",
    ),
    "Смерть на Нілі": ("Death on the Nile", "Hercule Poirot investigates a crime on a cruise steamer."),
    "Війна світів": ("The War of the Worlds", "A novel about the Martian invasion of the Earth."),
    "The Time Machine": ("", "A story in English about a journey to the distant future."),
    "Колір магії": ("The Colour of Magic", "The first book of the Discworld series."),
    "Добрі передвісники": ("Good Omens", "An angel and a demon try to cancel the end of the world."),
    "Аліса в Країні Див": ("Alice in Wonderland", "A tale about a girl who followed the White Rabbit."),
    "Аліса в Задзеркаллі": (
        "Through the Looking-Glass", "More adventures of Alice in the world on the other side of the mirror.",
    ),
    "Чистий код": ("Clean Code", "How to write code that is easy to read and change."),
    "Clean Architecture": ("", "A book in English about the structure of software systems."),
    "Design Patterns": ("", "A classic book in English about 23 design patterns."),
    "Атомні звички": ("Atomic Habits", "How small daily changes gradually give a big result."),
    "Тіло веде лік": (
        "The Body Keeps the Score", "How trauma affects the brain and the body, and what helps to recover.",
    ),
    "Кайдзен": ("Kaizen", "The Japanese approach to change: step by step, without sudden leaps."),
    "7 звичок надзвичайно ефективних людей": (
        "The 7 Habits of Highly Effective People", "Principles of personal and professional effectiveness.",
    ),
    "Мислення швидке й повільне": (
        "Thinking, Fast and Slow", "Two systems of thinking and the mistakes we do not notice.",
    ),
    "Сила звички": ("The Power of Habit", "How habits are formed and how to change them."),
    "Як здобувати друзів і впливати на людей": (
        "How to Win Friends and Influence People", "A classic book about communication and respect for others.",
    ),
    "Людина в пошуках справжнього сенсу": (
        "Man's Search for Meaning",
        "A psychiatrist who survived the concentration camps writes about the search for meaning.",
    ),
    "Витончене мистецтво забивати на все": (
        "The Subtle Art of Not Giving a F*ck", "How to choose what is really worth caring about.",
    ),
    "Ікіґай": ("Ikigai", "The Japanese idea of a life filled with meaning."),
    "Сила моменту тепер": ("The Power of Now", "About the skill of living in the present."),
    "Налаштуйся на зміни": ("Mindset", "How a growth mindset differs from a fixed one."),
    "Твердість характеру": ("Grit", "Why perseverance often matters more than talent."),
    "Потік": ("Flow", "The psychology of being completely absorbed in what you do."),
    "Емоційний інтелект": (
        "Emotional Intelligence", "Why understanding emotions matters no less than IQ.",
    ),
    "Чотири угоди": ("The Four Agreements", "Four simple rules of personal freedom."),
    "Есенціалізм": ("Essentialism", "Less but better: how to focus on what matters."),
    "Глибока робота": ("Deep Work", "How to work with focus when everything distracts you."),
    "Магічне прибирання": (
        "The Life-Changing Magic of Tidying Up", "The Japanese method of putting your home in order.",
    ),
    "Багатий тато, бідний тато": ("Rich Dad Poor Dad", "Two views on money and financial education."),
    "Сила інтровертів": ("Quiet", "About the strengths of quiet people in a loud world."),
    "Психологія грошей": ("The Psychology of Money", "Short stories about how we really treat money."),
    "Магія ранку": ("The Miracle Morning", "Morning rituals for a productive day."),
    "Як перестати хвилюватися й почати жити": (
        "How to Stop Worrying and Start Living", "Practical advice on coping with anxiety.",
    ),
    "Чому ми спимо": ("Why We Sleep", "A scientific story about sleep and how it affects health."),
    "Цифровий мінімалізм": (
        "Digital Minimalism", "How to get your attention and time back in a world of screens.",
    ),
    "Думай і багатій": ("Think and Grow Rich", "A classic book about goals, persistence and success."),
}
