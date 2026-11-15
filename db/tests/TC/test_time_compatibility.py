"""Re-run T's established clock cases against the full TC migration stack.

T's own fixture intentionally migrates only its original dependency subset.
These aliases preserve its assertions while using TC's real migrated fixtures.
"""
from db.tests.T import test_time as prior

for name, test in vars(prior).items():
    if name.startswith('test_') and callable(test):
        globals()['test_tc_' + name.removeprefix('test_')] = test
