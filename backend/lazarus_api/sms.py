"""Count the units available in a single SMS segment."""

GSM_BASIC = '@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !"#¤%&\'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà'
GSM_EXTENDED = '\x0c^{}\\[~]|€'


def sms_size(text: str) -> tuple[int, int]:
    if all(char in GSM_BASIC or char in GSM_EXTENDED for char in text):
        return sum(2 if char in GSM_EXTENDED else 1 for char in text), 160
    return len(text.encode("utf-16-le", errors="surrogatepass")) // 2, 70


def normalize_sms(text: str) -> str:
    return text.translate(str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", " ": " "}))
