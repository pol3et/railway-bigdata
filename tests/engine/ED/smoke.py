"""Docker entry point: real shared PostgreSQL, isolated databases per case."""

import subprocess
import sys

CASES = {
    "eligibility": [
        "tests/engine/ED/test_quality.py",
        "db/tests/ED/test_permissions.py::test_python_sql_policy_parity",
        "db/tests/ED/test_permissions.py::test_historical_projection_matches_admin_and_serving",
    ],
    "publication": [
        "db/tests/ED/test_permissions.py::test_direct_cli_claim_leaves_other_queued_comparisons_untouched",
        "db/tests/ED/test_permissions.py::test_comparison_publishes_real_shadow_rows_and_registered_trace",
        "db/tests/ED/test_permissions.py::test_failed_readers_still_register_failure_trace",
        "db/tests/ED/test_permissions.py::test_two_identical_writers_have_one_durable_cell",
        "db/tests/ED/test_permissions.py::test_each_reader_cell_kept_separately_and_duplicate_noop",
        "db/tests/ED/test_permissions.py::test_policy_and_reader_writer_permissions",
    ],
    "labels": [
        "tests/engine/ED/test_labels.py",
        "db/tests/ED/test_permissions.py::test_blind_bundle_and_return_use_registered_review_port",
        "-k",
        "not offline",
    ],
    "retrieval": ["tests/engine/ED/test_retrieval.py"],
    "cancellation": [
        "db/tests/ED/test_permissions.py::test_cancel_timeout_save_roll_back_rows_and_result",
        "tests/engine/ED/test_jobs.py",
    ],
}
if __name__ == "__main__":
    raise SystemExit(
        subprocess.call(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                *CASES[sys.argv[1]],
            ]
        )
    )
