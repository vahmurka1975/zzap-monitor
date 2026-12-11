import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.services import jobs  # При необходимости измените по подсказке выше


class RetryErrorsTest(unittest.TestCase):
    def test_retry_removes_errors_and_preserves_no_offers(self):
        with TemporaryDirectory() as tmp, patch.object(jobs, "JOBS_DIR", Path(tmp)):
            job_id = "a" * 32
            (Path(tmp) / job_id).mkdir()

            jobs.save_state({
                "id": job_id,
                "status": "done",
                "total": 3,
                "errors": 2,
                "message": "Были ошибки",
            })
            jobs._rewrite_results(job_id, [
                {"idx": 0, "art": "A001", "status": "ошибка"},
                {"idx": 1, "art": "A002", "status": "нет предложений",
                 "qty": 4, "price_own": 1250, "n_offers": 0},
                {"idx": 2, "art": "A003", "status": "ошибка: таймаут"},
            ])

            # Запоминаем всю строку из CSV, а не только её статус.
            before = jobs.load_results(job_id)
            no_offers_row = before[1]

            jobs.retry_errors(job_id)

            # Обе ошибки больше не отмечены как обработанные.
            # Строка «нет предложений» сохранилась со всеми полями.
            self.assertEqual(jobs.load_results(job_id), [no_offers_row])

            progress = jobs.progress(job_id)
            self.assertEqual(progress["left"], 2)
            self.assertEqual(progress["state"], "stopped")
            self.assertEqual(progress["errors"], 0)
            self.assertEqual(progress["message"], "")


if __name__ == "__main__":
    unittest.main()