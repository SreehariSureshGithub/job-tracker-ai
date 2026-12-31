"""How other languages announce a one-time code. English has rules of its own in mail_text; here a word that means such
a code is enough, with a number near it. Only masking and "this mail exists to let you in" depend on these words, never
what a mail says about an application.
"""
import re

# Words that mean a code for signing in or proving who you are.
_SURE = "|".join((
    # German, Dutch, the Nordic languages
    r"(?:anmelde|bestätigungs|bestaetigungs|sicherheits|verifizierungs|verifikations|authentifizierungs|einmal|login|aktivierungs)[- ]?"
    r"(?:code|kennwort|passwort|pin)",
    r"code (?:zur|für die) (?:anmeldung|bestätigung|verifizierung|authentifizierung)",
    r"(?:verificatie|bevestigings|beveiligings|inlog|activatie)[- ]?code", r"eenmalige? (?:\w+)?(?:code|wachtwoord)",
    r"(?:verifierings|bekräftelse|säkerhets|engångs|inloggnings)(?:kod|lösenord)",
    r"(?:verifiserings|bekræftelses|bekreftelses|sikkerheds|sikkerhets|engangs|login)(?:kode|passord)", r"vahvistuskoodi",
    # French, Spanish, Portuguese, Italian, Romanian, Catalan
    r"code (?:de|d['’]) ?(?:vérification|verification|sécurité|securite|confirmation|connexion|validation|authentification)",
    r"(?:code|mot de passe) à usage unique",
    r"código (?:de|para) (?:verificación|seguridad|confirmación|autenticación|iniciar sesión|inicio de sesión|acceso)",
    r"(?:código|contraseña) de un solo uso",
    r"código (?:de|para) (?:verificação|segurança|confirmação|autenticação|acesso|entrar|login)", r"(?:código|senha) de uso único",
    r"codice (?:di|per l['’]) ?(?:verifica|sicurezza|conferma|accesso|autenticazione)", r"(?:codice|password) monouso",
    r"cod(?:ul)? de (?:verificare|confirmare|securitate|autentificare)", r"codi de verificació",
    # Polish, Czech, Slovak, Hungarian, Croatian, Turkish
    r"kod(?:em|u)? (?:weryfikacyjny|potwierdzający|bezpieczeństwa|logowania|jednorazowy|dostępu|autoryzacyjny)",
    r"jednorazow[ye] (?:kod|hasło)", r"(?:ověřovací|overovací|bezpečnostní|přihlašovací|jednorázový) kód",
    r"(?:ellenőrző|megerősítő|biztonsági|belépési) ?kód", r"(?:kôd|kod) za (?:potvrdu|provjeru|prijavu)",
    r"(?:doğrulama|onay|güvenlik|giriş|aktivasyon) (?:kodu\w*|şifre\w*)", r"tek kullanımlık (?:kod|şifre|parola)\w*",
    # Russian, Ukrainian, Bulgarian, Greek
    r"код(?:ом|а)? (?:подтверждения|проверки|безопасности|доступа|авторизации|для входа|активации)",
    r"(?:проверочный|одноразовый) (?:код|пароль)", r"код(?:ом)? (?:підтвердження|перевірки|безпеки|для входу)", r"одноразовий (?:код|пароль)",
    r"код за (?:потвърждение|вход)", r"κωδικ[όο][ςύ] (?:επαλήθευσης|επιβεβαίωσης|ασφαλείας|μίας χρήσης|σύνδεσης)",
    # Arabic, Persian, Hebrew, Urdu, Hindi and its neighbours
    r"(?:رمز|كود) (?:التحقق|التأكيد|تأكيد|الدخول|تسجيل الدخول|الأمان|التفعيل|المصادقة)", r"كلمة (?:المرور|مرور|السر) (?:المؤقتة|لمرة واحدة)",
    r"کد (?:تایید|تأیید|ورود|امنیتی)", r"קוד (?:ה?אימות|ה?כניסה|ה?אבטחה)", r"(?:تصدیقی|توثیقی) کوڈ",
    r"(?:सत्यापन|सुरक्षा|लॉगिन|पुष्टिकरण|वेरिफिकेशन) कोड", r"ओटीपी|ओ\.टी\.पी\.?", r"যাচাইকরণ কোড|ওটিপি", r"சரிபார்ப்புக் குறியீடு|ஓடிபி",
    r"ధృవీకరణ కోడ్|ఓటీపీ", r"ഒടിപി|സ്ഥിരീകരണ കോഡ്", r"ઓટીપી|ચકાસણી કોડ", r"ਓਟੀਪੀ",
    # Chinese, Japanese, Korean, Thai, Vietnamese, Indonesian and Malay, Filipino, Swahili
    r"[验驗][证證][码碼]|校[验驗][码碼]|[动動][态態](?:密)?[码碼]|一次性(?:密)?[码碼]|安全[码碼]|[确確][认認][码碼]|登[录錄入][码碼]",
    r"(?:認証|確認|検証|セキュリティ|ログイン|ワンタイム)(?:コード|パスワード|番号|キー)",
    r"인증 ?(?:번호|코드)|확인 ?코드|보안 ?코드|일회용 ?(?:비밀번호|코드)", r"รหัส(?:ยืนยัน|ผ่านครั้งเดียว|ความปลอดภัย| ?otp)",
    r"mã (?:xác (?:minh|nhận|thực)|bảo mật|đăng nhập|otp)", r"kode (?:verifikasi|keamanan|konfirmasi|masuk|otp)", r"kod pengesahan",
    r"msimbo wa uthibitishaji",
))
# "Your code": says less, and is only a reason to mask the number beside it.
_LIKELY = "|".join((
    r"(?:ihr|dein|ihren|deinen|unser|folgenden?) code", r"(?:votre|ton|ce|le) code", r"(?:tu|su|el|este|seu|teu|o) código",
    r"(?:il tuo|il suo|il|questo) codice", r"(?:uw|je|jouw|deze) code", r"(?:twój|twoj|pański|ten) kod", r"(?:din|denne|denna) kode?",
    r"(?:codul|kodunuz|kodun|kódod|váš kód|tvůj kód)", r"(?:ваш|твой|этот|ваш|твій|цей) код", r"(?:zugangs|zutritts|toegangs)[- ]?code",
    r"code d['’]accès", r"رمزك|الرمز|الكود", r"کوڈ|کد", r"קוד", r"कोड", r"কোড", r"குறியீடு", r"కోడ్", r"കോഡ്", r"代码|代碼|コード|코드|รหัส",
    r"mã của bạn", r"kode anda", r"ο κωδικός",
))
# Not in the middle of a word, in the alphabets that put spaces between words
_START = r"(?<![A-Za-z\u00c0-\u024f\u0370-\u052f])"
SURE = re.compile(rf"{_START}(?:{_SURE})", re.I)
LIKELY = re.compile(rf"{_START}(?:{_SURE}|{_LIKELY})", re.I)

# What stands between such a word and its code: "lautet", "est", "to", ":", or nothing at all
_SAYS = re.compile(
    r"(?:[:\uff1a=\u2192]|(?<![^\W\d_])(?:is|ist|lautet|est|es|é|è|este|to|jest|är|er|je|на|это|är|is nu|adalah|ialah|là|είναι|هو|هي|است|ہے|है|היא|הוא|ni)(?:\s(?:nun|jetzt|now|maintenant|ahora|agora|ora|nu|teraz|şimdi|теперь))?"
    r"|は|が|为|為|是|는|은|คือ)[\s\"'\u201c\u201e\u00ab(*]*$", re.I)


_A_WHILE = re.compile(r"(?<!\d)\d{1,3}\s?(?:min\w*|мин\w*|dakika|std\w*|stunden?|hours?|h|heures?|horas?|ore|seconds?|sek\w*|days?|tage?)\b", re.I)
_TURNED = re.compile(r"\s+(?:is|as|als|comme|como|come|ist|est|es|é|è|to jest|jest|to|är|er)\s+(?:your|the|ihr|dein|votre|ton|tu|su|seu|o seu|il tuo|il suo|uw|je|twój|din)\s(?:\w+\s)?$", re.I)


def announces(text: str, word_end: int, start: int, end: int) -> bool:
    """Is text[start:end] the code that the word ending at `word_end` speaks of? Behind the word stands only what
    introduces a code ("... lautet"), or nothing more, or the code has a line of its own."""
    between = _A_WHILE.sub("", text[word_end:start])  # "(valid for 10 minutes)"
    if re.search(r"\d", between):
        return False
    alone = re.search(r"\n[ \t]*$", between) and re.match(r"[ \t]*(?:\n|$)", text[end : end + 40])
    if alone:
        return not re.search(r"[.!?;。।]\s+\w", between)  # "... is below.", but not the name below the next sentence
    if re.search(r"[!?;\n。।]|\.\s", between):
        return False
    if _SAYS.search(between):
        return True
    return not re.search(r"\w", re.sub(r"\w.*\s[-\u2010-\u2015]\s*$", "", between)) and not re.match(r"[\s\"')*]*\w", text[end : end + 20])


def turned(text: str, end: int, word_start: int) -> bool:
    """"KTAREM is your verification code"."""
    return 0 <= word_start - end <= 40 and bool(_TURNED.fullmatch(text[end:word_start]))


# A number beside letters of any alphabet: Chinese and Japanese put no space around it.
NUMBER = re.compile(
    r"(?<![A-Za-z\d.,+#/$€£-])(?<!\d )(?:\d{3}[ -]\d{3}|\d{2}(?:[ -]\d{2}){1,3}|\d{4,8}|(?:\d[ \t\n]+){3,7}\d)"
    r"(?![A-Za-z\d/]|[.,-]\d| \d)"
)
CAPITALS = re.compile(r"(?<![A-Za-z\d@./#-])[A-Z]{4,10}(?:-[A-Z]{2,10}){0,3}(?![A-Za-z\d@/-])")  # "KTQRWM": only right after a sure word
MIXED = re.compile(r"(?<![A-Za-z\d@./#-])(?=[A-Za-z-]*\d)(?=[\d-]*[A-Z])[A-Z\d]{1,8}(?:-[A-Z\d]{1,8})*(?![A-Za-z\d@/-]|\.\w)")
# The code of a place, a job or a price, whatever the language around it
NOT_A_CODE = re.compile(
    r"\b(?:job|stellen?|req|ref|referenz|référence|referencia|referência|riferimento|kennziffer|vacature|post(?:al)?|postleitzahl|plz|"
    r"code postal|código postal|codice postale|zip|kod pocztowy|posta kodu|промокод|rabatt|promo)\b[^.!?\n]{0,15}$", re.I)
# Such a mail is about more than letting you in, so it is read on, with its code masked.
ABOUT_A_JOB = re.compile(
    r"interview|gespräch|bewerbung|stelle\b|entretien|candidature|poste\b|entrevista|candidatura|vaga\b|puesto|colloquio|posizione|"
    r"sollicitatie|gesprek|vacature|rozmow|rekrutac|stanowisk|mülakat|başvuru|görüşme|pozisyon|собеседован|ваканси|резюме|співбесід|"
    r"مقابلة|وظيفة|طلبك|साक्षात्कार|इंटरव्यू|नौकरी|आवेदन|面试|面試|面接|职位|職位|应聘|応募|選考|면접|지원|\btest\b|assessment|"
    r"phỏng vấn|wawancara|lamaran", re.I)
