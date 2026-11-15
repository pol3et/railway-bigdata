SELECT pg_temp.expect_error($q$INSERT INTO app.user_account(display_name,platform_role,preferences)
    VALUES('null-theme','admin','{"theme":null}')$q$,'23514');
SELECT pg_temp.expect_error($q$INSERT INTO app.user_account(display_name,platform_role,preferences)
    VALUES('null-density','admin','{"density":null}')$q$,'23514');
SELECT pg_temp.expect_error($q$INSERT INTO app.user_account(display_name,platform_role,preferences)
    VALUES('wrong-width','admin','{"dock_width":-1}')$q$,'23514');
INSERT INTO app.user_account(display_name,platform_role,preferences)
VALUES('valid-preferences','admin','{"theme":"dark","density":"compact","dock_width":360}');
