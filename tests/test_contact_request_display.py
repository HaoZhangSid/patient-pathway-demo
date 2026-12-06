"""患者在“联系”页看到自己写过的话：经助手发送的消息只显示原话，不显示给医护的芬兰语。"""
import unittest

from pathway_generator.store import _patient_own_words


class PatientOwnWordsTests(unittest.TestCase):
    def test_assistant_message_shows_only_the_patients_original_words(self):
        message = ("Potilaan viesti hoitoavustajan kautta:\nYskin yhä.\n\n"
                   "Alkuperäinen viesti (zh):\n我还在咳嗽。")
        self.assertEqual(_patient_own_words(message), "我还在咳嗽。")

    def test_finnish_or_unchecked_message_shows_the_text_after_the_header(self):
        self.assertEqual(_patient_own_words("Potilaan viesti hoitoavustajan kautta:\nYskin yhä."), "Yskin yhä.")
        self.assertEqual(_patient_own_words(
            "Potilaan viesti hoitoavustajan kautta (käännöstä ei voitu tarkistaa, alkuperäinen viesti):\nМені погано"),
            "Мені погано")

    def test_ordinary_callback_message_is_unchanged(self):
        self.assertEqual(_patient_own_words("Please call me after 14:00."), "Please call me after 14:00.")
        self.assertEqual(_patient_own_words(""), "")


if __name__ == "__main__":
    unittest.main()
