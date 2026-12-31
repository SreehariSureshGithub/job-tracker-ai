"""One-time codes never leave the app (brief, part 7): in every language, in every writing, and also with words that no list knows.

Masked: numbers of four to eight digits that stand alone, groups of three and three, tokens that mix letters and digits.
Kept, because the answer depends on them: years, dates, times, money, the numbers of jobs. All of it is invented."""
import json
import unicodedata
from datetime import timedelta

import pytest

from accounts_support import ANA, letter, w  # noqa: F401
from app.mail_text import clean_body, mask_codes
from app.number_mask import mask_numbers
from app.prompting import build_prompt, email_part
from joining_support import asked_with, gemini_key, newcomer, sync, use_ai

CODE = "481926"
# language: (subject, body), with {} where the code stands
LANGUAGES = {
    "English": ("Your sign-in code", "Your one-time code is {}. It is valid for ten minutes."),
    "German": ("Ihr Anmeldecode", "Ihr Code zur Anmeldung lautet {}. Bitte geben Sie ihn niemandem weiter."),
    "French": ("Votre code de connexion", "Votre code de vérification est {}. Ne le communiquez à personne."),
    "Spanish": ("Tu código de acceso", "Tu código de verificación es {}. No lo compartas con nadie."),
    "Italian": ("Il tuo codice di accesso", "Il tuo codice di verifica è {}. Non condividerlo con nessuno."),
    "Dutch": ("Uw inlogcode", "Uw verificatiecode is {}. Deel deze met niemand."),
    "Portuguese": ("Seu código de acesso", "O seu código de verificação é {}. Não o partilhe com ninguém."),
    "Polish": ("Twój kod logowania", "Twój kod weryfikacyjny to {}. Nie udostępniaj go nikomu."),
    "Turkish": ("Giriş kodunuz", "Doğrulama kodunuz {}. Bu kodu kimseyle paylaşmayın."),
    "Swedish": ("Din inloggningskod", "Din verifieringskod är {}. Dela den inte med någon."),
    "Finnish": ("Kirjautumiskoodisi", "Vahvistuskoodisi on {}. Älä jaa sitä kenellekään."),
    "Czech": ("Váš přihlašovací kód", "Váš ověřovací kód je {}. Nikomu ho nesdělujte."),
    "Hungarian": ("Belépési kódja", "Az Ön ellenőrző kódja: {}. Ne ossza meg senkivel."),
    "Vietnamese": ("Mã đăng nhập", "Mã xác minh của bạn là {}. Không chia sẻ mã này."),
    "Indonesian": ("Kode masuk Anda", "Kode verifikasi Anda adalah {}. Jangan bagikan kepada siapa pun."),
    "Swahili": ("Nambari ya kuingia", "Nambari yako ya uthibitisho ni {}. Usimpe mtu yeyote."),
    "Russian": ("Код для входа", "Ваш код подтверждения: {}. Никому его не сообщайте."),
    "Ukrainian": ("Код для входу", "Ваш код підтвердження: {}. Нікому його не повідомляйте."),
    "Greek": ("Κωδικός σύνδεσης", "Ο κωδικός επαλήθευσης είναι {}. Μην τον μοιραστείτε."),
    "Hebrew": ("קוד הכניסה שלך", "קוד האימות שלך הוא {}. אין לשתף אותו."),
    "Arabic": ("رمز تسجيل الدخول", "رمز التحقق الخاص بك هو {}. لا تشاركه مع أحد."),
    "Persian": ("کد ورود شما", "کد تأیید شما {} است. آن را به کسی ندهید."),
    "Urdu": ("آپ کا لاگ ان کوڈ", "آپ کا تصدیقی کوڈ {} ہے۔ کسی کو نہ بتائیں۔"),
    "Hindi": ("आपका लॉगिन कोड", "आपका सत्यापन कोड {} है। इसे किसी के साथ साझा न करें।"),
    "Bengali": ("আপনার লগইন কোড", "আপনার যাচাইকরণ কোড {}। কারো সাথে শেয়ার করবেন না।"),
    "Tamil": ("உங்கள் உள்நுழைவு குறியீடு", "உங்கள் சரிபார்ப்பு குறியீடு {}. யாருடனும் பகிர வேண்டாம்."),
    "Thai": ("รหัสเข้าสู่ระบบ", "รหัสยืนยันของคุณคือ{}ห้ามเปิดเผยแก่ผู้อื่น"),
    "Chinese": ("您的登录验证码", "您的验证码是{}，十分钟内有效，请勿告诉他人。"),
    "Japanese": ("ログイン用の確認コード", "確認コードは{}です。他の人に教えないでください。"),
    "Korean": ("로그인 인증번호", "인증번호는 {}입니다. 다른 사람에게 알려주지 마세요."),
    "Georgian": ("შესვლის კოდი", "თქვენი დამადასტურებელი კოდია {}. არავის გაუზიაროთ."),
    "Amharic": ("የመግቢያ ኮድ", "የማረጋገጫ ኮድዎ {} ነው። ለማንም አያጋሩ።"),
}
SENDER = "Portal <no-reply@portal.example>"


def of_the_mail(prompt):
    """What a prompt says of the mail: its subject and its text, without our own words and the random mark around them."""
    text = email_part(prompt)
    mark = text[text.rindex("EMAIL-"):].split(">>>")[0]
    subject = [line for line in prompt.split(f"<<<{mark}\n")[0].splitlines() if line.startswith("Subject:")][-1]
    return f"{subject}\n{text.replace(mark, '')}"


def sent(subject, body, frm=SENDER):
    return of_the_mail(build_prompt(from_header=frm, subject=subject, body=body, names=[]))


def texts_in(data):
    if isinstance(data, str):
        yield data
    for v in data.values() if isinstance(data, dict) else data if isinstance(data, list) else ():
        yield from texts_in(v)


def digits(text):
    """Every digit in the text as 0 to 9, whatever its writing, and nothing else."""
    return "".join(str(unicodedata.digit(c)) for c in text if unicodedata.digit(c, None) is not None)


def hidden(text, code=CODE):
    """Neither the code nor four digits of it are in the text, in any writing and however they are split."""
    d = digits(text)
    return not any(code[i:i + 4] in d for i in range(len(code) - 3))


@pytest.mark.parametrize("language", LANGUAGES)
def test_in_the_text(language):
    subject, body = LANGUAGES[language]
    out = sent(subject, body.format(CODE))
    assert hidden(out), out
    assert body.split("{}")[0].split()[0][:6] in out, "the words around it are kept"


@pytest.mark.parametrize("language", LANGUAGES)
def test_in_the_subject(language):
    subject, body = LANGUAGES[language]
    for line in (f"{subject}: {CODE}", f"{CODE} - {subject}", f"{subject} {CODE}"):
        out = sent(line, "Hello.")
        assert hidden(out), out


WRITINGS = {"a space": "481 926", "a dash": "481-926", "a space that does not break": "481\u00a0926", "a thin space": "481\u202f926", "a long dash": "481\u2013926",
            "a hyphen that does not break": "481\u2011926", "wide": "４８１９２６", "Arabic digits": "٤٨١٩٢٦", "Persian digits": "۴۸۱۹۲۶", "Hindi digits": "४८१९२६", "Bengali digits": "৪৮১৯২৬",
            "Thai digits": "๔๘๑๙๒๖", "in brackets": "(481926)", "in quotes": "\"481926\"", "in stars": "**481926**", "on its own line": "\n\n481926\n\n"}


@pytest.mark.parametrize("writing", WRITINGS)
@pytest.mark.parametrize("language", ["English", "German", "Turkish", "Arabic", "Hindi", "Japanese", "Russian"])
def test_however_the_digits_are_written(language, writing):
    subject, body = LANGUAGES[language]
    out = sent(f"{subject} {WRITINGS[writing].strip()}", body.format(WRITINGS[writing]))
    assert hidden(out), out


@pytest.mark.parametrize("code", ["4819", "48192", "481926", "4819263", "48192635", "0042", "000917", "1234"])
@pytest.mark.parametrize("language", ["English", "German", "Spanish", "Polish", "Hindi", "Chinese", "Korean", "Greek"])
def test_four_to_eight_digits(language, code):
    out = sent(LANGUAGES[language][0], LANGUAGES[language][1].format(code))
    assert code not in digits(out), out


@pytest.mark.parametrize("code", ["A7K9Q2", "48K1Z6", "X9F4-T2B7", "G-481926", "7f3k9d", "AB12CD34"])
@pytest.mark.parametrize("language", ["English", "German", "French", "Turkish", "Arabic", "Hindi", "Russian", "Japanese"])
def test_letters_and_digits_mixed(language, code):
    out = sent(f"{LANGUAGES[language][0]} {code}", LANGUAGES[language][1].format(code))
    assert code not in out and hidden(out) and not [p for p in code.split("-") if len(p) > 1 and p in out], out


# Words of no language: no list can have them, so what is masked cannot hang on a word.
NOWHERE = ["Vlorp zinta queb {} mollux.", "Trafik blenno: {}", "{} ist gurbel wonk", "Zhu brakka {}! Fenn olo.", "Ќерте вољуп {} шлакне.", "ꦏꦺꦴꦢꦼ {} ꦲꦶꦏꦶ", "ᎠᏂ {} ᏣᎳᎩ", "{}"]


@pytest.mark.parametrize("line", NOWHERE)
@pytest.mark.parametrize("code", [CODE, "481 926", "481-926", "4819", "48192635", "Q7K2M9"])
def test_words_that_no_list_knows(line, code):
    out = sent("Blenno wonk", line.format(code))
    assert code not in out and hidden(out), out
    out = sent(line.format(code), "Blenno wonk")
    assert code not in out and hidden(out), out


@pytest.mark.parametrize("code", ["XK7QPM", "A7K9", "KTQRWM", "XKTQ-MBRW", "XKTA4M"])
def test_shapes_hidden_without_any_word(code):
    for line in NOWHERE:
        out = sent("Blenno wonk", line.format(code))
        assert not [p for p in code.split("-") if p in out], out


STORED = {  # what is written into our own database: (text, what goes, what stays)
    "a company between": ("Ihr Bestätigungscode von SIEMENS lautet KTAREM.", ["KTAREM"], ["SIEMENS"]),
    "a year for something else": ("Ihr Bestätigungscode gilt bis 2026. Bewerbung 2026", [], ["Ihr Bestätigungscode gilt bis 2026. Bewerbung 2026"]),
    "a year that is the code": ("Twój kod weryfikacyjny to 2031", ["2031"], []),
    "capitals that are the code": ("Votre code de vérification est KTQRWM.", ["KTQRWM"], []),
    "no word for a code": ("KTQRWM and BMW-Group, 2031.", [], ["KTQRWM", "BMW-Group", "2031"]),
    "a digit code": ("Ihr Code zur Anmeldung lautet 481926.", ["481926"], []),
}


@pytest.mark.parametrize("what", STORED)
def test_what_is_masked_in_what_we_keep(what):
    text, goes, stays = STORED[what]
    out = mask_codes(text)
    assert not [g for g in goes if g in out] and not [k for k in stays if k not in out], out


def test_every_code_in_one_mail():
    out = sent(f"{CODE}", f"First {CODE}, then 730 184, and 5521. At last B4N8R1.")
    assert hidden(out) and "730184" not in digits(out) and "5521" not in digits(out) and "B4N8R1" not in out, out


def test_a_code_far_down_in_a_long_mail():
    out = sent("Hello", "We write about many things here. " * 40 + f"Vlorp {CODE}. " + "And there is more to say. " * 200)
    assert hidden(out)


SIGNS = {"thin": "\u2009", "hair": "\u200a", "figure": "\u2007", "wide": "\u3000", "en": "\u2002", "em": "\u2003", "tab": "\t", "spaced dash": " - ", "spaced long dash": " \u2013 ", "longest dash": "\u2014",
         "minus": "\u2212", "underscore": "_", "bar": "|", "spaced bar": " | ", "middle dot": "\u00b7", "spaced middle dot": " \u00b7 ", "bullet": "\u2022", "star": "*", "two spaces": "  ", "three spaces": "   ",
         "zero width": "\u200b", "joiner": "\u200d", "word joiner": "\u2060", "soft hyphen": "\u00ad", "byte order mark": "\ufeff", "direction mark": "\u200e", "tilde": "~", "equals": "="}
LINES = ["Your one-time code is {}.", "Twój kod weryfikacyjny to {}. Nie udostępniaj go.", "Vlorp blenno {} wonk.", "確認コードは{}です。", "رمز التحقق {} لا تشاركه"]


@pytest.mark.parametrize("sign", SIGNS)
def test_split_by_any_sign(sign):
    s = SIGNS[sign]
    for line in LINES:
        for code in (f"481{s}926", f"48{s}19{s}26", s.join(CODE)):
            out = sent("Hello", line.format(code))
            assert hidden(out), (code, out)
            assert hidden(sent(line.format(code), "Hello.")), code


@pytest.mark.parametrize("hidden_sign", ["\u200b", "\u200d", "\u2060", "\u00ad", "\ufeff"], ids=ascii)
@pytest.mark.parametrize("code", ["KTQRWM", "Q7K2M9", "48K1Z6"])
def test_signs_that_nobody_sees_inside_a_code_with_letters(code, hidden_sign):
    """On the page it is one word. Masking a half of it is not enough."""
    out = sent("Hello", f"Vlorp blenno {hidden_sign.join(code)} wonk, or {code[:3]}{hidden_sign}{code[3:]}.")
    letters = "".join(c for c in out if c.isalnum() or c in " .,")
    assert code not in letters and code[:3] not in letters and code[3:] not in letters, ascii(out)


def test_keycaps_and_circles():
    """As some shops write it: every digit in its own picture."""
    keycaps = "".join(f"{d}\ufe0f\u20e3" for d in CODE)
    bold = "".join(chr(0x1D7CE + int(d)) for d in CODE)
    circles = "".join("\u24ea" if d == "0" else chr(0x2460 + int(d) - 1) for d in CODE)
    for code in (keycaps, circles, " ".join(f"{d}\ufe0f\u20e3" for d in CODE), bold):
        for line in LINES:
            assert hidden(sent("Hello", line.format(code))), (ascii(code), line)


BEHIND_A_WORD = ["Ihr Bestätigungscode lautet {}.", "Your verification code is {}.", "Your one-time code: {}", "Votre code de vérification est {}.", "Tu código de verificación es {}.",
                 "Il tuo codice di verifica è {}.", "Uw verificatiecode is {}.", "Doğrulama kodunuz {}.", "Twój kod weryfikacyjny to {}.", "Ваш код подтверждения: {}.", "您的验证码是{}。"]


@pytest.mark.parametrize("line", BEHIND_A_WORD)
@pytest.mark.parametrize("code", ["KTQRWM", "XKTQ-MBRW", "KTAREM", "2031", "1999", "KTQ4WM", "K7QRWM"])
def test_letters_only_and_years_behind_a_word_for_a_code(line, code):
    out = sent("Hello", f"Good day. {line.format(code)} Best wishes")
    assert not [p for p in code.split("-") if p in out], out


@pytest.mark.parametrize("code", ["KTQRWM", "XKTQ-MBRW", "KTQ4WM", "K7QRWM"])
def test_letters_nobody_can_read_out_are_masked_without_a_word(code):
    out = sent("Hello", f"Vlorp blenno {code} wonk.")
    assert not [p for p in code.split("-") if p in out], out


ALSO_STAYS = {
    "days with a dash": ("Between 12 - 14 March we meet.", ["12 - 14 March"]),
    "years with a dash": ("The programme 2024-2026 and 2024 \u2013 2026.", ["2024-2026", "2024 \u2013 2026"]),
    "money in groups": ("Wynagrodzenie 10 000 - 15 000 PLN brutto.", ["10 000 - 15 000 PLN"]),
    "money with thin spaces": ("Le salaire: 45\u202f000 €.", ["45", "000 €"]),
    "a time": ("At 14:30, or 14:30 - 15:15.", ["14:30 - 15:15"]),
    "a job number": ("Job ID: 482913.", ["482913"]),
    "a job number of years": ("Job ID: 2031.", ["2031"]),
    "words in capitals": ("IMPORTANT: please bring your PASSPORT to the OFFICE in DUBAI.", ["IMPORTANT", "PASSPORT", "OFFICE", "DUBAI"]),
    "products": ("Experience with Office365 and Windows11 and Python3.", ["Office365", "Windows11", "Python3"]),
    "companies": ("BMW-Group, KPMG, HSBC and SAP-Partner are hiring; PwC too.", ["BMW-Group", "KPMG", "HSBC", "SAP-Partner", "PwC"]),
    "standards": ("ISO27001, SOC2 and AZ-900 are a plus; S4HANA and S/4HANA as well.", ["ISO27001", "SOC2", "AZ-900", "S4HANA", "S/4HANA"]),
    "names with a digit": ("We use 1Password, for B2B-Sales, and hire a 3D-Designer.", ["1Password", "B2B-Sales", "3D-Designer"]),
    "days and people": ("On 15 - 16 January, with 100 - 200 people.", ["15 - 16 January", "100 - 200"]),
    "a moment for machines": ("It starts 2026-01-15T10:30:00Z.", ["2026-01-15T10:30:00Z"]),
    "pay with a word between": ("We pay AED 15 000 to 18 000 a month.", ["AED 15 000 to 18 000"]),
    "a year after a code was only mentioned": ("Bring your code. The role starts in 2027.", ["2027"]),
}


@pytest.mark.parametrize("what", ALSO_STAYS)
def test_what_looks_split_and_is_no_code_stays(what):
    text, kept = ALSO_STAYS[what]
    for out in (sent("Hello", text), sent(text, "Hello.")):
        assert not [k for k in kept if k not in out], out


# A code of letters looks like a name. The words around it say what it is, wherever they stand.
GERMAN = {
    "a line of its own": "Ihr Bestätigungscode\n\nKTAREM\n",
    "a line of its own, more below": "Guten Tag,\n\nIhr Bestätigungscode:\n\nKTAREM\n\nMit freundlichen Grüßen\nUmber Works\n",
    "a duration in brackets": "Ihr Bestätigungscode (10 Minuten gültig): KTAREM",
    "a duration between commas": "Ihr Bestätigungscode, gültig 10 Minuten, lautet KTAREM",
    "now": "Ihr Bestätigungscode ist nun KTAREM.",
    "what it is for": "Ihr Bestätigungscode zum Login \u2013 KTAREM",
    "before the word": "KTAREM ist Ihr Bestätigungscode.",
}
ENGLISH = {
    "a line of its own": "Your verification code is below.\n\nKTAREM\n",
    "a line of its own, right below": "Your verification code\n\nKTAREM\n",
    "a duration in brackets": "Your verification code (valid for 10 minutes): KTAREM",
    "before the word": "KTAREM is your verification code.",
    "used as": "Use KTAREM as your one-time password.",
}


@pytest.mark.parametrize("how", GERMAN)
def test_letters_the_german_words_around_them_call_a_code(how):
    assert "KTAREM" not in mask_codes(GERMAN[how]), "what we keep"
    assert "KTAREM" not in sent("Hello", GERMAN[how]), "what Gemini is told"


@pytest.mark.parametrize("how", ENGLISH)
def test_letters_the_english_words_around_them_call_a_code(how):
    assert "KTAREM" not in sent("Hello", ENGLISH[how])


def test_a_code_on_its_own_line_with_the_line_ends_of_a_mail():
    for text in (GERMAN["a line of its own, more below"], ENGLISH["a line of its own"]):
        read = clean_body(text.replace("\n", "\r\n"), None)
        assert "KTAREM" not in mask_numbers(read), ascii(read)
        page = clean_body(None, "<p>" + text.replace("\n\n", "</p>\r\n<p>") + "</p>")
        assert "KTAREM" not in mask_numbers(page), ascii(page)


@pytest.mark.parametrize("line", [GERMAN["before the word"], ENGLISH["before the word"], GERMAN["a duration in brackets"], ENGLISH["used as"]])
def test_such_a_code_in_a_subject(line):
    assert "KTAREM" not in sent(line, "Hello.")


def test_the_name_of_who_writes_is_no_code():
    for company in ("SIEMENS - Ihr Bestätigungscode", "SIEMENS - Ihr Bestätigungscode lautet 481926"):
        assert "SIEMENS" in mask_codes(company) and "SIEMENS" in sent("Hello", company) and "SIEMENS" in sent(company, "Hello."), company
    signed = "Enter your verification code in the app.\n\nKind regards\nGLOBEX\n"
    assert "GLOBEX" in mask_numbers(signed) and "GLOBEX" in mask_codes(signed)
    signed = "Geben Sie Ihren Bestätigungscode in der App ein.\n\nMit freundlichen Grüßen\nGLOBEX\n"
    assert "GLOBEX" in mask_numbers(signed) and "GLOBEX" in mask_codes(signed)


# ---- what must stay --------------------------------------------------------------------------------------------------

STAYS = {
    "a year": ("Start in 2027 or in autumn 2026.", ["2027", "2026"]),
    "years": ("The position runs 2026-2028.", ["2026", "2028"]),
    "a day in digits": ("The interview is on 2027-01-14.", ["2027-01-14"]),
    "a day with points": ("Das Gespräch ist am 14.01.2027.", ["14.01.2027"]),
    "a day with strokes": ("L'entretien est le 14/01/2027.", ["14/01/2027"]),
    "a day in words": ("See you on 14 January 2027.", ["14", "January", "2027"]),
    "a day in Japanese": ("面接は2027年1月14日です。", ["2027", "1月14日"]),
    "a time": ("At 14:30 or 09:15 GST.", ["14:30", "09:15"]),
    "a time in German": ("Um 14.30 Uhr, spätestens 16:45 Uhr.", ["14.30", "16:45"]),
    "a time of twelve hours": ("At 2:30 PM or 11 am.", ["2:30", "11"]),
    "money in dirham": ("The salary is AED 18500 a month.", ["18500"]),
    "money in euro": ("Das Gehalt beträgt 65.000 € im Jahr.", ["65.000"]),
    "money with a sign": ("The offer is $85,000 or £62000.", ["85,000", "62000"]),
    "money with a word": ("Le salaire est de 4200 euros.", ["4200"]),
    "a job": ("About Job ID 482913, analyst.", ["482913"]),
    "a requisition": ("Requisition 55107 is still open.", ["55107"]),
    "a reference": ("Your application, reference number 730184.", ["730184"]),
    "a job in German": ("Ihre Bewerbung, Stellennummer 482913.", ["482913"]),
    "a job with letters": ("Job ID: R-10482, analyst.", ["10482"]),
    "small numbers": ("Bring 2 pages; 45 minutes with 3 people, floor 12.", ["2", "45", "3", "12"]),
}


@pytest.mark.parametrize("what", STAYS)
def test_what_an_answer_depends_on_stays(what):
    text, kept = STAYS[what]
    out = sent("Your application", text)
    assert not [k for k in kept if k not in out], out
    out = sent(text, "Hello.")
    assert not [k for k in kept if k not in out], out


def test_a_code_beside_what_stays():
    out = sent("Interview 2027", f"On 14 January 2027 at 14:30, Job ID 482913. Blenno {CODE}.")
    assert hidden(out) and not [k for k in ("2027", "14:30", "482913") if k not in out], out


# ---- all the way to Gemini -------------------------------------------------------------------------------------------


def test_nothing_that_looks_like_a_code_reaches_gemini(w):
    """Through a whole sync with a person's own key: the rules leave the mail open, so it is sent, and the code in it is not."""
    use_ai(w)
    key = gemini_key("ana")
    tab = newcomer(w, ANA, key=key)
    before = len(asked_with(w, key))
    texts = ["Hello, a quick note about your application. Vlorp zinta {} mollux.", "Hallo, kurz zu Ihrer Bewerbung: blenno {} gurbel.", "こんにちは。応募の件です。{}をご覧ください。"]
    codes = ["481926", "730 184", "Q7K2M9"]
    w.deliver(ANA, *(letter(ANA, n, at=w.clock.now - timedelta(days=n), thread=f"t-{n}", sender="Kim Lowe <kim.lowe@umberworks.example>", subject=f"Re: Application {c}", text=t.format(c))
                     for n, (t, c) in enumerate(zip(texts, codes), 1)))
    sync(w, tab)
    asked = [of_the_mail(next(v for v in texts_in(json.loads(t)) if "Subject:" in v)) for t in asked_with(w, key)[before:]]
    assert asked, "nothing was sent: the test proves nothing"
    for t in asked:
        assert not [c for c in codes if c in t] and hidden(t) and "730184" not in digits(t), t


@pytest.mark.parametrize("language", ["English", "German", "French", "Spanish", "Italian", "Dutch", "Turkish", "Hindi", "Arabic"])
def test_a_mail_with_a_code_that_looks_like_a_year_is_not_sent_at_all(w, language):
    """Years stay in what is sent, so a code like 2024 would too. Mail that says itself that it brings a code is therefore never sent."""
    use_ai(w)
    key = gemini_key("ana")
    tab = newcomer(w, ANA, key=key)
    before = len(asked_with(w, key))
    subject, body = LANGUAGES[language]
    w.deliver(ANA, letter(ANA, 1, at=w.clock.now - timedelta(days=1), sender=SENDER, subject=subject, text=body.format("2024")))
    sync(w, tab)
    assert len(asked_with(w, key)) == before


def test_a_pasted_job_post_is_masked_too(w):
    """What a person pastes to have it read goes to the same place. A post is full of numbers that count, so there only a code beside a word for it goes."""
    use_ai(w)
    key = gemini_key("ana")
    tab = newcomer(w, ANA, key=key)
    before = len(asked_with(w, key))
    tab.call("POST", "/extract-job", json={"text": f"Data Analyst at Umber Works in Dubai, Job ID 730184, AED 18500 a month, from 2027. Your one-time code is {CODE}."})
    asked = " ".join(asked_with(w, key)[before:])
    assert "Umber Works" in asked, "nothing was sent: the test proves nothing"
    assert CODE not in asked and not [k for k in ("730184", "18500", "2027") if k not in asked]
