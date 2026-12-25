"""What a person may read about the knowledge attached to an agent.

People who can use an agent can't always open what it reads. A library, folder or document that they can't open keeps
its place in the answer without its name, so that the agent still counts as one with knowledge, and saving the agent's
form does not detach what the person saving it can't see."""

from collections.abc import Sequence

from sqlalchemy.orm import Session

from nortpole.access.hierarchy_access import get_user_external_group_ids
from nortpole.db.document_access import get_accessible_documents_by_ids
from nortpole.db.document_set import filter_document_set_ids_by_user_access
from nortpole.db.hierarchy import filter_accessible_hierarchy_node_ids
from nortpole.db.models import User
from nortpole.server.features.persona.models import MinimalPersonaSnapshot, PersonaSnapshot


def hide_closed_knowledge(
    snapshots: Sequence[MinimalPersonaSnapshot | PersonaSnapshot], user: User, db_session: Session, *, saved: bool = False
) -> None:
    """Take out the names of what `user` can't open. Call it after `permissions` are set: only someone who may edit the
    agent gets the ids of closed documents, which their form sends back. An id can be the document's address. `saved` says
    that this is the answer to the person's own save, where no permissions are set."""
    library_ids = {s.id for snapshot in snapshots for s in snapshot.document_sets}
    open_libraries = filter_document_set_ids_by_user_access(db_session, sorted(library_ids), user)
    for snapshot in snapshots:
        snapshot.document_sets = [s if s.id in open_libraries else s.closed() for s in snapshot.document_sets]

    # Folder names are open to everyone in this edition: the filter below lets every folder through.
    full = [s for s in snapshots if isinstance(s, PersonaSnapshot)]
    node_ids = {n.id for snapshot in full for n in snapshot.hierarchy_nodes}
    document_ids = {d.id for snapshot in full for d in snapshot.attached_documents}
    if not node_ids and not document_ids:
        return
    groups = get_user_external_group_ids(db_session, user)
    open_nodes = filter_accessible_hierarchy_node_ids(db_session, sorted(node_ids), user.email, groups, user_id=user.id)
    open_documents = {
        d.id for d in get_accessible_documents_by_ids(db_session, sorted(document_ids), user.email, groups, user_id=user.id)
    }
    for snapshot in full:
        may_edit = saved or snapshot.permissions.get("edit", False)
        snapshot.hierarchy_nodes = [n if n.id in open_nodes else n.closed() for n in snapshot.hierarchy_nodes]
        snapshot.attached_documents = [
            d if d.id in open_documents else d.closed() for d in snapshot.attached_documents if may_edit or d.id in open_documents
        ]
