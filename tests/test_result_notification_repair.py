"""已存的检测结果通知被旧规则写反时，启动修复按报告原结果行改正，正确的不动。"""
import json
import unittest

from pathway_generator.store import Store


LINE = ("Respiratory-virus test panel on nasopharyngeal secretion: Influenza A virus detected; "
        "Influenza B virus and COVID-19 virus not detected. Report status: Final.")


class ResultNotificationRepairTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        view = {"patient_summary": {"results": [{"report_id": "report-1", "result_lines": [LINE]}]}}
        with self.store._transaction() as db:
            db.execute("""INSERT INTO patients (patient_id, created_at, updated_at) VALUES ('p', 'x', 'x')""")
            columns = [row[1] for row in db.execute("PRAGMA table_info(published_view_snapshots)")]
            values = {"patient_id": "p", "proposal_id": "pub-1", "view_json": json.dumps(view)}
            for column in columns:
                if column not in values and column != "id":
                    values[column] = "x"
            db.execute(f"INSERT INTO published_view_snapshots ({','.join(values)}) VALUES ({','.join('?' * len(values))})",
                       tuple(values.values()))
            ncols = {row[1]: row for row in db.execute("PRAGMA table_info(patient_notifications)")}
            note = {"patient_id": "p", "notification_id": "n1", "publication_id": "pub-1",
                    "event_id": "report-change:report-1", "body": "Influenza A was not detected.",
                    "target_identity": json.dumps({"type": "report", "report_id": "report-1"})}
            for column, info in ncols.items():
                if column not in note and info[3] and info[4] is None and not info[5]:
                    note[column] = "x" if "TEXT" in (info[2] or "TEXT").upper() else 0
            db.execute(f"INSERT INTO patient_notifications ({','.join(note)}) VALUES ({','.join('?' * len(note))})",
                       tuple(note.values()))

    def body(self):
        with self.store._read() as db:
            return db.execute("SELECT body FROM patient_notifications WHERE notification_id='n1'").fetchone()[0]

    def test_flipped_body_is_repaired_and_repair_is_idempotent(self):
        self.assertEqual(self.store.repair_result_notification_bodies(), 1)
        body = self.body()
        self.assertIn("Influenza A virus was detected", body)
        self.assertNotIn("Influenza A was not detected", body)
        self.assertRegex(body, r"Influenza B.*not detected")
        self.assertEqual(self.store.repair_result_notification_bodies(), 0)


if __name__ == "__main__":
    unittest.main()
