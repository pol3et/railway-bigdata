def test_templates_do_not_enlarge_remaining_timeout(connection):
    from railway_engine.calculations.templates import PostgresTemplates
    connection.execute("SET statement_timeout = '37ms'")
    with PostgresTemplates(connection)._rows([]):
        assert connection.execute("SHOW statement_timeout").fetchone()[0] == "37ms"
