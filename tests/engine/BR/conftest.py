"""Use path-derived module names for unit and database suites with shared basenames."""
def pytest_configure(config):
    config.option.importmode = 'importlib'
