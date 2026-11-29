def pytest_configure(config):
    config.addinivalue_line("markers", "temporal: requires an existing Temporal server and RAG_TEMPORAL_TESTS=1")
