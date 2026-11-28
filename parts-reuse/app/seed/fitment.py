"""Hand-seeded parts interchange table: everyday cars plus luxury and performance models.

Each entry is an *interchange group*: one physical part that fits every
vehicle listed in ``fits``. Many luxury models share engines and platforms
across brands (BMW B58 in the Toyota GR Supra, VW Group EA888 in the Audi Q5
and Porsche Macan, Toyota 2GR in Lexus models), which is where reuse saves
the most.

Group IDs are our own (IC-...), not OEM part numbers. Fitment and prices are
illustrative demo data assembled for the hackathon and must be verified
against an OEM catalog before real use.

Fields:
    id            interchange group id
    category      normalized part category used for search
    name          human readable name
    new_price     typical new OEM price in CAD (illustrative)
    fits          list of (make, model, first_year, last_year)
    requires      option/engine condition the employee must confirm, or None
    mechanical    wear part where donor mileage matters
    programming   needs coding after install
"""

_B58 = [("BMW", "3 Series", 2019, 2024), ("BMW", "5 Series", 2017, 2023), ("BMW", "X3", 2018, 2024),
        ("BMW", "X5", 2019, 2024), ("BMW", "Z4", 2019, 2024), ("Toyota", "GR Supra", 2020, 2024)]
_M274 = [("Mercedes-Benz", "C-Class", 2015, 2021), ("Mercedes-Benz", "E-Class", 2017, 2020),
         ("Mercedes-Benz", "GLC", 2016, 2022)]
_EA888 = [("Audi", "A4", 2017, 2024), ("Audi", "A5", 2018, 2024), ("Audi", "Q5", 2018, 2024),
          ("Porsche", "Macan", 2017, 2021)]
_2GR = [("Lexus", "RX", 2016, 2022), ("Lexus", "ES", 2019, 2024), ("Toyota", "Highlander", 2017, 2019)]
_INGENIUM = [("Land Rover", "Range Rover Velar", 2018, 2023), ("Land Rover", "Range Rover Evoque", 2020, 2024),
             ("Jaguar", "F-Pace", 2017, 2024), ("Land Rover", "Discovery Sport", 2020, 2024)]

FITMENT_GROUPS = [
    # --- Honda (10th gen Civic, 5th gen CR-V, shared 1.5L turbo) ---
    {"id": "IC-HON-15T-ALT", "category": "alternator", "name": "Alternator, 1.5L turbo",
     "new_price": 650, "mechanical": True, "requires": "1.5L turbo engine",
     "fits": [("Honda", "Civic", 2016, 2021), ("Honda", "CR-V", 2017, 2022), ("Honda", "Accord", 2018, 2022)]},
    {"id": "IC-HON-15T-STR", "category": "starter", "name": "Starter motor, 1.5L turbo",
     "new_price": 380, "mechanical": True, "requires": "1.5L turbo engine",
     "fits": [("Honda", "Civic", 2016, 2021), ("Honda", "CR-V", 2017, 2022), ("Honda", "Accord", 2018, 2022)]},
    {"id": "IC-HON-CIV10-HLL", "category": "headlight_left", "name": "Headlight, left (halogen)",
     "new_price": 420, "fits": [("Honda", "Civic", 2016, 2021)], "requires": "Halogen headlights (LX/EX/EX-T/Sport)"},
    {"id": "IC-HON-CIV10-HOOD", "category": "hood", "name": "Hood panel",
     "new_price": 540, "fits": [("Honda", "Civic", 2016, 2021)], "requires": None},
    {"id": "IC-HON-CIV10-FBC", "category": "front_bumper", "name": "Front bumper cover (pre-facelift)",
     "new_price": 390, "fits": [("Honda", "Civic", 2016, 2018)], "requires": None},
    {"id": "IC-HON-CRV5-TLL", "category": "tail_light_left", "name": "Tail light, left",
     "new_price": 360, "fits": [("Honda", "CR-V", 2017, 2022)], "requires": None},

    # --- Toyota (Camry / RAV4 share the 2.5L A25A) ---
    {"id": "IC-TOY-A25A-ALT", "category": "alternator", "name": "Alternator, 2.5L A25A",
     "new_price": 690, "mechanical": True, "requires": "2.5L 4-cylinder (non-hybrid)",
     "fits": [("Toyota", "Camry", 2018, 2024), ("Toyota", "RAV4", 2019, 2024)]},
    {"id": "IC-TOY-TNGA-ACC", "category": "ac_compressor", "name": "A/C compressor, 2.5L",
     "new_price": 980, "mechanical": True, "requires": "2.5L 4-cylinder (non-hybrid)",
     "fits": [("Toyota", "Camry", 2018, 2024), ("Toyota", "RAV4", 2019, 2024)]},
    {"id": "IC-TOY-TNGA-RAD", "category": "radiator", "name": "Radiator, 2.5L",
     "new_price": 340, "mechanical": True, "requires": "2.5L 4-cylinder (non-hybrid)",
     "fits": [("Toyota", "Camry", 2018, 2024), ("Toyota", "RAV4", 2019, 2024)]},
    {"id": "IC-TOY-RAV50-TLL", "category": "tail_light_left", "name": "Tail light, left",
     "new_price": 410, "fits": [("Toyota", "RAV4", 2019, 2024)], "requires": None},

    # --- Ford (13th gen F-150, 3.5L EcoBoost shared with Expedition) ---
    {"id": "IC-FRD-35EB-ALT", "category": "alternator", "name": "Alternator, 3.5L EcoBoost",
     "new_price": 610, "mechanical": True, "requires": "3.5L EcoBoost V6",
     "fits": [("Ford", "F-150", 2015, 2020), ("Ford", "Expedition", 2018, 2020)]},
    {"id": "IC-FRD-F15013-TG", "category": "tailgate", "name": "Tailgate shell",
     "new_price": 1400, "fits": [("Ford", "F-150", 2015, 2020)], "requires": "Without integrated tailgate step"},
    {"id": "IC-FRD-6X135-WHL18", "category": "wheel", "name": "18 in alloy wheel, 6x135",
     "new_price": 420, "fits": [("Ford", "F-150", 2015, 2020), ("Ford", "Expedition", 2018, 2020)], "requires": "18-inch wheels"},

    # --- Chevrolet / GMC 5.3L V8 trucks ---
    {"id": "IC-GM-K2-RAD", "category": "radiator", "name": "Radiator, 5.3L V8",
     "new_price": 380, "mechanical": True, "requires": "5.3L V8",
     "fits": [("Chevrolet", "Silverado 1500", 2014, 2018), ("GMC", "Sierra 1500", 2014, 2018)]},
    {"id": "IC-GM-K2-MIRR", "category": "mirror_right", "name": "Side mirror, right, power",
     "new_price": 490, "fits": [("Chevrolet", "Silverado 1500", 2014, 2018)], "requires": None},

    # --- Nissan, Hyundai/Kia, Mazda, Jeep ---
    {"id": "IC-NIS-ROG32-CVT", "category": "transmission", "name": "CVT transmission",
     "new_price": 3200, "mechanical": True, "requires": "Drivetrain must match (FWD vs AWD)",
     "fits": [("Nissan", "Rogue", 2014, 2020)]},
    {"id": "IC-HYU-ELAD-HLL", "category": "headlight_left", "name": "Headlight, left (pre-facelift)",
     "new_price": 450, "fits": [("Hyundai", "Elantra", 2017, 2018)], "requires": "Halogen projector headlights"},
    {"id": "IC-HYU-NU20-STR", "category": "starter", "name": "Starter motor, 2.0L Nu",
     "new_price": 340, "mechanical": True, "requires": "2.0L MPI engine",
     "fits": [("Hyundai", "Elantra", 2017, 2020), ("Kia", "Forte", 2019, 2021)]},
    {"id": "IC-MAZ-SKY25-ALT", "category": "alternator", "name": "Alternator, Skyactiv-G 2.5",
     "new_price": 540, "mechanical": True, "requires": "2.5L Skyactiv-G (non-turbo)",
     "fits": [("Mazda", "Mazda3", 2014, 2018), ("Mazda", "CX-5", 2016, 2021), ("Mazda", "Mazda6", 2014, 2021)]},
    {"id": "IC-MAZ-BM-DOORFR", "category": "door_front_right", "name": "Front door shell, right",
     "new_price": 980, "fits": [("Mazda", "Mazda3", 2014, 2018)], "requires": None},
    {"id": "IC-JEP-JL-DOORFL", "category": "door_front_left", "name": "Front door, left",
     "new_price": 1600, "fits": [("Jeep", "Wrangler", 2018, 2024), ("Jeep", "Gladiator", 2020, 2024)], "requires": None},

    # --- BMW B58 3.0L turbo inline-6 (shared with Toyota GR Supra) ---
    {"id": "IC-BMW-B58-ALT", "category": "alternator", "name": "Alternator, 3.0L B58",
     "new_price": 1450, "mechanical": True, "requires": "3.0L B58 turbo inline-6", "fits": _B58},
    {"id": "IC-BMW-B58-WP", "category": "water_pump", "name": "Electric water pump, 3.0L B58",
     "new_price": 1650, "mechanical": True, "requires": "3.0L B58 turbo inline-6", "fits": _B58},
    {"id": "IC-BMW-B58-TURBO", "category": "turbocharger", "name": "Turbocharger, 3.0L B58",
     "new_price": 4200, "mechanical": True, "requires": "3.0L B58 turbo inline-6", "fits": _B58},
    {"id": "IC-BMW-B58-DME", "category": "engine_computer", "name": "Engine computer (DME), 3.0L B58",
     "new_price": 2600, "programming": True, "requires": "3.0L B58 turbo inline-6", "fits": _B58},
    {"id": "IC-BMW-ZF8-TRANS", "category": "transmission", "name": "ZF 8-speed automatic transmission",
     "new_price": 7800, "mechanical": True, "requires": "3.0L B58 and matching drivetrain (xDrive vs RWD)",
     "fits": [("BMW", "3 Series", 2019, 2024), ("BMW", "5 Series", 2017, 2023), ("BMW", "X3", 2018, 2024),
              ("BMW", "X5", 2019, 2024)]},
    {"id": "IC-BMW-G05-HLL", "category": "headlight_left", "name": "Headlight, left, LED (non-Laserlight)",
     "new_price": 2900, "fits": [("BMW", "X5", 2019, 2023)], "requires": "LED headlights, not Laserlight"},
    {"id": "IC-BMW-G05-MIRL", "category": "mirror_left", "name": "Side mirror, left, with surround camera",
     "new_price": 1650, "fits": [("BMW", "X5", 2019, 2023)], "requires": "Surround view camera equipped"},
    {"id": "IC-BMW-G05-AIRSPR", "category": "air_suspension", "name": "Rear air spring",
     "new_price": 1100, "mechanical": True, "requires": "Two-axle air suspension",
     "fits": [("BMW", "X5", 2019, 2024), ("BMW", "X7", 2019, 2024)]},
    {"id": "IC-BMW-G20-HOOD", "category": "hood", "name": "Hood panel, aluminum",
     "new_price": 1300, "fits": [("BMW", "3 Series", 2019, 2022)], "requires": None},
    {"id": "IC-BMW-G30-TLL", "category": "tail_light_left", "name": "Tail light, left",
     "new_price": 900, "fits": [("BMW", "5 Series", 2017, 2020)], "requires": None},

    # --- Mercedes-Benz M274 2.0L turbo ---
    {"id": "IC-MB-M274-ALT", "category": "alternator", "name": "Alternator, 2.0L M274",
     "new_price": 1100, "mechanical": True, "requires": "2.0L M274 turbo 4-cyl", "fits": _M274},
    {"id": "IC-MB-M274-WP", "category": "water_pump", "name": "Water pump, 2.0L M274",
     "new_price": 780, "mechanical": True, "requires": "2.0L M274 turbo 4-cyl", "fits": _M274},
    {"id": "IC-MB-W205-HLL", "category": "headlight_left", "name": "Headlight, left, LED High Performance",
     "new_price": 2400, "fits": [("Mercedes-Benz", "C-Class", 2015, 2018)], "requires": "LED High Performance, not Multibeam"},
    {"id": "IC-MB-W213-HLL", "category": "headlight_left", "name": "Headlight, left, Multibeam LED",
     "new_price": 3600, "fits": [("Mercedes-Benz", "E-Class", 2017, 2020)], "requires": "Multibeam LED headlights"},
    {"id": "IC-MB-W205-MIRR", "category": "mirror_right", "name": "Side mirror, right, power fold with blind spot",
     "new_price": 1250, "fits": [("Mercedes-Benz", "C-Class", 2015, 2021)], "requires": "Power fold and blind spot assist"},
    {"id": "IC-MB-X253-TLL", "category": "tail_light_left", "name": "Tail light, left",
     "new_price": 860, "fits": [("Mercedes-Benz", "GLC", 2016, 2019)], "requires": None},
    {"id": "IC-MB-X253-AIRSTR", "category": "air_suspension", "name": "Front air strut, left (Air Body Control)",
     "new_price": 2600, "mechanical": True, "fits": [("Mercedes-Benz", "GLC", 2016, 2022)], "requires": "Air Body Control equipped"},
    {"id": "IC-MB-W205-HU", "category": "head_unit", "name": "COMAND head unit",
     "new_price": 3200, "programming": True, "fits": [("Mercedes-Benz", "C-Class", 2015, 2018)], "requires": "COMAND Online option"},

    # --- VW Group: Audi and Porsche ---
    {"id": "IC-VAG-EA888-ALT", "category": "alternator", "name": "Alternator, 2.0L TFSI EA888",
     "new_price": 980, "mechanical": True, "requires": "2.0L TFSI turbo 4-cyl", "fits": _EA888},
    {"id": "IC-VAG-EA888-WP", "category": "water_pump", "name": "Water pump and thermostat module, 2.0L TFSI",
     "new_price": 620, "mechanical": True, "requires": "2.0L TFSI turbo 4-cyl", "fits": _EA888},
    {"id": "IC-VAG-MLBEVO-ACC", "category": "ac_compressor", "name": "A/C compressor, 3.0L V6 turbo",
     "new_price": 1900, "mechanical": True, "requires": "3.0L V6 turbo",
     "fits": [("Audi", "Q7", 2017, 2024), ("Audi", "Q8", 2019, 2024), ("Porsche", "Cayenne", 2019, 2023)]},
    {"id": "IC-AUD-4M-HLL", "category": "headlight_left", "name": "Headlight, left, LED (non-Matrix)",
     "new_price": 2700, "fits": [("Audi", "Q7", 2017, 2019)], "requires": "LED headlights, not Matrix LED"},
    {"id": "IC-AUD-4M-TLL", "category": "tail_light_left", "name": "Tail light, left",
     "new_price": 1100, "fits": [("Audi", "Q7", 2017, 2019)], "requires": None},
    {"id": "IC-AUD-B9-HOOD", "category": "hood", "name": "Hood panel",
     "new_price": 1400, "fits": [("Audi", "A4", 2017, 2019)], "requires": None},
    {"id": "IC-POR-95B-HLL", "category": "headlight_left", "name": "Headlight, left, LED (non-PDLS Plus)",
     "new_price": 3100, "fits": [("Porsche", "Macan", 2015, 2018)], "requires": "LED headlights, not PDLS Plus"},
    {"id": "IC-POR-95B-WHL21", "category": "wheel", "name": "21 in alloy wheel, front",
     "new_price": 1900, "fits": [("Porsche", "Macan", 2015, 2021)], "requires": "21-inch wheel package"},
    {"id": "IC-POR-991-MIRL", "category": "mirror_left", "name": "Side mirror, left, power fold",
     "new_price": 2200, "fits": [("Porsche", "911", 2012, 2019)], "requires": "Power fold mirrors"},

    # --- Lexus / Toyota 2GR 3.5L V6 ---
    {"id": "IC-LEX-2GR-ALT", "category": "alternator", "name": "Alternator, 3.5L V6 2GR",
     "new_price": 890, "mechanical": True, "requires": "3.5L V6 (non-hybrid)", "fits": _2GR},
    {"id": "IC-LEX-AL20-HLL", "category": "headlight_left", "name": "Headlight, left, triple-beam LED",
     "new_price": 2600, "fits": [("Lexus", "RX", 2016, 2019)], "requires": "Triple-beam LED headlights"},
    {"id": "IC-LEX-AL20-TLL", "category": "tail_light_left", "name": "Tail light, left",
     "new_price": 780, "fits": [("Lexus", "RX", 2016, 2019)], "requires": None},

    # --- Jaguar Land Rover ---
    {"id": "IC-JLR-L494-AIRSTR", "category": "air_suspension", "name": "Front air strut, left",
     "new_price": 2800, "mechanical": True, "requires": "Air suspension, non-SVR",
     "fits": [("Land Rover", "Range Rover Sport", 2014, 2022), ("Land Rover", "Range Rover", 2013, 2021)]},
    {"id": "IC-JLR-L494-TLL", "category": "tail_light_left", "name": "Tail light, left (facelift)",
     "new_price": 1200, "fits": [("Land Rover", "Range Rover Sport", 2018, 2022)], "requires": None},
    {"id": "IC-JLR-L560-HLL", "category": "headlight_left", "name": "Headlight, left, Premium LED",
     "new_price": 3400, "fits": [("Land Rover", "Range Rover Velar", 2018, 2023)], "requires": "Premium LED, not Pixel or Matrix"},
    {"id": "IC-JLR-ING-ALT", "category": "alternator", "name": "Alternator, 2.0L Ingenium",
     "new_price": 1050, "mechanical": True, "requires": "2.0L Ingenium turbo 4-cyl", "fits": _INGENIUM},

    # --- Cadillac / GM 6.2L ---
    {"id": "IC-GM-L86-RAD", "category": "radiator", "name": "Radiator, 6.2L V8",
     "new_price": 650, "mechanical": True, "requires": "6.2L V8",
     "fits": [("Cadillac", "Escalade", 2015, 2020), ("GMC", "Yukon", 2015, 2020), ("Chevrolet", "Tahoe", 2015, 2020)]},
    {"id": "IC-CAD-K2XL-HLL", "category": "headlight_left", "name": "Headlight, left, LED",
     "new_price": 3300, "fits": [("Cadillac", "Escalade", 2015, 2020)], "requires": None},

    # --- Italian (usually ordered from Italy; little reuse stock) ---
    {"id": "IC-MAS-M157-HLL", "category": "headlight_left", "name": "Headlight, left, bi-xenon",
     "new_price": 3800, "fits": [("Maserati", "Ghibli", 2014, 2017)], "requires": "Bi-xenon headlights"},
    {"id": "IC-ALF-952-HLL", "category": "headlight_left", "name": "Headlight, left, bi-xenon",
     "new_price": 2700, "fits": [("Alfa Romeo", "Giulia", 2017, 2022)], "requires": "Bi-xenon headlights"},
]

CATEGORIES = sorted({g["category"] for g in FITMENT_GROUPS})
