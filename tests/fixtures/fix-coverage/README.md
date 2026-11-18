# Requested-output regression evidence

`recorded.json` retains canonical Asks from the 18 November QA run 3 and public
checked widget cells. QA021, QA031 and QA036 reuse the existing run-2 cell capture
in `fix-plan/recorded.json`; the new Asks are from run 3. Duplicate chart/table
rows are deduplicated by the test publisher. Evidence IDs are freshly generated
in a disposable database. No hosted model, demo service or production database
is used by these tests.

QA004 and QA012 retain both the invalid unit declaration and its recorded repair;
the scripted QA012 correction supplies the catalogue code instead of erasing the
unit. QA020's actual terminal reason is PARTIAL_COVERAGE, not REQUEST_COVERAGE.
It guards named-group binding and rank wording separately from missing data.

QA021/036/058 use explicit test annotations for the percentage-growth requests,
then replay the missing calculation and a corrected branch through scripted
providers. QA058 reconstructs its follow-up from the saved initial Ask plus the
recorded patch, retaining both questions as origin evidence. QA021's correction
also replaces its unregistered cohort default and its unnecessary annual default
with verbatim origins already present in the question. No production code reads
these annotations or matches questions against case IDs.

The new QA021 repair-loop test republishes the first eight captured country
codes to bound its provenance write below the unchanged producer lease. The
recorded Ask still selects all reporting countries in that test database. The
existing #152 full-cohort numeric replay remains unchanged and checks its exact
top-five winners. A full-cohort repair-loop attempt is retained in lane evidence
with its lease cancellation; it is not reported as a successful run.

These tests establish structural coverage, repair fidelity, checked numbers and
presentation. They do not prove hosted-model understanding, a QA-bank score, or
complete coverage of the live catalogue.
