"""Danish, Norwegian, Swedish, Finnish and Dutch captions are told apart from each other and from English and German."""
import unittest

from engine.filters import detect_lang

CASES = [
    ("da", "Jeg er så glad for min nye sut, den er rigtig god og min datter elsker den. Tak for at I kigger med"),
    ("da", "Hvad synes I om min hudpleje rutine? Jeg har brugt den i lang tid nu og det er meget bedre end før"),
    ("da", "Ny video om mit køb fra apoteket, link i bio. Jeg bliver ved med at købe den her creme"),
    ("no", "Jeg er så glad for denne nye smokken, den er veldig bra og datteren min elsker den. Takk for at dere ser på"),
    ("no", "Hva synes dere om hudpleien min? Jeg har brukt den lenge nå og det er mye bedre enn før"),
    ("sv", "Jag är så glad för min nya napp, den är jättebra och min dotter älskar den. Tack för att ni tittar"),
    ("sv", "Vad tycker ni om min hudvårdsrutin? Jag har använt den länge nu och det är mycket bättre än förut"),
    ("fi", "Olen niin iloinen tästä uudesta tutista, se on tosi hyvä ja tyttäreni myös rakastaa sitä"),
    ("sv", "Brud och aftonklänningar i Södertälje, vi skickar i hela Sverige, drop in mån till fre. Se fashion se"),
    ("en", "Shop on our site, see you on Monday, this is the one for you and it is not too late"),
    ("en", "This is my favourite pacifier and my daughter loves it, link is in my bio for you"),
    ("de", "Ich bin so froh über den neuen Schnuller, er ist sehr gut und meine Tochter liebt ihn auch"),
    ("nl", "Wat vinden jullie van mijn nieuwe routine? Ik heb dit al een maand en het werkt echt, maar de prijs valt nog wel mee"),
    ("nl", "Dit zijn mijn favoriete producten van deze maand, de link staat in mijn bio"),
    ("nl", "Ik ben zo blij met mijn nieuwe speen, hij is zeer goed en mijn dochter vindt het ook leuk"),
]

class NordicLang(unittest.TestCase):
    def test_nordic_and_neighbours(self):
        for want, text in CASES:
            with self.subTest(want=want, text=text[:40]):
                self.assertEqual(detect_lang(text), want)
