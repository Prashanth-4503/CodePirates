"""Issue an administrator invitation from a trusted deployment shell."""
import argparse
import uuid

from . import accounts, notifications, staff, store


def issue_admin_invitation(email, *, workspace=None, workspace_id=None):
    email = accounts.normalized_email(email)
    if accounts.retired_email(email):
        raise ValueError("Use the administrator's own email address.")
    if bool(workspace) == bool(workspace_id):
        raise ValueError("Provide a new workspace name or an existing workspace ID.")

    with store.db() as connection:
        if workspace_id:
            exists = connection.execute(store.sql("""
                SELECT 1 FROM workspaces w LEFT JOIN demo_workspaces d ON d.id = w.id
                WHERE w.id = ? AND d.id IS NULL
            """), (workspace_id,)).fetchone()
            if not exists:
                raise ValueError("The hiring workspace does not exist.")
        else:
            title = workspace.strip()
            if not title or len(title) > 100:
                raise ValueError("Enter a workspace name of up to 100 characters.")
            workspace_id = uuid.uuid4().hex
            connection.execute(store.sql("INSERT INTO workspaces (id, name) VALUES (?, ?)"), (workspace_id, title))
        token, _, expires = staff.mint(connection, workspace_id, email, "admin", None, 86400)
    return token, workspace_id, expires


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("email", help="Verified address of the administrator")
    destination = parser.add_mutually_exclusive_group(required=True)
    destination.add_argument("--workspace", help="Name of a new hiring workspace")
    destination.add_argument("--workspace-id", help="ID of an existing hiring workspace")
    args = parser.parse_args()
    try:
        origin = notifications.app_origin()
        configured_postgres = bool(store.DATABASE_URL)
        store.startup()
        if configured_postgres and not store.DATABASE_URL:
            raise ValueError("The configured PostgreSQL database is unavailable.")
        token, workspace_id, _ = issue_admin_invitation(
            args.email, workspace=args.workspace, workspace_id=args.workspace_id
        )
    except (ValueError, RuntimeError) as error:
        parser.exit(1, str(error) + "\n")
    print(f"Workspace ID {workspace_id}")
    print(origin + "/sign-up#invite=" + token)


if __name__ == "__main__":
    main()
