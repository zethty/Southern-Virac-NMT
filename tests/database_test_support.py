from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import database


def configure_isolated_test_database(test_case):
    if database.DATABASE_MODE != "test":
        raise AssertionError("Tests must run in test database mode.")

    temporary_directory = TemporaryDirectory(
        prefix="southern-virac-test-db-",
    )
    database_directory = Path(temporary_directory.name)
    directory_patch = patch.object(
        database,
        "DATABASE_DIR",
        database_directory,
    )
    path_patch = patch.object(
        database,
        "DATABASE_PATH",
        database_directory / "translator_test.db",
    )
    directory_patch.start()
    path_patch.start()

    def restore_database_configuration():
        path_patch.stop()
        directory_patch.stop()
        temporary_directory.cleanup()

    test_case.addClassCleanup(restore_database_configuration)
    database.initialize_database()
    return database.DATABASE_PATH
