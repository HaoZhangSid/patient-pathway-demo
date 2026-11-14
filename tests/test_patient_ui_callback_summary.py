"""Small source contract checks for the patient next-call callback action.

The patient UI is browser JavaScript and has no separate DOM test runner in
this prototype. These checks protect the important wiring while the browser
walkthrough verifies the rendered result: the summary owns an inline callback
slot, and the slot is populated only after a published contact route exists.
"""

from pathlib import Path
import re
import unittest


PATIENT_UI = Path(__file__).parents[1] / "pathway_generator" / "web" / "patient-ui.js"


class PatientNextCallCallbackContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = PATIENT_UI.read_text(encoding="utf-8")

    def test_next_call_summary_has_an_inline_callback_slot(self):
        match = re.search(
            r"function nextContactSummary\(arrangement\).*?return box;\n  }",
            self.source,
            re.S,
        )
        self.assertIsNotNone(match, "next-call summary function is missing")
        summary = match.group(0)
        self.assertIn('patient-home-next-contact-action', summary)
        self.assertIn('callback.dataset.inlineContact = "true"', summary)
        self.assertIn('callback.dataset.activityId = item.activity_id || ""', summary)

    def test_inline_callback_requires_a_published_contact_route(self):
        match = re.search(
            r"function attachInlineCallbackActions\(\).*?\n  }\n  function showContact",
            self.source,
            re.S,
        )
        self.assertIsNotNone(match, "inline callback attachment function is missing")
        attachment = match.group(0)
        self.assertIn("const service = contactServiceFor(activity);", attachment)
        self.assertIn("if (!service) return;", attachment)
        self.assertIn('button(service.label || "Request a callback"', attachment)

    def test_arrangement_is_not_suppressed_when_home_state_has_no_summary(self):
        match = re.search(
            r"const hasVisibleContactSummary = (.*?);\n\s*const appointment = appointmentCard",
            self.source,
            re.S,
        )
        self.assertIsNotNone(match, "next arrangement contact deduplication is missing")
        expression = match.group(1)
        self.assertIn('["result", "assessment", "care", "waiting", "corrected"]', expression)
        self.assertIn('nextItem.contact?.mode === "phone"', expression)

    def test_corrected_report_keeps_next_contact_in_the_current_patient_panel(self):
        self.assertIn('["assessment", "care", "waiting", "corrected"]', self.source)
        self.assertIn('home.kind === "corrected"', self.source)


if __name__ == "__main__":
    unittest.main()
