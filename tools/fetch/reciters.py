"""The reciters whose recitations belong in the library, and name matching.
Used by the downloader (fetch_media.py) and the TikTok clip maker."""
import re

_AR_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")


def norm(text):
    """Lower-case, Arabic letter forms unified, diacritics and punctuation removed."""
    import unicodedata
    t = "".join(c for c in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(c))
    t = _AR_DIACRITICS.sub("", t.lower())
    t = (t.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ٱ", "ا")
          .replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي"))
    t = t.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))
    t = re.sub(r"[^\w\s-]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


_SAME = {"ahmad": "ahmed", "mohamed": "muhamad", "mohamad": "muhamad", "muhamed": "muhamad", "yusef": "yusuf",
         "yosef": "yusuf", "yaser": "yasir", "naser": "nasir", "khaled": "khalid", "saleh": "salih"}


def _loose(w):
    """Spelling-proof form of a Latin word: Jummah / Jumah / Juma / Jum'ah → juma,
    Mayman / Maiman → mayman, Abdulrahman / Abdurrahman → abdurahman."""
    if not re.fullmatch(r"[a-z0-9']+", w):
        return w
    w = w.replace("'", "")
    w = re.sub(r"(.)\1+", r"\1", w)          # doubled letters
    w = w.replace("ee", "i").replace("oo", "u").replace("ou", "u")
    w = re.sub(r"(?<=[a-z])h$", "", w)        # a trailing h
    w = w.replace("abdul", "abdu").replace("abdur", "abdu").replace("abdel", "abdu")
    w = w.replace("ai", "ay").replace("ei", "ay")
    return _SAME.get(w, w)


def names_match(text, variants):
    """True if every word of any name variant appears in the text (al-/ال optional,
    small spelling differences in English names ignored)."""
    words = set()
    text = re.sub(r"['\u2019\u02bc`]s\b", "", text or "", flags=re.I)   # Al-Turki's → Al-Turki
    text = re.sub(r"['\u2019\u02bc`]", "", text)             # Jum'ah → Jumah
    for w in norm(text).replace("-", " ").split():
        for x in (w,) + tuple(w[len(p):] for p in ("ال", "al", "el") if w.startswith(p) and len(w) > len(p) + 2):
            words.add(x)
            words.add(_loose(x))
    for v in variants:
        v = re.sub(r"['\u2019\u02bc`]", "", v)
        need = [w[2:] if w.startswith("ال") and len(w) > 4 else w for w in norm(v).replace("-", " ").split()]
        need = [_loose(w) for w in need if w not in ("al", "el", "sheikh", "shaykh", "الشيخ", "القارئ")]
        if need and all(w in words or any(x.endswith(w) for x in words) for w in need):
            return True
    return False


# Reciters whose recitations belong in the library: your list plus the well-known imams and qurra.
# Each entry: canonical name, then other spellings. This list is only for recognising names.
# Who is ALLOWED is decided by allowed_reciters(): the first ON_LIST entries (Abul's Discord
# list) plus everyone who was on the player before the downloads.
ON_LIST = 21
RECITERS = [
    ["Izz al-Din al-Awami", "Izzuddin Al Awami", "Izz al din al awami", "عز الدين العوامي", "العوامي"],
    ["Anas Al-Mayman", "Anas al Mayman", "Anas Almiman", "Anas Al Miman", "انس الميمان", "أنس الميمان"],
    ["Mahmoud Jamal", "محمود جمال"],
    ["Saud Al-Jummah", "Saud al Jummah", "Saud Al Juma", "سعود الجمعة", "سعود الجمعه"],
    ["Mukhtar Al-Hajj", "Mukhtar Al Hajj", "مختار الحاج"],
    ["Musa Abuzaghleh", "Musa Abu Zaghleh", "Moosa Abuzaghleh", "موسى ابو زغلة"],
    ["Ahmed Al-Amin", "Ahmad al Amin", "Ahmed Al Amin", "احمد الامين", "أحمد الأمين"],
    ["Younes Aswelis", "Yunus Aswailis", "Younes Asweles", "Yunus Aswailes", "يونس اسويلص", "يونس سويلص"],
    ["Salman Al-Mutairi", "Salman Al Mutairi", "سلمان المطيري"],
    ["Abdullah Al-Qarafi", "Abdullah al Qarafi", "عبدالله القرافي", "عبد الله القرافي"],
    ["Faisal Al-Hajri", "Faisal al Hajri", "فيصل الهاجري"],
    ["Abdulrahman Al-Majed", "Abdurrahman al Majed", "Abdul Rahman Al Majed", "عبدالرحمن الماجد", "عبد الرحمن الماجد"],
    ["Wadee Al-Yamani", "Wadi Al Yamani", "Wadee Al Yamani", "وديع اليمني"],
    ["Abdulrazzaq Bokar", "Abdul Razzaq Bokar", "عبدالرزاق بوكر", "عبدالرزاق بوكار", "عبد الرزاق بوكار"],
    ["Ahmed Salih Rajab", "Ahmad Salih Rajab", "Ahmed Saleh Rajab", "Ahmed Saleh Rajeb", "احمد صالح رجب"],
    ["Abdullah Al-Maliki", "Abdullah Al Maliki", "عبدالله المالكي", "عبد الله المالكي"],
    ["Rizgar Al-Kurdi", "Rezgar Al Kurdi", "Rizgar Muhammad", "Rezgar Mahamad", "رزكار الكردي", "رزكار محمد", "رزگار محمد", "ڕزگار محمد"],
    ["Mohammed Mahmoud Al-Darouqi", "محمد محمود الدروقي", "الدروقي"],
    ["Mohammed Khalil Al-Qari", "Muhammad Khalil Qari", "محمد خليل القارئ", "محمد خليل قارئ"],
    ["Rashid Al-Arkani", "Rashed Al Arkani", "راشد الاركاني", "راشد الأركاني"],
    ["Muhammad Huwayyij", "Mohammed Huwaij", "محمد هويج"],
    ["Hazza Al-Balushi", "Hazza Alblushi", "Hazza Al Bloushi", "هزاع البلوشي"],
    ["Abdul Rahman Al-Sudais", "Sudais", "السديس"],
    ["Saud Al-Shuraim", "Shuraim", "الشريم"],
    ["Maher Al-Muaiqly", "Maher Al Muaiqly", "Muaiqly", "ماهر المعيقلي"],
    ["Yasser Al-Dosari", "Yasser Al Dossary", "Yasser Al Dosari", "ياسر الدوسري"],
    ["Bandar Baleela", "Bandar Balila", "بندر بليلة"],
    ["Abdullah Al-Juhany", "Abdullah Al Juhani", "عبدالله الجهني", "عبد الله الجهني"],
    ["Badr Al-Turki", "Bader Al Turki", "بدر التركي"],
    ["Ali Al-Hudhaify", "Hudhaify", "Huthaify", "علي الحذيفي", "الحذيفي"],
    ["Salah Al-Budair", "Salah Al Budair", "صلاح البدير"],
    ["Mishary Alafasy", "Mishary Rashid Alafasy", "Alafasy", "مشاري العفاسي", "العفاسي"],
    ["Saad Al-Ghamdi", "Saad Al Ghamdi", "سعد الغامدي"],
    ["Abdul Basit Abdul Samad", "Abdul Basit", "Abdulbasit", "عبد الباسط عبد الصمد", "عبدالباسط"],
    ["Mahmoud Khalil Al-Husary", "Husary", "Hussary", "الحصري"],
    ["Muhammad Siddiq Al-Minshawi", "Minshawi", "المنشاوي"],
    ["Ali Jaber", "Ali Jabir", "علي جابر"],
    ["Ahmed Al-Ajmi", "Ahmad Al Ajmi", "احمد العجمي", "أحمد العجمي"],
    ["Nasser Al-Qatami", "Nasser Al Qatami", "ناصر القطامي"],
    ["Idris Abkar", "Idrees Abkar", "ادريس ابكر", "إدريس أبكر"],
    ["Raad Al-Kurdi", "Raad Muhammad Al Kurdi", "رعد الكردي"],
    ["Islam Sobhi", "Islam Subhi", "اسلام صبحي"],
    ["Omar Hisham Al-Arabi", "Omar Hisham", "عمر هشام"],
    ["Muhammad Al-Luhaidan", "Mohammed Al Luhaidan", "محمد اللحيدان"],
    ["Khalid Al-Jaleel", "Khalid Al Jalil", "خالد الجليل"],
    ["Abdulrahman Al-Ossi", "Abdulrahman Al Ausi", "عبدالرحمن العوسي"],
    ["Fares Abbad", "Faris Abbad", "فارس عباد"],
    ["Hani Ar-Rifai", "Hani Al Rifai", "هاني الرفاعي"],
    ["Salah Bukhatir", "صلاح بوخاطر"],
    ["Abu Bakr Ash-Shatri", "Abu Bakr Al Shatri", "Shatri", "ابو بكر الشاطري", "الشاطري"],
    ["Muhammad Ayyub", "Muhammad Ayyoub", "محمد أيوب", "محمد ايوب"],
    ["Abdullah Basfar", "عبدالله بصفر", "عبد الله بصفر"],
    ["Khalifa Al-Tunaiji", "خليفة الطنيجي"],
    ["Yasser Al-Qurashi", "ياسر القرشي"],
    ["Mansour Al-Salimi", "منصور السالمي"],
    ["Ahmed Talib Hameed", "Ahmed Talib", "احمد طالب"],
    ["Abdullah Al-Mousa", "Abdullah Al Mousa", "عبدالله الموسى"],
    ["Sharia Abdul Azeez", "Abdul Aziz Al Zahrani", "عبدالعزيز الزهراني"],
    ["Anas Al-Emadi", "Anas Al Emadi", "Anas Al Imadi", "انس العمادي"],
    ["Yousef Al-Soqier", "Yousef Al Soqier", "Yusuf Al Suqayr", "Yousef Al Sogair", "يوسف الصقير"],
    ["Khalid Al-Ghamdi", "Khalid Al Ghamdi", "خالد الغامدي"],
    ["Tariq Yusuf Arafa", "طارق يوسف عرفه"],
    ["Tayyab Farooq", "Tayyab Farooq"],
]


# An artist field that is a channel or a placeholder, not a person
NOT_A_NAME = re.compile(
    r"quran|qur an|recitation|recitations|channel|translation|haramain|official|studio|media|"
    r"\btv\b|voice|unknown|various|masjid|mosque|playlist|surah|islamic|"
    r"قناه|القران|قران|تلاوات|تلاوه|الحرمين|مسجد|سوره|مجهول", re.I)


def _names_in(artist):
    """The spellings of one person's name in an artist field such as 'Hazza Alblushi l هزاع البلوشي'."""
    out = []
    for part in re.split(r"\s+[l|]\s+|[|/،,()\[\]]|\s-\s", artist or ""):
        for piece in re.findall(r"[^\u0600-\u06FF]+|[\u0600-\u06FF\s]+", part):
            piece = re.sub(r"\d+", " ", piece).strip(" -_.")
            if NOT_A_NAME.search(norm(piece)):
                continue
            words = [w for w in norm(piece).replace("-", " ").split()
                     if len(w) > 2 and w not in ("sheikh", "shaykh", "shaikh", "imam", "qari", "bin", "الشيخ", "القارئ", "القاري", "بن")]
            if len(words) >= 2:                      # one word alone would match far too much
                out.append(piece)
    return out


def allowed_reciters(originals):
    """Entries for everyone allowed: the Discord list, plus every reciter found in `originals`,
    the (artist, title) of recordings that were on the player before the downloads."""
    allowed = {e[0]: e for e in RECITERS[:ON_LIST]}
    for artist, title in originals:
        hit = known_reciter(artist) or known_reciter(title)
        if hit:
            allowed.setdefault(hit, next(e for e in RECITERS if e[0] == hit))
        elif _names_in(artist) and not known_reciter(artist, allowed.values()):
            names = _names_in(artist)
            allowed[names[0]] = names
    return list(allowed.values())


def known_reciter(text, entries=None):
    """The canonical name of the reciter named in `text`, or None."""
    for entry in (RECITERS if entries is None else entries):
        if names_match(text or "", entry):
            return entry[0]
    return None
