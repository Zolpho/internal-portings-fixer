import copy
import os
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.encoders import jsonable_encoder

with patch.dict(os.environ, {"API_TOKEN": "test-only-no-live-access"}):
    import app


def original_row(dn=41445208800, row_id=297901):
    return {
        "id": row_id, "country": 41, "prefix": 44, "dn": dn,
        "nrh": 98019, "number_class": 2, "number_is_free": False,
        "reservation_tstamp": datetime(2050, 1, 1),
        "inserted_tstamp": datetime(2014, 3, 17, 11, 28, 10, 109554),
        "product_id": 2, "system_id": 1, "reservation_id": None,
        "inporting_tstamp": None, "nprn": 98019, "outporting_tstamp": None,
        "lastupdated_tstamp": datetime(2025, 6, 9, 18, 30, 19, 38351),
    }


def changed_row(before, target):
    return {**before, **app.ENP_MAP[target], "product_id": 1,
            "number_is_free": False, "reservation_tstamp": app.ENP_RESERVATION,
            "outporting_tstamp": None, "lastupdated_tstamp": datetime(2026, 11, 26)}


class EnpTests(unittest.TestCase):
    def setUp(self):
        self.connection = MagicMock()
        self.connection.__enter__.return_value = self.connection
        self.cursor = MagicMock()
        self.connection.cursor.return_value.__enter__.return_value = self.cursor
        self.pg = patch.object(app, "pg_conn", return_value=self.connection)
        self.factory = self.pg.start()
        self.addCleanup(self.pg.stop)
        self.request = SimpleNamespace(headers={"x-api-token": app.API_TOKEN})

    def execute(self, dry_run=False, target="NXP1", number="0445208800"):
        return app.fix_enp(self.request, app.FixRequest(
            input=number, dry_run=dry_run, enp_target=target))

    def test_all_routing_labels_and_unknown_combinations(self):
        for system, nprn, expected in [
            (None, 98019, "Not assigned"), ("", 0, "Not assigned"),
            ("  ", None, "Not assigned"), (1, 98019, "Porta Talk"),
            (10, 98019, "Porta Wholesale"), (11, None, "Porta Wholesale"),
            (510, 98019, "NXP2"), (500, 98067, "NXP1"),
            (999, 98019, "Inbound calls blocked"),
            (510, 98067, "Unrecognized routing"),
            (500, 98019, "Unrecognized routing"),
            (0, None, "Unrecognized routing"),
        ]:
            with self.subTest(system=system, nprn=nprn):
                self.assertEqual(app.enp_routing_label(system, nprn), expected)

    def test_dry_run_reads_full_actual_row_without_update(self):
        before = original_row()
        self.cursor.fetchall.return_value = [copy.deepcopy(before)]
        result = self.execute(dry_run=True)
        self.assertEqual(result["before"], [before])
        self.assertIsNone(result["after"])
        self.assertIsNone(result["queries"]["after"])
        self.assertFalse(result["verified"])
        self.assertEqual(result["enp_results"][0]["before"]["routing"], "Porta Talk")
        self.assertEqual(result["planned_changes"]["system_id"], 500)
        self.assertEqual(result["planned_changes"]["nprn"], 98067)
        self.assertEqual(self.cursor.execute.call_count, 1)
        sql, params = self.cursor.execute.call_args.args
        self.assertTrue(sql.startswith("SELECT *"))
        self.assertNotIn("FOR UPDATE", sql)
        self.assertEqual(params, (["41445208800"],))
        encoded = jsonable_encoder(result)
        self.assertEqual(encoded["before"][0]["inserted_tstamp"], "2014-03-17T11:28:10.109554")
        self.assertEqual(encoded["enp_results"][0]["before"]["reservation_tstamp"], "2050-01-01T00:00:00")

    def test_live_reads_before_then_updates_then_queries_after_for_all_targets(self):
        for target, system, nprn in [("NXP1", 500, 98067), ("NXP2", 510, 98019), ("Talk", 1, 98019)]:
            with self.subTest(target=target):
                self.cursor.reset_mock()
                before = original_row()
                after = changed_row(before, target)
                self.cursor.fetchall.side_effect = [[before], [{"dn": before["dn"]}], [after]]
                result = self.execute(target=target)
                self.assertEqual(result["before"], [before])
                self.assertEqual(result["after"], [after])
                self.assertEqual(result["updated_dns"], [before["dn"]])
                self.assertTrue(result["verified"])
                self.assertEqual(result["enp_results"][0]["after"]["routing"],
                                 "Porta Talk" if target == "Talk" else target)
                self.assertEqual(result["planned_changes"]["product_id"], 1)
                self.assertEqual(result["after"][0]["product_id"], 1)
                calls = self.cursor.execute.call_args_list
                self.assertEqual(len(calls), 3)
                self.assertIn("FOR UPDATE", calls[0].args[0])
                self.assertTrue(calls[1].args[0].strip().startswith("UPDATE"))
                self.assertEqual(calls[1].args[1], (datetime(2050, 1, 1), system, nprn, [before["id"]]))
                self.assertTrue(calls[2].args[0].startswith("SELECT *"))
                self.assertEqual(calls[2].args[1], ([before["id"]],))

    def test_talk_dry_run_reads_current_row_and_plans_product_one(self):
        before = original_row()
        self.cursor.fetchall.return_value = [before]
        result = self.execute(dry_run=True, target="Talk")
        self.assertEqual(result["enp_target"], "Talk")
        self.assertEqual(result["planned_changes"]["system_id"], 1)
        self.assertEqual(result["planned_changes"]["nprn"], 98019)
        self.assertEqual(result["planned_changes"]["product_id"], 1)
        self.assertEqual(result["before"][0]["product_id"], 2)
        self.assertIsNone(result["after"])
        self.assertEqual(self.cursor.execute.call_count, 1)
        self.assertTrue(self.cursor.execute.call_args.args[0].startswith("SELECT *"))

    def test_missing_number_is_reported_without_update(self):
        for dry in [True, False]:
            with self.subTest(dry=dry):
                self.cursor.reset_mock()
                self.cursor.fetchall.side_effect = None
                self.cursor.fetchall.return_value = []
                result = self.execute(dry_run=dry)
                self.assertEqual(result["missing_dns"], ["41445208800"])
                self.assertEqual(result["updated_dns"], [])
                self.assertEqual(result["enp_results"], [])
                self.assertFalse(any(c.args[0].strip().startswith("UPDATE")
                                     for c in self.cursor.execute.call_args_list))

    def test_range_reports_missing_number_and_updates_only_locked_ids(self):
        before = original_row()
        after = changed_row(before, "NXP1")
        self.cursor.fetchall.side_effect = [[before], [{"dn": before["dn"]}], [after]]
        result = self.execute(number="0445208800-01")
        self.assertEqual(result["missing_dns"], ["41445208801"])
        self.assertEqual(self.cursor.execute.call_args_list[1].args[1][-1], [297901])

    def test_mismatched_readback_exits_transaction_with_error(self):
        before = original_row()
        self.cursor.fetchall.side_effect = [[before], [{"dn": before["dn"]}], [before]]
        with self.assertRaises(app.HTTPException) as caught:
            self.execute()
        self.assertEqual(caught.exception.status_code, 409)
        self.assertIs(self.connection.__exit__.call_args.args[0], app.HTTPException)

    def test_missing_readback_exits_transaction_with_error(self):
        before = original_row()
        self.cursor.fetchall.side_effect = [[before], [{"dn": before["dn"]}], []]
        with self.assertRaises(app.HTTPException):
            self.execute()

    def test_commit_failure_does_not_return_success(self):
        before = original_row()
        self.cursor.fetchall.side_effect = [[before], [{"dn": before["dn"]}], [changed_row(before, "NXP1")]]
        self.connection.__exit__.side_effect = RuntimeError("commit failed")
        with self.assertRaisesRegex(RuntimeError, "commit failed"):
            self.execute()

    def test_before_query_failure_prevents_any_update(self):
        self.cursor.execute.side_effect = RuntimeError("read failed")
        with self.assertRaisesRegex(RuntimeError, "read failed"):
            self.execute()
        self.assertEqual(self.cursor.execute.call_count, 1)

    def test_unauthorized_and_invalid_input_do_not_connect(self):
        self.request.headers = {}
        with self.assertRaises(app.HTTPException):
            self.execute()
        self.factory.assert_not_called()
        self.request.headers = {"x-api-token": app.API_TOKEN}
        with self.assertRaises(app.HTTPException):
            self.execute(number="bad-input")
        self.factory.assert_not_called()


if __name__ == "__main__":
    unittest.main()
