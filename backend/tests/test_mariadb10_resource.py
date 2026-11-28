"""conf/resource mariadb10-db -> SQL (MantisBT's resource as the example)."""
import pytest

from cynthology.mariadb10 import resource_sql

RES = {"admin-account-m10": "root", "admin-pw-m10": "{{wizard_mysql_password_root}}",
       "create-db": {"db-collision": "skip", "db-name": "mantisbt", "flag": "{{wizard_create_db}}"},
       "drop-db-uninst": True, "drop-user-uninst": True,
       "grant-user": {"db-name": "mantisbt", "flag": "{{mysql_grant_user}}", "host": "localhost", "user-name": "mantisbt",
                      "user-pw": "{{wizard_mysql_password_mantisbt}}"}}
W = {"wizard_create_db": "true", "mysql_grant_user": True, "wizard_mysql_password_mantisbt": "p'w"}


def test_install():
    sql = resource_sql(RES, W, "install")
    assert sql[0] == "CREATE DATABASE IF NOT EXISTS `mantisbt`"
    assert "CREATE USER IF NOT EXISTS 'mantisbt'@'localhost' IDENTIFIED BY 'p\\'w'" in sql
    assert "GRANT ALL PRIVILEGES ON `mantisbt`.* TO 'mantisbt'@'localhost'" in sql


def test_upgrade_never_changes_a_password():
    sql = resource_sql(RES, {**W, "wizard_mysql_password_mantisbt": ""}, "upgrade")
    assert not any("ALTER USER" in q or "IDENTIFIED" in q for q in sql)
    assert "CREATE DATABASE IF NOT EXISTS `mantisbt`" in sql


def test_flags_off_and_uninstall():
    assert resource_sql(RES, {"wizard_create_db": "false", "mysql_grant_user": "false"}, "install") == []
    assert resource_sql(RES, W, "uninstall") == ["DROP USER IF EXISTS 'mantisbt'@'localhost'", "DROP DATABASE IF EXISTS `mantisbt`"]


def test_odd_names_refused():
    with pytest.raises(ValueError):
        resource_sql({"create-db": {"db-name": "x`; DROP DATABASE mysql; --", "flag": "true"}}, {}, "install")
