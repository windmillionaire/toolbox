"""Curated starter language profiles, Barcelona trip decks, drills, and placement checks."""

from __future__ import annotations

from datetime import date
from typing import Any


def _next_july_iso() -> str:
    today = date.today()
    year = today.year if today.month < 7 else today.year + 1
    return f"{year}-07-01"


PRESET_CATALOG: dict[str, dict[str, Any]] = {
    "barcelona_from_mx": {
        "key": "barcelona_from_mx",
        "title": "Barcelona Trip (from CA Mexican Spanish)",
        "tagline": "Keep natural Mexican Spanish; train your Spain ear, tapas/transit fluency, and survival Catalan signs.",
        "profile": {
            "name": "Spanish — Barcelona Trip",
            "target_lang": "es",
            "spoken_dialect": "es-MX",
            "listening_dialect": "es-ES",
            "secondary_lang": "ca",
            "cefr_level": "A2",
            "goal_title": "Barcelona Trip",
            "goal_date": _next_july_iso(),
            "interests": [
                "Barcelona food & tapas",
                "Gràcia & El Born neighborhood walks",
                "Markets, bakeries & cafés",
                "Day trips (Girona, Montserrat, Costa Brava)",
            ],
            "notes": (
                "Remedial California Mexican Spanish background. Keep natural Mexican/neutral pronunciation "
                "(seseo & ustedes are completely fine in Barcelona — do NOT force Castilian distinción). "
                "Focus on crisp vowels, single-tap r vs rolled rr, real-speed Spain listening comprehension "
                "(vosotros recognition + Spain vocab swaps), and survival Catalan signs/greetings."
            ),
            "daily_new_limit": 12,
        },
        "youtube_queries": [
            {"topic": "Food & Tapas", "query": "como pedir tapas en Barcelona vlog español", "region": "ES", "lang": "es"},
            {"topic": "Neighborhoods", "query": "paseo por Barcelona Gracia El Born español", "region": "ES", "lang": "es"},
            {"topic": "Comprehensible Input (Spain)", "query": "Spanish comprehensible input Spain intermediate Barcelona", "region": "ES", "lang": "es"},
            {"topic": "Transit & Everyday", "query": "consejos metro tren Barcelona en español", "region": "ES", "lang": "es"},
        ],
    },
    "spanish_general": {
        "key": "spanish_general",
        "title": "Everyday Conversational Spanish",
        "tagline": "Build smooth everyday Latin American Spanish speaking confidence and listening speed.",
        "profile": {
            "name": "Everyday Spanish",
            "target_lang": "es",
            "spoken_dialect": "es-MX",
            "listening_dialect": "es-MX",
            "secondary_lang": "",
            "cefr_level": "A2",
            "goal_title": "Conversational Fluency",
            "goal_date": "",
            "interests": ["food & cooking", "travel vlogs", "everyday conversation"],
            "notes": "Focus on clear vowels, natural phrasing, and comfortable real-time conversation.",
            "daily_new_limit": 12,
        },
        "youtube_queries": [
            {"topic": "Everyday Conversation", "query": "comprehensible input spanish intermediate mexico", "region": "MX", "lang": "es"},
            {"topic": "Food & Culture", "query": "comida callejera Mexico vlog español", "region": "MX", "lang": "es"},
        ],
    },
    "french_travel": {
        "key": "french_travel",
        "title": "French for Travel",
        "tagline": "Natural Parisian café/transit phrasing, liaison & nasal-vowel coaching, and authentic French vlogs.",
        "profile": {
            "name": "French — Travel",
            "target_lang": "fr",
            "spoken_dialect": "fr-FR",
            "listening_dialect": "fr-FR",
            "secondary_lang": "",
            "cefr_level": "A2",
            "goal_title": "France Trip",
            "goal_date": "",
            "interests": ["boulangeries & bistros", "Paris neighborhoods", "everyday French"],
            "notes": "Focus on French u vs ou, nasal vowels, polite openings (Bonjour / Excusez-moi), and listening to casual contractions.",
            "daily_new_limit": 10,
        },
        "youtube_queries": [
            {"topic": "Everyday French", "query": "french comprehensible input intermediate paris vlog", "region": "FR", "lang": "fr"},
        ],
    },
    "japanese_travel": {
        "key": "japanese_travel",
        "title": "Japanese for Travel",
        "tagline": "Polite everyday dining, transit, convenience stores, and pitch-accent / vowel-length awareness.",
        "profile": {
            "name": "Japanese — Travel",
            "target_lang": "ja",
            "spoken_dialect": "ja-JP",
            "listening_dialect": "ja-JP",
            "secondary_lang": "",
            "cefr_level": "A1",
            "goal_title": "Japan Trip",
            "goal_date": "",
            "interests": ["Tokyo food & izakaya", "trains & neighborhoods", "daily life"],
            "notes": "Focus on crisp vowel length (obasan vs obaasan), natural polite endings (-masu/-desu), and listening to station/shop phrases.",
            "daily_new_limit": 10,
        },
        "youtube_queries": [
            {"topic": "Japan Everyday", "query": "comprehensible japanese beginner travel tokyo", "region": "JP", "lang": "ja"},
        ],
    },
}


BARCELONA_STARTER_CARDS: list[dict[str, Any]] = [
    # ── Deck 1: Ordering & Tapas ──
    {
        "deck": "Ordering & Tapas",
        "card_type": "speak",
        "front": "Ask for an iced coffee to go at a Barcelona café (local phrasing)",
        "back": "¿Me pones un café con hielo para llevar, por favor?",
        "example": "Bon dia! ¿Me pones un café con hielo para llevar, por favor?",
        "notes": "In Spain, '¿Me pones...?' is the friendly, everyday way to order (instead of '¿Me das...?'). 'Un café con hielo' comes as espresso + a glass of ice.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Ordering & Tapas",
        "card_type": "speak",
        "front": "Order a draft beer and patatas bravas to share",
        "back": "Una caña y unas patatas bravas para compartir, por favor.",
        "example": "Para empezar, una caña y unas patatas bravas para compartir.",
        "notes": "A 'caña' is a small cold draft beer (~200ml) — the default order at tapas bars. Notice 'patatas' (Spain) vs 'papas' (Mexico).",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Ordering & Tapas",
        "card_type": "speak",
        "front": "Ask the server what tapas they recommend today",
        "back": "¿Qué nos recomiendas de tapas hoy?",
        "example": "Es nuestra primera vez aquí — ¿qué nos recomiendas de tapas hoy?",
        "notes": "Using 'tú' ('recomiendas') with waiters in casual Barcelona bars is completely normal and friendly.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Ordering & Tapas",
        "card_type": "speak",
        "front": "Ask for a table for two on the patio",
        "back": "¿Tienen mesa para dos en la terraza?",
        "example": "Buenas tardes, ¿tienen mesa para dos en la terraza?",
        "notes": "Using '¿Tienen...?' (Latin American ustedes) is 100% natural and understood in Barcelona; locals say '¿Tenéis...?'.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Ordering & Tapas",
        "card_type": "recall",
        "front": "Ask for the check politely in Spain",
        "back": "Cuando puedas, ¿nos traes la cuenta, por favor?",
        "example": "Disculpa, cuando puedas, ¿nos traes la cuenta?",
        "notes": "'Cuando puedas' softens the request nicely in busy restaurants. In Catalan menus/bars you'll also see 'El compte'.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Ordering & Tapas",
        "card_type": "cloze",
        "front": "Complete: «¿Este plato ___ marisco o frutos secos?» (Does this dish contain shellfish or nuts?)",
        "back": "lleva — «¿Este plato lleva marisco o frutos secos?»",
        "example": "Perdona, ¿la salsa lleva frutos secos?",
        "notes": "In Spain, 'llevar' is the standard verb for ingredients in a dish ('¿Qué lleva?' = What's in it?).",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Ordering & Tapas",
        "card_type": "speak",
        "front": "Say everything was delicious and ask if you can pay by card",
        "back": "Todo estaba buenísimo. ¿Se puede pagar con tarjeta?",
        "example": "Todo estaba buenísimo, gracias. ¿Se puede pagar con tarjeta?",
        "notes": "Watch the crisp Spanish vowels in 'buenísimo' (bwe-NEE-see-mo) — avoid letting final '-o' glide into English 'oh-w'.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Ordering & Tapas",
        "card_type": "recall",
        "front": "Ask for tap water vs. sparkling water",
        "back": "Agua del grifo / Agua con gas",
        "example": "¿Me puedes traer una jarra de agua del grifo, por favor?",
        "notes": "Spanish restaurants are legally required to offer free tap water ('agua del grifo'). In Catalan: 'aigua amb gas / sense gas'.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Ordering & Tapas",
        "card_type": "recall",
        "front": "What does 'el menú del día' mean at lunch?",
        "back": "Fixed-price weekday lunch (starter, main, drink, bread, dessert/coffee)",
        "example": "¿Todavía tienen menú del día?",
        "notes": "Usually served ~13:30–16:00 and one of the best food deals in Barcelona.",
        "voice_dialect": "es-ES",
    },
    # ── Deck 2: Transit & Everyday ──
    {
        "deck": "Transit & Everyday",
        "card_type": "speak",
        "front": "Ask someone politely to repeat a bit more slowly",
        "back": "Perdona, ¿me lo puedes repetir un poco más despacio?",
        "example": "Perdona, estoy practicando español — ¿me lo puedes repetir más despacio?",
        "notes": "Your #1 anti-freeze lifeline! Notice single-tap 'r' in 'perdona' and 'repetir' (initial 'r' in 'repetir' is rolled).",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Transit & Everyday",
        "card_type": "speak",
        "front": "Check in at a hotel with a reservation under your name",
        "back": "Hola, tenemos una reserva para hoy a nombre de...",
        "example": "Buenas tardes, tenemos una reserva para tres noches a nombre de García.",
        "notes": "Clean, crisp delivery: 're-SER-va' (stress on second syllable, single-tap r on the second r).",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Transit & Everyday",
        "card_type": "speak",
        "front": "Ask which metro exit leads toward Passeig de Gràcia",
        "back": "Disculpa, ¿cuál es la salida hacia Passeig de Gràcia?",
        "example": "Perdona, ¿sabes cuál es la salida hacia Passeig de Gràcia?",
        "notes": "On metro signs, 'Salida' appears in Catalan as 'Sortida'.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Transit & Everyday",
        "card_type": "recall",
        "front": "Ask where to buy a 10-ride T-Casual metro pass",
        "back": "¿Dónde puedo comprar una tarjeta T-Casual?",
        "example": "¿La T-Casual sirve también para el autobús y el tren al aeropuerto?",
        "notes": "T-Casual covers 10 metro/bus rides in Zone 1 (note: T-Casual works on the R2 Nord airport train, not the L9 Sud airport metro).",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Transit & Everyday",
        "card_type": "cloze",
        "front": "Complete: «¿Cuánto ___ el tren desde Sants hasta Girona?» (How long does the train take?)",
        "back": "tarda — «¿Cuánto tarda el tren desde Sants hasta Girona?»",
        "example": "¿Cuánto tarda en llegar el próximo tren?",
        "notes": "'Tardar' is the everyday verb for how long something takes.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Transit & Everyday",
        "card_type": "speak",
        "front": "Ask if you can leave your luggage before check-in",
        "back": "¿Podríamos dejar las maletas aquí hasta la hora del check-in?",
        "example": "Llegamos un poco temprano — ¿podríamos dejar las maletas aquí?",
        "notes": "Conditional '¿Podríamos...?' sounds warm and polite everywhere in the Spanish-speaking world.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Transit & Everyday",
        "card_type": "recall",
        "front": "Ask what time a shop or museum closes",
        "back": "¿A qué hora cierran hoy?",
        "example": "Perdona, ¿a qué hora cierran la tienda hoy?",
        "notes": "Remember many small Barcelona shops close for midday break (~14:00–17:00) and stay open later in the evening.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Transit & Everyday",
        "card_type": "speak",
        "front": "Politely fix a wrong item in your order",
        "back": "Perdona, creo que pedimos el agua sin gas, no con gas.",
        "example": "Disculpa, creo que hubo un pequeño error — pedimos las bravas sin picante.",
        "notes": "'Creo que pedimos...' keeps the tone friendly and non-confrontational.",
        "voice_dialect": "es-MX",
    },
    # ── Deck 3: Spain Ear & Vocab Swaps (Mexico -> Spain) ──
    {
        "deck": "Spain Ear & Vocab Swaps",
        "card_type": "listen",
        "front": "Spain waiter asks: «¿Qué vais a tomar?» (vosotros listening)",
        "back": "What are you all going to have? (Mexican equiv: ¿Qué van a tomar?)",
        "example": "Buenas, ¿qué vais a tomar de beber?",
        "notes": "You don't have to conjugate vosotros yourself — just recognize '-áis / -éis / -ís' as 'you all' when locals talk to your group!",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Spain Ear & Vocab Swaps",
        "card_type": "listen",
        "front": "Spain host asks: «¿Habéis reservado?»",
        "back": "Have you all made a reservation? (Mexican equiv: ¿Hicieron reservación?)",
        "example": "Hola, buenas noches, ¿habéis reservado?",
        "notes": "Spain uses present perfect ('habéis reservado', 'hemos llegado') for recent/same-day past actions where Mexico uses preterite.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Spain Ear & Vocab Swaps",
        "card_type": "recall",
        "front": "Mexico 'jugo de naranja' → Spain equivalent?",
        "back": "zumo de naranja",
        "example": "Un zumo de naranja natural, por favor.",
        "notes": "Hear the Castilian 'z' (/θ/) on 'zumo' — totally fine if you pronounce it with /s/ or say 'zumo'.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Spain Ear & Vocab Swaps",
        "card_type": "recall",
        "front": "Mexico 'mesero / boleto / carro / papas' → Spain equivalents?",
        "back": "camarero · billete · coche · patatas",
        "example": "El camarero trajo las patatas; compramos el billete de tren.",
        "notes": "These four swaps come up constantly on signs, menus, and audio announcements in Spain.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Spain Ear & Vocab Swaps",
        "card_type": "listen",
        "front": "Local gives directions: «Coges la línea 3 hasta Diagonal y luego bajas.»",
        "back": "Take Line 3 to Diagonal and then get off. (In Spain, 'coger' simply means 'to take/catch'!)",
        "example": "Puedes coger el metro o un taxi desde aquí.",
        "notes": "Classic California/Mexico double-take! In Spain 'coger' is 100% neutral everyday speech for taking transit, picking up objects, or answering the phone.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Spain Ear & Vocab Swaps",
        "card_type": "listen",
        "front": "Spain cashier says: «Vale, perfecto — venga, ¡hasta luego!»",
        "back": "Okay, great — alright then, see you later!",
        "notes": "'Vale' (= okay/got it, Mexican 'órale/está bien') and 'venga' (= alright/let's go/bye) are the two highest-frequency words you'll hear in Spain.",
        "example": "—¿Con tarjeta? —Sí, por favor. —Vale, acerca aquí.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Spain Ear & Vocab Swaps",
        "card_type": "recall",
        "front": "Restaurant signs say 'Aseos' or 'Servicios' — what are they?",
        "back": "Restrooms / bathrooms (Mexican: baños)",
        "example": "Perdona, ¿dónde están los aseos?",
        "notes": "You'll see 'Aseos' or 'Servicios' (or Catalan 'Lavabos') on almost every café and restaurant sign.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Spain Ear & Vocab Swaps",
        "card_type": "listen",
        "front": "Shop clerk asks: «¿Queréis bolsa o así está bien?»",
        "back": "Do you all want a bag, or is it fine like this?",
        "example": "—¿Queréis bolsa? —No, así está bien, gracias.",
        "notes": "Super common at bakeries, supermarkets, and shops (bags cost a few cents in Spain).",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Spain Ear & Vocab Swaps",
        "card_type": "recall",
        "front": "Mexico 'hacer fila / lentes / celular' → Spain equivalents?",
        "back": "hacer cola · gafas · móvil",
        "example": "Hay que hacer cola aquí; me dejé las gafas y el móvil.",
        "notes": "Useful for museum lines ('la cola'), sunglasses ('gafas de sol'), and phone/SIM shops ('móvil').",
        "voice_dialect": "es-ES",
    },
    # ── Deck 4: Catalan Signs & Greetings (Barcelona Survival) ──
    {
        "deck": "Catalan Signs & Greetings",
        "card_type": "speak",
        "front": "Warm Barcelona morning greeting (Catalan)",
        "back": "Bon dia!",
        "example": "Bon dia! ¿Me pones un cortado, por favor?",
        "notes": "Opening with 'Bon dia!' (morning) or 'Bona tarda!' (afternoon) before switching to Spanish always earns smiles in Barcelona.",
        "voice_dialect": "ca",
    },
    {
        "deck": "Catalan Signs & Greetings",
        "card_type": "speak",
        "front": "Thank you very much & Please (Catalan)",
        "back": "Moltes gràcies · Si us plau",
        "example": "Moltes gràcies, adéu!",
        "notes": "'Si us plau' sounds roughly like 'syoos plow'; 'Moltes gràcies' like 'MOHL-tuhs GRAH-syuhs'.",
        "voice_dialect": "ca",
    },
    {
        "deck": "Catalan Signs & Greetings",
        "card_type": "sign",
        "front": "SIGN: SORTIDA",
        "back": "Exit (Spanish: Salida)",
        "example": "Sortida → Passeig de Gràcia",
        "notes": "Every metro station, museum, and train platform in Barcelona marks exits with 'Sortida'.",
        "voice_dialect": "ca",
    },
    {
        "deck": "Catalan Signs & Greetings",
        "card_type": "sign",
        "front": "SIGN: OBERT / TANCAT",
        "back": "Open / Closed (Spanish: Abierto / Cerrado)",
        "example": "Sign on a bakery door: Obert de 8h a 20h",
        "notes": "Saves you from pushing locked shop doors during afternoon break!",
        "voice_dialect": "ca",
    },
    {
        "deck": "Catalan Signs & Greetings",
        "card_type": "sign",
        "front": "SIGN: FORN DE PA · MERCAT",
        "back": "Bakery (bread oven) · Market",
        "example": "Forn de pa artesanal — Mercat de Santa Caterina",
        "notes": "Look for 'Forn de pa' on neighborhood corners for fresh croissants, ensaïmadas, and sandwiches.",
        "voice_dialect": "ca",
    },
    {
        "deck": "Catalan Signs & Greetings",
        "card_type": "sign",
        "front": "MENU: PA AMB TOMÀQUET",
        "back": "Toasted bread rubbed with ripe tomato, olive oil, and salt",
        "example": "Una ració de pa amb tomàquet i pernil ibèric.",
        "notes": "The iconic Catalan staple — appears on practically every Barcelona menu ('pernil' = ham/jamón).",
        "voice_dialect": "ca",
    },
    {
        "deck": "Catalan Signs & Greetings",
        "card_type": "sign",
        "front": "SIGN: CARRER (C/) · PLAÇA (Pl.) · RAMBLA",
        "back": "Street · Plaza/Square · Wide tree-lined promenade",
        "example": "Carrer de Verdi, Plaça del Sol (Gràcia)",
        "notes": "Street maps and addresses in Barcelona use 'C/' for Carrer and 'Pl.' for Plaça.",
        "voice_dialect": "ca",
    },
    {
        "deck": "Catalan Signs & Greetings",
        "card_type": "sign",
        "front": "SIGN: EMPÈNYER / ESTIRAR",
        "back": "Push / Pull (on doors)",
        "example": "Café glass door: Empènyer / Estirar",
        "notes": "One of the funniest daily micro-wins when walking around Barcelona.",
        "voice_dialect": "ca",
    },
    {
        "deck": "Catalan Signs & Greetings",
        "card_type": "speak",
        "front": "Excuse me & Goodbye (Catalan)",
        "back": "Perdó · Adéu!",
        "example": "Perdó! ... Moltes gràcies, adéu!",
        "notes": "'Adéu' (ah-DEH-oo) is universal when leaving shops, cafés, and elevators.",
        "voice_dialect": "ca",
    },
]


BARCELONA_STARTER_DRILLS: list[dict[str, Any]] = [
    {
        "title": "Bakery in Gràcia (Morning Order)",
        "category": "scenario",
        "difficulty": "A2",
        "prompt": (
            "You walk into a neighborhood 'forn de pa' in Gràcia at 9am. Open with a quick Catalan "
            "greeting ('Bon dia'), then ask in Spanish what's fresh out of the oven, order two pastries "
            "and an iced coffee to go, and say thanks."
        ),
        "target_phrase": "Bon dia! ¿Qué tienen recién hecho hoy? ¿Me pones dos croissants y un café con hielo para llevar, por favor? Moltes gràcies.",
        "focus_sounds": ["pure_vowels", "single_tap_r", "catalan_greeting"],
    },
    {
        "title": "Busy Tapas Bar in El Born",
        "category": "scenario",
        "difficulty": "A2-B1",
        "prompt": (
            "You arrive at a lively tapas bar without a reservation. Ask for a table for two on the "
            "terrace, ask what the server recommends, order two tapas to share plus a caña, and ask "
            "whether one dish contains shellfish."
        ),
        "target_phrase": "Buenas noches, ¿tienen mesa para dos en la terraza? ¿Qué nos recomiendas? Vamos a pedir unas bravas y pan con tomate para compartir, y una caña. Perdona, ¿este plato lleva marisco?",
        "focus_sounds": ["single_tap_r", "word_stress", "natural_spain_ordering"],
    },
    {
        "title": "Barcelona Sants Train Station",
        "category": "scenario",
        "difficulty": "A2-B1",
        "prompt": (
            "You're planning a day trip to Girona from Barcelona Sants. Ask the ticket desk what time "
            "the next fast train leaves, how long it takes, and buy two round-trip tickets."
        ),
        "target_phrase": "Hola, ¿a qué hora sale el próximo tren rápido a Girona y cuánto tarda? Queremos dos billetes de ida y vuelta, por favor.",
        "focus_sounds": ["rolled_rr", "pure_vowels", "spain_vocab"],
    },
    {
        "title": "Hotel Early Arrival",
        "category": "scenario",
        "difficulty": "A2",
        "prompt": (
            "You arrive at your hotel at 11am before check-in. Say you have a reservation for four "
            "nights, ask if you can store your suitcases, and ask for a local lunch recommendation nearby."
        ),
        "target_phrase": "Hola, tenemos una reserva para cuatro noches. Llegamos un poco temprano — ¿podríamos dejar las maletas aquí? Y por cierto, ¿nos recomiendan un buen sitio para comer por aquí cerca?",
        "focus_sounds": ["single_tap_r", "conditional_polite", "pure_vowels"],
    },
    {
        "title": "Minimal Pairs: Single-Tap R vs. Rolled RR & Vowels",
        "category": "minimal_pairs",
        "difficulty": "All Levels",
        "prompt": (
            "Read these pairs cleanly with crisp Spanish vowels (no English '-ow/-ey' glide) and a clear "
            "contrast between tapped 'r' and rolled 'rr': pero / perro · caro / carro · para / parra · hablo / habló."
        ),
        "target_phrase": "Pero, perro. Caro, carro. Para, parra. Hablo, habló.",
        "focus_sounds": ["single_tap_r", "rolled_rr", "word_stress", "pure_vowels"],
    },
    {
        "title": "Recovery & Small Talk (Zero-Freeze Drill)",
        "category": "scenario",
        "difficulty": "B1",
        "prompt": (
            "A local speaks rapidly in Spain Spanish and you only catch half of it. Politely ask them to "
            "repeat more slowly, explain you're visiting from California and practicing your Spanish, "
            "and ask how long they've lived in Barcelona."
        ),
        "target_phrase": "Perdona, ¿me lo puedes repetir un poco más despacio? Venimos de California y estoy practicando mi español. ¿Cuánto tiempo llevas viviendo en Barcelona?",
        "focus_sounds": ["natural_rhythm", "pure_vowels", "spain_idioms"],
    },
]


PLACEMENT_ITEMS: dict[str, list[dict[str, Any]]] = {
    "es": [
        {
            "id": "p1",
            "kind": "speak",
            "level": "A1-A2",
            "prompt": "Say out loud in Spanish: 'Hi, a table for two please — and an iced coffee to go.'",
            "target": "Hola, una mesa para dos por favor, y un café con hielo para llevar.",
        },
        {
            "id": "p2",
            "kind": "speak",
            "level": "A2",
            "prompt": "Say out loud in Spanish: 'Yesterday we walked around the neighborhood and ate really good tapas.'",
            "target": "Ayer caminamos por el barrio y comimos unas tapas buenísimas.",
        },
        {
            "id": "p3",
            "kind": "speak",
            "level": "B1",
            "prompt": "Say out loud in Spanish: 'Sorry, could you repeat that a little slower? We're looking for the metro exit.'",
            "target": "Perdona, ¿me lo podrías repetir un poco más despacio? Estamos buscando la salida del metro.",
        },
        {
            "id": "p4",
            "kind": "translate",
            "level": "A2-B1",
            "prompt": "A waiter in Barcelona says: «Buenas, ¿habéis reservado o queréis comer en la barra? ¿Qué vais a tomar?» — What did they just ask you?",
            "expected": "Whether you have a reservation or want to eat at the bar, and what you'd like to drink/have.",
        },
        {
            "id": "p5",
            "kind": "translate",
            "level": "B1",
            "prompt": "Translate naturally into Spanish: 'We got here a little early — could we leave our bags here until check-in?'",
            "expected": "Llegamos un poco temprano — ¿podríamos dejar las maletas aquí hasta el check-in?",
        },
    ],
    "default": [
        {
            "id": "p1",
            "kind": "translate",
            "level": "A1-A2",
            "prompt": "Introduce yourself briefly in your target language and say where you're visiting from.",
            "expected": "Basic greeting + origin.",
        },
        {
            "id": "p2",
            "kind": "translate",
            "level": "A2",
            "prompt": "Order a coffee and ask for the check politely in your target language.",
            "expected": "Polite café order + bill request.",
        },
        {
            "id": "p3",
            "kind": "translate",
            "level": "B1",
            "prompt": "Ask someone politely to repeat more slowly because you're still practicing.",
            "expected": "Polite clarification phrase.",
        },
    ],
}


def get_starter_cards(preset_key: str) -> list[dict[str, Any]]:
    if preset_key == "barcelona_from_mx":
        return [dict(c) for c in BARCELONA_STARTER_CARDS]
    if preset_key == "spanish_general":
        return [
            dict(c)
            for c in BARCELONA_STARTER_CARDS
            if c["deck"] in {"Ordering & Tapas", "Transit & Everyday"}
        ]
    if preset_key == "french_travel":
        return [
            {
                "deck": "Café & Boulangerie",
                "card_type": "speak",
                "front": "Greet warmly and order a croissant and a coffee to go",
                "back": "Bonjour ! Je voudrais un croissant et un café à emporter, s'il vous plaît.",
                "example": "Bonjour madame, je voudrais un croissant et un café à emporter, s'il vous plaît.",
                "notes": "Always open with 'Bonjour' in France before making any request.",
                "voice_dialect": "fr-FR",
            },
            {
                "deck": "Café & Boulangerie",
                "card_type": "speak",
                "front": "Ask for the check politely",
                "back": "L'addition, s'il vous plaît.",
                "example": "Excusez-moi, est-ce qu'on pourrait avoir l'addition, s'il vous plaît ?",
                "notes": "Keep the French 'u' rounded in 'excusez-moi'.",
                "voice_dialect": "fr-FR",
            },
            {
                "deck": "Transit & Everyday",
                "card_type": "speak",
                "front": "Ask someone to repeat more slowly",
                "back": "Pardon, vous pouvez répéter un peu plus lentement ?",
                "example": "Excusez-moi, vous pouvez répéter un peu plus lentement, s'il vous plaît ?",
                "notes": "Practice the nasal vowel in 'lentement'.",
                "voice_dialect": "fr-FR",
            },
        ]
    if preset_key == "japanese_travel":
        return [
            {
                "deck": "Dining & Shops",
                "card_type": "speak",
                "front": "Order an iced coffee to go politely",
                "back": "アイスコーヒーを一つ、テイクアウトでお願いします。(Aisu kōhī o hitotsu, teikuauto de onegaishimasu.)",
                "example": "すみません、アイスコーヒーを一つ、テイクアウトでお願いします。",
                "notes": "Hold the long vowels in kōhī clearly.",
                "voice_dialect": "ja-JP",
            },
            {
                "deck": "Dining & Shops",
                "card_type": "speak",
                "front": "Ask for the check at a restaurant",
                "back": "すみません、お会計お願いします。(Sumimasen, okaikei onegaishimasu.)",
                "example": "ごちそうさまでした！お会計お願いします。",
                "notes": "Clear, even rhythm across every syllable.",
                "voice_dialect": "ja-JP",
            },
        ]
    return []


def get_starter_drills(preset_key: str) -> list[dict[str, Any]]:
    if preset_key == "barcelona_from_mx":
        return [dict(d) for d in BARCELONA_STARTER_DRILLS]
    if preset_key == "spanish_general":
        return [dict(d) for d in BARCELONA_STARTER_DRILLS[:4]]
    return [
        {
            "title": "First Café Order",
            "category": "scenario",
            "difficulty": "A2",
            "prompt": "Greet the barista warmly, order a drink and a snack to go, and say thank you.",
            "target_phrase": "",
            "focus_sounds": ["clarity", "natural_rhythm"],
        }
    ]


def get_placement_items(target_lang: str) -> list[dict[str, Any]]:
    code = (target_lang or "es").strip().lower()[:2]
    return [dict(x) for x in PLACEMENT_ITEMS.get(code, PLACEMENT_ITEMS["default"])]
