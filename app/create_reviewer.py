from getpass import getpass

from app.database import (
    DATABASE_MODE,
    initialize_database,
    create_reviewer
)


# ==========================================
# SECURE REVIEWER ACCOUNT CREATION
# ==========================================

def main():

    print("=" * 50)
    print("SOUTHERN VIRAC TRANSLATOR")
    print("Reviewer Account Creation")
    print("=" * 50)

    print(f"Database mode: {DATABASE_MODE}")

    if DATABASE_MODE == "production":

        confirmation = input(
            "Type PRODUCTION to continue: "
        ).strip()

        if confirmation != "PRODUCTION":
            print("Account creation cancelled.")
            return

    try:

        username = input("Username: ").strip()
        full_name = input("Full name: ").strip()

        password = getpass("Password: ")

        confirm_password = getpass(
            "Confirm password: "
        )

        if password != confirm_password:
            print("Error: Passwords do not match.")
            return

        initialize_database()

        reviewer_id = create_reviewer(
            username=username,
            password=password,
            full_name=full_name
        )

        print("\nReviewer created successfully.")
        print(f"Reviewer ID: {reviewer_id}")
        print(f"Database mode: {DATABASE_MODE}")

    except ValueError as exc:

        print(f"Error: {exc}")

    except (KeyboardInterrupt, EOFError):

        print("\nAccount creation cancelled.")


if __name__ == "__main__":

    main()