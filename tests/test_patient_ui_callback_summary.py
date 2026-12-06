"""保留联系渠道的源码边界检查，不再约束已经退出的首页套卡结构。

首页时段、责任、唯一下一安排及实际回拨行为由 test_patient_home.cjs
执行正式页面脚本检查；这些技术检查均不替代患者网页体验验收。
"""

from pathlib import Path
import re
import unittest


PATIENT_UI = Path(__file__).parents[1] / "pathway_generator" / "web" / "patient-ui.js"


class PatientNextCallCallbackContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = PATIENT_UI.read_text(encoding="utf-8")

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
        # 回拨按钮已统一由 contactButton 生成；仍然只有在有已发布联系方式时才出现。
        self.assertIn('contactButton(service.label || "Request a callback", activity, service', attachment)


if __name__ == "__main__":
    unittest.main()
