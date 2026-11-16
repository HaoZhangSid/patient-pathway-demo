"""一次展示内的纯措辞复用不能绕过数字、条件、状态或否定校验。"""
import ast
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import inspect
from threading import Barrier
import unittest
from unittest.mock import patch

from pathway_generator import extraction as rules


def fact(**changes):
    return dict({
        "fact_id": "same-fact", "text": "The nurse will call if pain returns.",
        "patient_title": "Your nurse call", "patient_text": "The nurse will call you if pain returns.",
        "is_historical": False, "activity_type": "contact", "status": "planned",
        "patient_action": False, "fact_type": "communication", "is_negated": False,
    }, **changes)


class WordingValidationReuseTests(unittest.TestCase):
    def test_declared_inputs_cover_all_core_reads(self):
        tree = ast.parse(inspect.getsource(rules._validated_patient_wording))
        reads, dynamic = set(), []
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "fact"):
                self.assertEqual(node.func.attr, "get", "新增事实读取方式时须同步检查缓存输入")
                argument = node.args[0]
                if isinstance(argument, ast.Constant):
                    reads.add(argument.value)
                else:
                    dynamic.append(ast.unparse(argument))
            if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == "fact":
                self.fail("新增下标读取时须同步检查缓存输入")
        self.assertEqual(dynamic, ["field"])
        outputs = next(node.value for node in tree.body[0].body if isinstance(node, ast.Assign)
                       and any(isinstance(target, ast.Name) and target.id == "result" for target in node.targets))
        reads.update(key.value for key in outputs.keys)
        self.assertEqual(reads, set(rules._WORDING_VALIDATION_FIELDS))

    def test_every_input_change_invalidates_same_fact_id(self):
        variants = {
            "text": "The nurse will call only if pain returns.",
            "patient_title": "Your telephone contact",
            "patient_text": "Your nurse will call if pain returns.",
            "is_historical": True, "activity_type": "care", "status": "completed",
            "patient_action": True, "fact_type": "diagnosis", "is_negated": True,
        }
        @rules.reuse_wording_validation
        def build():
            for item in [fact(), *(fact(**{name: value}) for name, value in variants.items())]:
                expected = original(item)
                self.assertEqual(rules.validated_patient_wording(item), expected)
                self.assertEqual(rules.validated_patient_wording(deepcopy(item)), expected)
        original = rules._validated_patient_wording
        with patch.object(rules, "_validated_patient_wording", wraps=original) as validate:
            build()
        self.assertEqual(validate.call_count, 10)

    def test_first_and_cached_results_are_independent_even_after_rejection(self):
        valid = fact()
        rejected = fact(text="Attend at 10:00.", patient_title="Visit 11:00", patient_text="Attend at 11:00.")
        @rules.reuse_wording_validation
        def build():
            first = rules.validated_patient_wording(valid)
            first["patient_text"] = None
            hit = rules.validated_patient_wording(valid)
            self.assertEqual(hit["patient_text"], valid["patient_text"])
            hit["patient_title"] = "Changed by caller"
            self.assertEqual(rules.validated_patient_wording(valid)["patient_title"], valid["patient_title"])
            self.assertEqual(rules.validated_patient_wording(rejected), {"patient_title": None, "patient_text": None})
            self.assertEqual(rules.validated_patient_wording(rejected), {"patient_title": None, "patient_text": None})
        with patch.object(rules, "_validated_patient_wording", wraps=rules._validated_patient_wording) as validate:
            build()
        self.assertEqual(validate.call_count, 2)

    def test_numbers_negation_conditions_history_and_medication_still_reject(self):
        variants = [
            fact(text="Attend at 10:00.", patient_text="Attend at 11:00."),
            fact(text="No fever was reported.", patient_text="Fever was reported."),
            fact(text="Call only if pain returns.", patient_text="Call now."),
            fact(text="Earlier symptoms were reported.", patient_text="You have symptoms.", is_historical=True),
            fact(text="A fracture is possible.", patient_text="You have a fracture.", fact_type="diagnosis", status="suspected"),
            fact(text="Take 5 mg daily.", patient_text="Use 5 mg daily.", activity_type="medication"),
        ]
        @rules.reuse_wording_validation
        def build():
            for item in variants:
                self.assertIsNone(rules.validated_patient_wording(item)["patient_text"])
                self.assertIsNone(rules.validated_patient_wording(item)["patient_text"])
            instruction = fact(text="Take water.", patient_text="Take water.", activity_type="care")
            self.assertEqual(rules.validated_patient_wording(instruction)["patient_text"], "Take water.")
            instruction["status"] = "completed"
            self.assertIsNone(rules.validated_patient_wording(instruction)["patient_text"])
            instruction["patient_action"] = True
            self.assertEqual(rules.validated_patient_wording(instruction)["patient_text"], "Take water.")
        build()

    def test_scope_ends_normally_and_after_error_and_direct_calls_do_not_reuse(self):
        @rules.reuse_wording_validation
        def build(fail=False):
            rules.validated_patient_wording(fact())
            rules.validated_patient_wording(fact())
            if fail:
                raise RuntimeError("interrupted")
        with patch.object(rules, "_validated_patient_wording", wraps=rules._validated_patient_wording) as validate:
            build()
            build()
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                build(True)
            rules.validated_patient_wording(fact())
            rules.validated_patient_wording(fact())
        self.assertEqual(validate.call_count, 5)
        self.assertIsNone(rules._WORDING_VALIDATION_SCOPE.get())

    def test_simultaneous_builds_do_not_share_validation_results(self):
        barrier = Barrier(2)
        @rules.reuse_wording_validation
        def build():
            first = rules.validated_patient_wording(fact())
            barrier.wait(5)
            first["patient_text"] = "Caller edit"
            return rules.validated_patient_wording(fact())
        with patch.object(rules, "_validated_patient_wording", wraps=rules._validated_patient_wording) as validate:
            with ThreadPoolExecutor(max_workers=2) as pool:
                first, second = pool.submit(build), pool.submit(build)
                self.assertEqual(first.result(5), second.result(5))
        self.assertEqual(validate.call_count, 2)

    def test_bounds_and_nonprimitive_values_only_bypass_reuse(self):
        @rules.reuse_wording_validation
        def repeat(item):
            self.assertEqual(rules.validated_patient_wording(item), original(item))
            self.assertEqual(rules.validated_patient_wording(item), original(item))
        original = rules._validated_patient_wording
        for limit, value, item in (
                ("_WORDING_VALIDATION_MAX_ENTRIES", 0, fact()),
                ("_WORDING_VALIDATION_MAX_BYTES", 1, fact()),
                ("_WORDING_VALIDATION_MAX_ITEM_BYTES", 1, fact()),
                ("_WORDING_VALIDATION_MAX_ENTRIES", 4096, fact(patient_title=[]))):
            with self.subTest(limit=limit, item=item):
                with patch.object(rules, limit, value), patch.object(rules, "_validated_patient_wording", wraps=original) as validate:
                    repeat(item)
                self.assertEqual(validate.call_count, 2)

    def test_equal_values_of_different_types_cannot_share_key(self):
        @rules.reuse_wording_validation
        def build():
            for value in (True, 1):
                item = fact(text=value, patient_title=None, patient_text=None)
                rules.validated_patient_wording(item)
                rules.validated_patient_wording(item)
        with patch.object(rules, "_validated_patient_wording", wraps=rules._validated_patient_wording) as validate:
            build()
        self.assertEqual(validate.call_count, 2)

    def test_full_cache_keeps_existing_entry_and_validates_new_values_each_time(self):
        first, second = fact(), fact(patient_title="Another contact")
        @rules.reuse_wording_validation
        def build():
            rules.validated_patient_wording(first)
            rules.validated_patient_wording(second)
            rules.validated_patient_wording(first)
            rules.validated_patient_wording(second)
            self.assertEqual(len(rules._WORDING_VALIDATION_SCOPE.get()["values"]), 1)
        with patch.object(rules, "_WORDING_VALIDATION_MAX_ENTRIES", 1):
            with patch.object(rules, "_validated_patient_wording", wraps=rules._validated_patient_wording) as validate:
                build()
        self.assertEqual(validate.call_count, 3)


if __name__ == "__main__":
    unittest.main()
