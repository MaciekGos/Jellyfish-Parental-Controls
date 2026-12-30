"""
fun_facts.py - "Ciekawostki" pokazywane dziecku na ekranie blokady zamiast
samego zakazu.

Idea: gdy czas się skończy, ekran blokady nie musi oznaczać końca zabawy -
zamiast tylko zachęcać dziecko do szukania sposobów obejścia blokady, może
zaoferować coś zupełnie innego: ciekawostkę (na razie), a w przyszłości też
łamigłówkę, prostą grę czy przepis kulinarny.

Pula ciekawostek składa się z:
- ciekawostek domyślnych wbudowanych w aplikację (DEFAULT_FACTS),
- ciekawostek rodzica - dodanych ręcznie w Panelu Rodzica → Ciekawostki
  (przycisk "Dodaj"), albo automatycznie zaimportowanych z kolejki
  /new_facts w Appwrite (patrz appwrite_client._process_new_facts) - czyli
  np. dodanych zdalnie z aplikacji mobilnej.

Włączenie/wyłączenie oraz sama pula są WSPÓLNE dla całego komputera (patrz
shared_settings.py) - rodzic konfiguruje je raz, a obowiązują na ekranie
blokady każdego dziecka na tym PC.
"""

import random
import lang
import shared_settings

DEFAULT_FACTS = [
    {
        "pl": "Jogurtowa miseczka: poproś dorosłego o umycie i pokrojenie owoców. Wymieszaj je z jogurtem i płatkami owsianymi. Sprawdź z dorosłym, czy składniki są dla Ciebie odpowiednie.",
        "en": "Yogurt bowl: ask an adult to wash and cut some fruit. Mix it with yogurt and oats. Check with an adult that the ingredients are right for you.",
        "es": "Bol de yogur: pide a una persona adulta que lave y corte fruta. Mézclala con yogur y copos de avena. Comprueba con esa persona que los ingredientes sean adecuados para ti.",
        "de": "Joghurt-Schale: Bitte einen Erwachsenen, Obst zu waschen und zu schneiden. Mische es mit Joghurt und Haferflocken. Prüfe gemeinsam, ob die Zutaten für dich geeignet sind.",
    },
    {
        "pl": "Kolorowy wrap bez gotowania: posmaruj tortillę serkiem śmietankowym, dodaj umyte liście sałaty i zwiń. Poproś dorosłego o przygotowanie składników i sprawdź alergeny.",
        "en": "No-cook colorful wrap: spread cream cheese on a tortilla, add washed lettuce leaves, and roll it up. Ask an adult to prepare the ingredients and check for allergies.",
        "es": "Wrap de colores sin cocinar: unta queso crema en una tortilla, añade hojas de lechuga lavadas y enróllala. Pide a una persona adulta que prepare los ingredientes y compruebe las alergias.",
        "de": "Bunter Wrap ohne Kochen: Bestreiche einen Wrap mit Frischkäse, gib gewaschene Salatblätter darauf und rolle ihn zusammen. Bitte einen Erwachsenen, die Zutaten vorzubereiten und Allergien zu prüfen.",
    },
    {
        "pl": "Kanapka w kształcie buźki: ułóż na kromce pieczywa ser i gotowe do jedzenia warzywa. Poproś dorosłego o umycie i pokrojenie warzyw; nie używaj noża ani kuchenki samodzielnie.",
        "en": "A smiley-face sandwich: arrange cheese and ready-to-eat vegetables on a slice of bread. Ask an adult to wash and cut the vegetables; don't use a knife or stove on your own.",
        "es": "Sándwich con cara sonriente: coloca queso y verduras listas para comer sobre una rebanada de pan. Pide a una persona adulta que lave y corte las verduras; no uses cuchillos ni fogones sin ayuda.",
        "de": "Lustiges Brotgesicht: Belege eine Scheibe Brot mit Käse und essfertigem Gemüse. Bitte einen Erwachsenen, das Gemüse zu waschen und zu schneiden. Benutze Messer und Herd nicht allein.",
    },
    {
        "pl": "Owocowe szaszłyki bez patyczków: ułóż na talerzu kawałki miękkich owoców przygotowane przez dorosłego. Możesz tworzyć kolorowe wzory - jedz z talerza, bez ostrych patyczków.",
        "en": "Fruit pattern plate: ask an adult to prepare pieces of soft fruit. Arrange them in colorful patterns on a plate and eat them from the plate-no sharp skewers needed.",
        "es": "Plato de frutas de colores: pide a una persona adulta que prepare trozos de fruta blanda. Ordénalos formando dibujos de colores y cómelos del plato, sin usar palillos puntiagudos.",
        "de": "Bunter Obstteller: Bitte einen Erwachsenen, weiche Früchte vorzubereiten. Lege daraus bunte Muster auf einem Teller und iss sie direkt vom Teller - spitze Spieße brauchst du nicht.",
    },
    {
        "pl": "Mini piknik w domu: przygotuj z dorosłym talerz z pieczywem, serem i umytymi owocami. Usiądźcie przy stole i po posiłku wspólnie posprzątajcie.",
        "en": "Indoor mini-picnic: with an adult, prepare a plate with bread, cheese, and washed fruit. Sit at the table, then tidy up together.",
        "es": "Minipícnic en casa: prepara con una persona adulta un plato con pan, queso y fruta lavada. Siéntense a la mesa y después recojan juntos.",
        "de": "Mini-Picknick drinnen: Bereite mit einem Erwachsenen einen Teller mit Brot, Käse und gewaschenem Obst vor. Esst am Tisch und räumt danach gemeinsam auf.",
    },
    {
        "pl": "Zaprojektuj własną kartę menu: narysuj trzy bezpieczne przekąski, które lubisz, i poproś dorosłego o pomoc w sprawdzeniu składników.",
        "en": "Design your own menu: draw three safe snacks you enjoy, then ask an adult to help check their ingredients.",
        "es": "Diseña tu propio menú: dibuja tres meriendas seguras que te gusten y pide a una persona adulta que te ayude a revisar sus ingredientes.",
        "de": "Gestalte deine eigene Speisekarte: Zeichne drei sichere Snacks, die du magst, und bitte einen Erwachsenen, mit dir die Zutaten zu prüfen.",
    },
    {
        "pl": "Domowe poszukiwanie kolorów: znajdź w pokoju pięć przedmiotów w wybranym kolorze. Nie wspinaj się i nie otwieraj szafek ani urządzeń.",
        "en": "Color hunt at home: find five objects of a chosen color in your room. Don't climb or open cabinets or appliances.",
        "es": "Búsqueda de colores en casa: encuentra cinco objetos de un color elegido en tu habitación. No te subas a muebles ni abras armarios o aparatos.",
        "de": "Farben-Suche zu Hause: Finde fünf Gegenstände in deiner Zimmerfarbe. Klettere nicht und öffne keine Schränke oder Geräte.",
    },
    {
        "pl": "Zrób papierowy samolot z kartki i sprawdź, jak daleko poleci. Rzucaj tylko w wolnym miejscu, z dala od ludzi, zwierząt i delikatnych rzeczy.",
        "en": "Make a paper airplane and see how far it flies. Throw it only in a clear space, away from people, pets, and fragile things.",
        "es": "Haz un avión de papel y mira qué distancia vuela. Lánzalo solo en un espacio despejado, lejos de personas, mascotas y objetos frágiles.",
        "de": "Bastle ein Papierflugzeug und probiere aus, wie weit es fliegt. Wirf es nur an einem freien Platz und nicht in die Nähe von Menschen, Haustieren oder zerbrechlichen Dingen.",
    },
    {
        "pl": "Wymyśl historię obrazkową: narysuj bohatera, miejsce i zakończenie. Poproś kogoś bliskiego, żeby zgadł, co się wydarzyło.",
        "en": "Create a picture story: draw a character, a place, and an ending. Ask someone you trust to guess what happened.",
        "es": "Crea una historia en dibujos: dibuja un personaje, un lugar y un final. Pide a alguien de confianza que adivine qué pasó.",
        "de": "Erfinde eine Bildergeschichte: Zeichne eine Figur, einen Ort und ein Ende. Bitte eine vertraute Person zu erraten, was passiert ist.",
    },
    {
        "pl": "Przerwa na rozciąganie: poruszaj powoli ramionami i sięgnij dłońmi wysoko, tylko jeśli jest to wygodne. Zatrzymaj się, jeśli coś boli.",
        "en": "Stretch break: gently roll your shoulders and reach up only if it feels comfortable. Stop if anything hurts.",
        "es": "Pausa para estirarse: mueve los hombros suavemente y estira los brazos solo si te resulta cómodo. Para si algo te duele.",
        "de": "Dehnpause: Kreise sanft mit den Schultern und strecke die Arme nur, wenn es sich gut anfühlt. Höre auf, wenn etwas wehtut.",
    },
    {
        "pl": "Zbuduj małe miasto z papieru i klocków. Zostaw przejścia, nie ustawiaj budowli wysoko i poproś dorosłego o pomoc przy nożyczkach.",
        "en": "Build a tiny town from paper and blocks. Leave clear paths, keep buildings low, and ask an adult for help with scissors.",
        "es": "Construye una pequeña ciudad con papel y bloques. Deja caminos libres, mantén bajas las construcciones y pide ayuda a una persona adulta para usar tijeras.",
        "de": "Baue eine kleine Stadt aus Papier und Bausteinen. Lass Wege frei, baue nicht hoch und bitte einen Erwachsenen um Hilfe mit der Schere.",
    },
    {
        "pl": "Zrób zakładkę do książki: ozdób pasek papieru kredkami. Używaj tylko bezpiecznych przyborów i poproś dorosłego o pomoc z nożyczkami.",
        "en": "Make a bookmark: decorate a strip of paper with crayons. Use child-safe supplies and ask an adult for help with scissors.",
        "es": "Haz un marcapáginas: decora una tira de papel con lápices de colores. Usa materiales seguros y pide ayuda a una persona adulta para usar tijeras.",
        "de": "Bastle ein Lesezeichen: Verziere einen Papierstreifen mit Buntstiften. Verwende kindersichere Materialien und bitte einen Erwachsenen um Hilfe mit der Schere.",
    },
]


def get_settings() -> dict:
    return shared_settings.get_fun_facts_settings()


def is_enabled() -> bool:
    return get_settings()["enabled"]


def set_enabled(value: bool):
    shared_settings.set_fun_facts_enabled(bool(value))


def set_default_facts_enabled(value: bool):
    shared_settings.set_fun_facts_default_enabled(bool(value))


def get_parent_facts(child_id: str = None) -> list:
    """Zwraca ciekawostki rodzica jako listę słowników
    {"text":.., "child_id":..} ("" = globalna).

    child_id=None (domyślnie) -> WSZYSTKIE ciekawostki (widok Panelu Rodzica,
    zarządzanie pełną listą).
    child_id="" -> tylko ciekawostki globalne.
    child_id=<nazwa dziecka> -> ciekawostki globalne + przypisane WYŁĄCZNIE
    temu dziecku (widok/losowanie na ekranie blokady konkretnego dziecka)."""
    facts = get_settings()["parent_facts"]
    if child_id is None:
        return facts
    return [f for f in facts if not f["child_id"] or f["child_id"] == child_id]


def add_parent_fact(text: str, child_id: str = ""):
    """child_id="" -> ciekawostka globalna (dla wszystkich dzieci).
    child_id=<nazwa dziecka> -> ciekawostka przypisana tylko temu dziecku."""
    shared_settings.add_parent_fun_fact(text, child_id)


def remove_parent_fact(text: str, child_id: str = ""):
    shared_settings.remove_parent_fun_fact(text, child_id)


def get_all_active_facts(child_id: str = None) -> list:
    """Zwraca listę TEKSTÓW ciekawostek aktualnie dostępnych do wylosowania
    dla danego dziecka (child_id=None -> tylko domyślne + globalne, czyli
    zachowanie sprzed wprowadzenia przypisywania per dziecko), zgodnie z
    ustawieniami rodzica (włącz/wyłącz + domyślne + własne)."""
    s = get_settings()
    if not s["enabled"]:
        return []
    facts = []
    if s["default_enabled"]:
        language = lang.get_lang()
        facts.extend(fact.get(language) or fact["en"] for fact in DEFAULT_FACTS)
    facts.extend(f["text"] for f in get_parent_facts(child_id if child_id is not None else ""))
    return facts


def get_updated_at() -> int:
    """Timestamp (unix, sekundy) ostatniej lokalnej zmiany ustawień
    ciekawostek - patrz shared_settings.replace_all_fun_facts i
    appwrite_client._sync_fun_facts (last-write-wins vs. telefon)."""
    return get_settings()["updated_at"]


def replace_all_facts(enabled: bool, default_enabled: bool, facts: list, updated_at: int):
    """Nadpisuje CAŁOŚĆ lokalnych ustawień ciekawostek naraz - wołane
    WYŁĄCZNIE przez appwrite_client, gdy wersja z telefonu jest nowsza niż
    lokalna (patrz get_updated_at)."""
    shared_settings.replace_all_fun_facts(enabled, default_enabled, facts, updated_at)


def get_random_fact(child_id: str = None):
    """Losowa ciekawostka do pokazania na ekranie blokady DANEGO dziecka
    (globalne + przypisane wyłącznie jemu), albo None jeśli funkcja jest
    wyłączona lub pula jest pusta."""
    facts = get_all_active_facts(child_id)
    if not facts:
        return None
    return random.choice(facts)
