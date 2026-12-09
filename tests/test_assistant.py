"""智能助手的固定规则：危险信号固定回复，涉及病历的回答必须有依据，语言跟随患者消息，
推荐问题按病历生成，发给医护的消息是芬兰语并附患者原话。"""
import unittest

from pathway_generator.assistant import (AssistantReply, KeyFact, care_team_message_text, check_reply, decide_reply_language,
                                         guess_language,
                                         is_danger, record_context, record_today, suggested_questions)


STEPS = [{"step_id": "step-1", "title": "Doctor's appointment", "status": "Completed",
          "time": "2026-02-04T09:20:00+02:00",
          "text": ["Influenza A is suspected but not yet confirmed.", "Take 500 mg paracetamol at most 3 times in 24 hours."]}]


class DangerSignTests(unittest.TestCase):
    def test_danger_signs_in_each_language(self):
        for text in ("I have chest pain", "I can't breathe properly", "我喘不上气", "胸口痛得厉害",
                     "لدي ألم في الصدر", "Мені важко дихати", "আমার বুকে ব্যথা", "Minulla on rintakipu", "En saa henkeä"):
            with self.subTest(text=text):
                self.assertTrue(is_danger(text))

    def test_ordinary_questions_are_not_danger(self):
        for text in ("What does my test result mean?", "I'm confused about my result",
                     "What are the benefits of rest?", "化验结果是什么意思？"):
            with self.subTest(text=text):
                self.assertFalse(is_danger(text))

    def test_fixed_reply_follows_the_message_language(self):
        self.assertEqual(guess_language("I have chest pain", "uk"), "en")
        self.assertEqual(guess_language("Мені важко дихати", "en"), "uk")
        self.assertEqual(guess_language("我喘不上气", "en"), "zh")
        self.assertEqual(guess_language("Minulla on rintakipu", "en"), "fi")
        self.assertEqual(guess_language("112", "bn"), "bn")

    def test_reply_language_is_decided_by_the_program(self):
        user = lambda *texts: [{"role": "user", "content": text} for text in texts]
        self.assertEqual(decide_reply_language(user("What does my test result mean?"), "zh"), "en")
        self.assertEqual(decide_reply_language(user("Can I go back to work?"), "en"), "en")
        self.assertEqual(decide_reply_language(user("我的检查结果是什么意思？"), "en"), "zh")
        self.assertEqual(decide_reply_language(user("Mitä tulokseni tarkoittaa?"), "en"), "fi")
        self.assertEqual(decide_reply_language(user("Що означає мій результат?"), "en"), "uk")
        # 只有一两个词时看上一条消息，再没有就用界面语言。
        self.assertEqual(decide_reply_language(user("What is my next step?", "HbA1c?"), "zh"), "en")
        self.assertEqual(decide_reply_language(user("ok"), "ar"), "ar")
        # 认不出的语言交给模型。
        self.assertIsNone(decide_reply_language(user("Vad betyder mitt provsvar egentligen?"), "en"))
        self.assertIsNone(decide_reply_language(user("Что означает мой результат?"), "en"))


class ReplyCheckTests(unittest.TestCase):
    def test_record_answer_needs_citation_and_recorded_numbers(self):
        good = AssistantReply(answer="You can take **500 mg** at most 3 times in 24 hours.", kind="record",
                              cited_step_ids=["step-1"])
        self.assertEqual(check_reply(good, STEPS, "How much paracetamol?"), [])
        invented = AssistantReply(answer="You can take 1000 mg.", kind="record", cited_step_ids=["step-1"])
        self.assertIn("number_not_in_record", check_reply(invented, STEPS, "How much?"))
        uncited = AssistantReply(answer="Influenza A is suspected.", kind="record")
        self.assertIn("record_answer_without_citation", check_reply(uncited, STEPS, "What did the doctor say?"))
        unknown = AssistantReply(answer="See the result.", kind="record", cited_step_ids=["step-9"])
        self.assertIn("unknown_step", check_reply(unknown, STEPS, "Result?"))

    def test_key_facts_are_checked_like_the_answer(self):
        reply = AssistantReply(answer="Here is the dose.", kind="record", cited_step_ids=["step-1"],
                               key_facts=[KeyFact(label="Dose", value="750 mg")])
        self.assertIn("number_not_in_record", check_reply(reply, STEPS, "Dose?"))

    def test_numbers_from_record_today_and_contacts_are_allowed(self):
        reply = AssistantReply(answer="The helpline is 116117. Today is 10 February.", kind="record", cited_step_ids=["step-1"])
        self.assertEqual(check_reply(reply, STEPS, "Who do I call?", "Tuesday 10 February 2026 116117"), [])

    def test_general_answers_may_use_general_numbers(self):
        general = AssistantReply(answer="Flu often improves within 7 days. This is general information.", kind="general")
        self.assertEqual(check_reply(general, STEPS, "How long does flu last?"), [])

    def test_record_context_keeps_each_step_once(self):
        view = {"patient_content": {"events": [{"event_id": "e1", "title": "Test result", "status_label": "Completed",
                                                "summary": {"text": "Influenza A was found."},
                                                "detail_sections": [{"text": "Influenza A was found."}]}]}}
        self.assertEqual(record_context(view)[0]["text"], ["Influenza A was found."])


class RecordTimeAndSuggestionTests(unittest.TestCase):
    VIEW = {"as_of": "2025-03-04T09:07:00+02:00", "patient_content": {"events": [
        {"event_id": "a1", "kind": "appointment", "title": "Blood test", "planned_time": {"value": "2025-03-04T09:50:00+02:00"},
         "summary": {"text": "HbA1c is checked for routine monitoring."}},
        {"event_id": "r1", "kind": "result", "title": "Foot screen", "summary": {"text": "Sensation was reduced."}}]}}

    def test_today_is_the_published_record_time(self):
        self.assertEqual(record_today(self.VIEW), "Tuesday 04 March 2025, 09:07")

    def test_suggestions_come_from_this_patients_record(self):
        terms = [{"pattern": r"HbA1c"}, {"pattern": r"(?:RT-)?PCR"}]
        suggestions = suggested_questions(self.VIEW, terms)
        self.assertIn("When is my next appointment, and how should I prepare?", suggestions)
        self.assertIn("What does my test result mean?", suggestions)
        self.assertIn("What does HbA1c mean?", suggestions)
        self.assertNotIn("What does PCR mean?", suggestions)

    def test_term_suggestion_only_uses_codes_that_stay_as_written(self):
        view = {"as_of": "2026-02-10T10:00:00+02:00", "patient_content": {"events": [
            {"event_id": "e", "summary": {"text": "No antiviral medicine. A PCR test was done."}}]}}
        suggestions = suggested_questions(view, [{"pattern": "antiviral medicine"}, {"pattern": r"PCR(?: test)?"}])
        self.assertIn("What does PCR mean?", suggestions)
        self.assertNotIn("What does antiviral medicine mean?", suggestions)

    def test_no_upcoming_appointment_question_after_it_happened(self):
        view = {**self.VIEW, "as_of": "2025-03-05T09:00:00+02:00"}
        self.assertNotIn("When is my next appointment, and how should I prepare?", suggested_questions(view, []))


class FocusTests(unittest.TestCase):
    def test_question_from_a_card_points_the_assistant_at_that_step(self):
        from pathway_generator.assistant import focus_instruction
        text = focus_instruction({"step_id": "event-abc", "title": "Medicine instructions", "kind": "medicine"}, {"event-abc": "s3"})
        self.assertIn("step s3", text)
        self.assertIn("which item it is about", text)

    def test_word_question_explains_the_word_in_this_record(self):
        from pathway_generator.assistant import focus_instruction
        text = focus_instruction({"term": "COVID-19", "title": "Test result", "step_id": "x"}, {"x": "s1"})
        self.assertIn('"COVID-19"', text)
        self.assertIsNone(focus_instruction(None, {}))


class CareTeamMessageTests(unittest.TestCase):
    def test_nurse_gets_finnish_first_and_the_patients_own_words(self):
        text = care_team_message_text("I still cough. Should I call?", {"finnish": "Yskin yhä. Pitäisikö soittaa?",
                                                                         "source_language": "en", "checked": True})
        self.assertTrue(text.startswith("Potilaan viesti hoitoavustajan kautta:\nYskin yhä."))
        self.assertIn("Alkuperäinen viesti (en):\nI still cough. Should I call?", text)

    def test_unchecked_translation_sends_only_the_original_and_says_so(self):
        text = care_team_message_text("我还在咳嗽", {"finnish": "", "source_language": "", "checked": False})
        self.assertIn("käännöstä ei voitu tarkistaa", text)
        self.assertTrue(text.endswith("我还在咳嗽"))

    def test_finnish_translation_keeps_every_number_and_allows_month_words(self):
        from pathway_generator.assistant import numbers_preserved
        self.assertTrue(numbers_preserved("之前2月6日结束", "päättyi 6. helmikuuta", "ended on 6 February"))
        self.assertTrue(numbers_preserved("Закінчилося 6 лютого", "Päättyi 6.2.", "Ended on 6 February"))
        self.assertTrue(numbers_preserved("Fever 37.8", "Kuume 37,8", "Fever 37.8"))
        self.assertFalse(numbers_preserved("я кашляю", "Yskin 3 päivää", "I have coughed for 3 days"))
        self.assertFalse(numbers_preserved("500 mg", "mg", "mg"))

    def test_finnish_message_is_not_duplicated(self):
        text = care_team_message_text("Yskin yhä.", {"finnish": "Yskin yhä.", "source_language": "fi", "checked": True})
        self.assertEqual(text.count("Yskin yhä."), 1)


class DraftLanguageTests(unittest.TestCase):
    """给医护的草稿整句是患者的语言：照抄的英文普通单词会被找出并整理掉。"""

    def test_english_words_left_in_a_chinese_draft_are_found(self):
        from pathway_generator.assistant import english_leftovers
        self.assertEqual(english_leftovers("记录中的扑热息痛用药 instructions 已于2026年2月6日结束。", "zh"), ["instructions"])
        # 药名、代码大写开头，括号里的机构原名和网址也不算残留。
        self.assertEqual(english_leftovers("扑热息痛（Panadol）PCR 检测，北部健康中心（North Health Centre of the city）", "zh"), [])
        self.assertEqual(english_leftovers("Paracetamol instructions", "en"), [])

    def run_clean(self, draft, fixed):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock
        from pathway_generator import assistant
        calls = []

        class FakeClient:
            def __init__(self, **kwargs):
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

            async def create(self, **kwargs):
                calls.append(kwargs)
                return SimpleNamespace(usage=None, choices=[SimpleNamespace(message=SimpleNamespace(content=fixed))])

            async def close(self):
                pass

        settings = SimpleNamespace(api_key="k", api_base_url=None, api_timeout=5, model="m")
        with mock.patch.object(assistant, "AsyncOpenAI", FakeClient):
            result = asyncio.run(assistant._clean_draft(settings, {"care_team_message": draft, "reply_language": "zh"}))
        return result["care_team_message"], calls

    def test_leftover_english_is_rewritten_in_the_reply_language(self):
        text, calls = self.run_clean("记录中的扑热息痛用药 instructions 已于2026年2月6日结束。",
                                     "记录中的扑热息痛用药说明已于2026年2月6日结束。")
        self.assertEqual(text, "记录中的扑热息痛用药说明已于2026年2月6日结束。")
        self.assertEqual(len(calls), 1)

    def test_rewrite_that_changes_a_number_is_not_used(self):
        draft = "扑热息痛 instructions 已于2026年2月6日结束。"
        text, _ = self.run_clean(draft, "扑热息痛用药说明已于2026年2月7日结束。")
        self.assertEqual(text, draft)

    def test_clean_draft_needs_no_model_call(self):
        text, calls = self.run_clean("我还在咳嗽，现在还能服用扑热息痛吗？", "不应使用")
        self.assertEqual(text, "我还在咳嗽，现在还能服用扑热息痛吗？")
        self.assertEqual(calls, [])


class SlowModelTests(unittest.TestCase):
    """模型服务很慢时：过一会儿同时请第二个模型，谁先开始写就用谁；都不回答时按时报错，不让患者一直等。"""

    def run_stream(self, delays, hedge=0.05, timeout=1.0, errors=(), fail_first=None, retry_delay=None):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock
        from pathway_generator import assistant
        cancelled = []
        failures = dict(fail_first or {})
        calls = []

        class FakeStream:
            def __init__(self, model):
                self.model = model
                self.reply = AssistantReply(kind="general", reply_language="en", answer=f"Answer from {model}")

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            def __aiter__(self):
                return self.events()

            async def events(self):
                try:
                    await asyncio.sleep(delays[self.model])
                except asyncio.CancelledError:
                    cancelled.append(self.model)
                    raise
                calls.append(self.model)
                if self.model in errors:
                    raise RuntimeError("boom")
                if failures.get(self.model, 0) > 0:
                    failures[self.model] -= 1
                    raise RuntimeError("502 upstream")
                yield SimpleNamespace(type="content.delta", snapshot=self.reply.model_dump_json())

            async def get_final_completion(self):
                return SimpleNamespace(usage=None, choices=[SimpleNamespace(message=SimpleNamespace(parsed=self.reply))])

        class FakeClient:
            def __init__(self, **kwargs):
                self.chat = SimpleNamespace(completions=SimpleNamespace(stream=lambda model, **kw: FakeStream(model)))

            async def close(self):
                pass

        async def collect():
            return [event async for event in assistant.answer_stream(settings, {}, [], "en")]

        async def same(settings, result, *args):
            return result

        settings = SimpleNamespace(api_key="k", api_base_url="u", api_timeout=300, model="slow", second_model="fast")
        prep = {"reply_lang": "en", "ui_lang": "en", "request": []}
        retry = retry_delay if retry_delay is not None else assistant.ASSISTANT_RETRY_DELAY_S
        with (mock.patch.object(assistant, "AsyncOpenAI", FakeClient),
              mock.patch.object(assistant, "_prepare", lambda *a, **k: dict(prep)),
              mock.patch.object(assistant, "_finalize", lambda reply, prep: {"reply": reply.answer}),
              mock.patch.object(assistant, "_clean_draft", same),
              mock.patch.object(assistant, "_record_usage", lambda *a, **k: None),
              mock.patch.object(assistant, "ASSISTANT_HEDGE_S", hedge),
              mock.patch.object(assistant, "ASSISTANT_TIMEOUT_S", timeout),
              mock.patch.object(assistant, "ASSISTANT_RETRY_DELAY_S", retry)):
            self.calls = calls
            return asyncio.run(collect()), cancelled

    def test_second_model_answers_when_the_first_is_slow(self):
        events, cancelled = self.run_stream({"slow": 0.5, "fast": 0.01})
        self.assertEqual(events[-1], {"type": "final", "reply": "Answer from fast"})
        self.assertEqual(cancelled, ["slow"])

    def test_quick_first_model_needs_no_second(self):
        events, cancelled = self.run_stream({"slow": 0.01, "fast": 0.01}, hedge=0.3)
        self.assertEqual(events[-1], {"type": "final", "reply": "Answer from slow"})

    def test_first_model_error_switches_at_once(self):
        events, _ = self.run_stream({"slow": 0.0, "fast": 0.01}, hedge=5, errors=("slow",))
        self.assertEqual(events[-1], {"type": "final", "reply": "Answer from fast"})

    def test_brief_outage_of_both_models_is_retried(self):
        """两个模型都先报一次 502：隔几秒重新请求，患者照样得到回答。"""
        events, _ = self.run_stream({"slow": 0.0, "fast": 0.0}, hedge=5, timeout=60,
                                    fail_first={"slow": 1, "fast": 1}, retry_delay=0.01)
        self.assertEqual(events[-1]["type"], "final")

    def test_lasting_outage_still_ends_with_an_error(self):
        """一直报错时，每个模型最多再试两次，然后告诉患者暂时不可用，不无限重试。"""
        with self.assertRaises(RuntimeError):
            self.run_stream({"slow": 0.0, "fast": 0.0}, hedge=5, timeout=60,
                            errors=("slow", "fast"), retry_delay=0.01)
        self.assertEqual(sorted(self.calls), ["fast"] * 3 + ["slow"] * 3)

    def test_gives_up_after_the_time_limit(self):
        with self.assertRaises(RuntimeError):
            self.run_stream({"slow": 5, "fast": 5}, hedge=0.02, timeout=0.1)


if __name__ == "__main__":
    unittest.main()
