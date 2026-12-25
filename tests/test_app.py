import unittest

import app as app_module


class JobResultTests(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()
        app_module.STATE["scan"] = {
            "status": "done",
            "job_id": "job-one",
            "progress": None,
            "result": {"rows": [], "as_of": "2026-12-25"},
            "error": None,
        }

    def test_result_for_another_job_is_rejected(self):
        response = self.client.get("/api/result/scan?job_id=job-two")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["status"], "replaced")

    def test_result_for_the_same_job_is_returned(self):
        response = self.client.get("/api/result/scan?job_id=job-one")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["as_of"], "2026-12-25")

    def test_status_for_another_job_is_rejected(self):
        response = self.client.get("/api/status/scan?job_id=job-two")
        self.assertEqual(response.status_code, 409)

    def test_result_without_job_id_is_rejected(self):
        response = self.client.get("/api/result/scan")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["status"], "missing_job_id")

    def test_status_without_job_id_is_rejected_after_a_run(self):
        response = self.client.get("/api/status/scan")
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
