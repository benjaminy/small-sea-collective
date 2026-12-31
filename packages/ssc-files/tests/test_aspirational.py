"""
Scenario tests for the Small Sea Collective Files.

These cover the multi-participant workflows that exercise the most
important end-to-end behavior:

  1. Registry propagation — Bob discovers a niche via the shared registry
     without Alice telling him its name out-of-band.

  2. Concurrent registry additions — Alice and Bob each create a niche
     independently; after cross-pulling registries both see all niches.

  3. Full join flow — Bob starts with an empty files, pulls the registry,
     discovers a niche, pulls the niche content, adds a checkout, reads
     Alice's files and contributes back.

Note: each niche has at most one checkout per device. Add/remove is the
supported workflow for relocating a checkout.
"""
import functools
import anyio
from test_support import local_files_signer


import pathlib

import pytest
from cod_sync.store import LocalFolderStore
from ssc_files.files import (
    FilesMaterializationContext,
    add_checkout,
    create_niche,
    fetch_niche,
    get_checkout,
    init_files,
    list_niches,
    materialize_team,
    merge_niche,
    publish,
    pull_niche,
    pull_registry,
    push_niche,
    push_registry,
    remove_checkout,
)

ALICE = "aa" * 16
BOB = "bb" * 16
TEAM_NAME = "Collab"
TEAM_ID = "11" * 16


def _team(participant_hex):
    return FilesMaterializationContext(participant_hex, TEAM_ID, "22" * 16, TEAM_NAME)


# --- Helpers ---


def setup_files(playground, name, participant_hex):
    """Create an empty files for a participant. Returns files_root."""
    root = playground / f"files-{name}"
    init_files(str(root), participant_hex)
    materialize_team(str(root), _team(participant_hex))
    return root


def write(path, filename, content):
    (path / filename).parent.mkdir(parents=True, exist_ok=True)
    (path / filename).write_text(content)


def read(path, filename):
    return (path / filename).read_text()


def exists(path, filename):
    return (path / filename).exists()


# --- Tests ---


def test_registry_propagation(playground_dir):
    """Bob discovers a niche via the shared registry.

    Alice creates a niche and pushes her registry. Bob pulls the registry
    and sees the niche without Alice telling him its name out-of-band.
    After pulling the niche content, Bob can add a checkout and read the
    files Alice published.
    """
    playground = pathlib.Path(playground_dir)
    alice_reg_cloud = playground / "cloud-alice-registry"
    alice_niche_cloud = playground / "cloud-alice-docs"
    alice_reg_cloud.mkdir()
    alice_niche_cloud.mkdir()

    # Alice creates a files, a niche, writes a file, and pushes everything
    alice_root = setup_files(playground, "alice", ALICE)
    create_niche(str(alice_root), ALICE, _team(ALICE), "docs", signer=local_files_signer(_team(ALICE)))

    alice_co = playground / "checkout-alice-docs"
    add_checkout(str(alice_root), ALICE, _team(ALICE), "docs", str(alice_co))

    write(alice_co, "readme.txt", "Hello from Alice.\n")
    publish(str(alice_root), ALICE, _team(ALICE), "docs", str(alice_co), message="initial commit", signer=local_files_signer(_team(ALICE)))

    anyio.run(functools.partial(push_registry, str(alice_root), ALICE, _team(ALICE), LocalFolderStore(str(alice_reg_cloud)), signer=local_files_signer(_team(ALICE))))
    anyio.run(functools.partial(push_niche, str(alice_root), ALICE, _team(ALICE), "docs", LocalFolderStore(str(alice_niche_cloud)), signer=local_files_signer(_team(ALICE))))

    # Bob starts with an empty files and pulls only the registry
    bob_root = setup_files(playground, "bob", BOB)
    anyio.run(functools.partial(pull_registry, str(bob_root), BOB, _team(BOB), LocalFolderStore(str(alice_reg_cloud)), signer=local_files_signer(_team(BOB))))

    niches = list_niches(str(bob_root), BOB, _team(BOB))
    niche_names = [n["name"] for n in niches]
    assert "docs" in niche_names, "Bob should discover the 'docs' niche via the registry"

    # Bob joins the niche: fetch → attach checkout → merge (3-step join flow).
    # Fetch parks Alice's content under a peer ref without advancing HEAD.
    # add_checkout then creates an empty checkout. merge_niche integrates the
    # parked ref and refreshes the checkout with Alice's files.
    anyio.run(functools.partial(fetch_niche, str(bob_root), BOB, _team(BOB), "docs", ALICE, LocalFolderStore(str(alice_niche_cloud)), signer=local_files_signer(_team(BOB))))

    bob_co = playground / "checkout-bob-docs"
    add_checkout(str(bob_root), BOB, _team(BOB), "docs", str(bob_co))
    anyio.run(functools.partial(merge_niche, str(bob_root), BOB, _team(BOB), "docs", ALICE, signer=local_files_signer(_team(BOB))))

    assert exists(bob_co, "readme.txt"), "Bob's checkout should contain Alice's file"
    assert read(bob_co, "readme.txt") == "Hello from Alice.\n"


def test_concurrent_registry_additions(playground_dir):
    """Alice and Bob each add a niche after pulling from a shared seed.

    The supported workflow: one participant seeds the registry first;
    others pull it before adding anything. Everyone shares a common
    history so cross-pulls are clean merges.

    Two participants independently bootstrapping separate registries
    and then cross-pulling is not supported (produces unrelated histories).
    """
    playground = pathlib.Path(playground_dir)
    seed_cloud = playground / "cloud-seed-registry"
    alice_reg_cloud = playground / "cloud-alice-registry"
    bob_reg_cloud = playground / "cloud-bob-registry"
    seed_cloud.mkdir()
    alice_reg_cloud.mkdir()
    bob_reg_cloud.mkdir()

    # Alice seeds the registry with an initial niche, pushes to seed cloud
    alice_root = setup_files(playground, "alice", ALICE)
    seed_id = create_niche(str(alice_root), ALICE, _team(ALICE), "seed", signer=local_files_signer(_team(ALICE)))
    anyio.run(functools.partial(push_registry, str(alice_root), ALICE, _team(ALICE), LocalFolderStore(str(seed_cloud)), signer=local_files_signer(_team(ALICE))))

    # Bob pulls from seed cloud before adding anything — establishes common history
    bob_root = setup_files(playground, "bob", BOB)
    anyio.run(functools.partial(pull_registry, str(bob_root), BOB, _team(BOB), LocalFolderStore(str(seed_cloud)), signer=local_files_signer(_team(BOB))))

    # Now both add their own niches on top of the shared history
    photos_id = create_niche(str(alice_root), ALICE, _team(ALICE), "photos", signer=local_files_signer(_team(ALICE)))
    receipts_id = create_niche(str(bob_root), BOB, _team(BOB), "receipts", signer=local_files_signer(_team(BOB)))

    anyio.run(functools.partial(push_registry, str(alice_root), ALICE, _team(ALICE), LocalFolderStore(str(alice_reg_cloud)), signer=local_files_signer(_team(ALICE))))
    anyio.run(functools.partial(push_registry, str(bob_root), BOB, _team(BOB), LocalFolderStore(str(bob_reg_cloud)), signer=local_files_signer(_team(BOB))))

    # Cross-pull registries — clean merge because of the common seed history
    anyio.run(functools.partial(pull_registry, str(alice_root), ALICE, _team(ALICE), LocalFolderStore(str(bob_reg_cloud)), signer=local_files_signer(_team(ALICE))))
    anyio.run(functools.partial(pull_registry, str(bob_root), BOB, _team(BOB), LocalFolderStore(str(alice_reg_cloud)), signer=local_files_signer(_team(BOB))))

    alice_niches = {n["name"] for n in list_niches(str(alice_root), ALICE, _team(ALICE))}
    bob_niches = {n["name"] for n in list_niches(str(bob_root), BOB, _team(BOB))}

    assert "photos" in alice_niches
    assert "receipts" in alice_niches, "Alice should see Bob's niche after registry merge"
    assert alice_niches == bob_niches, "Both participants should converge to the same registry"


def test_one_checkout_per_niche(playground_dir):
    """Each niche has at most one checkout on a device.

    Adding a second checkout raises DuplicateCheckoutError. To relocate a
    checkout, the user must remove the existing one first.
    """
    import pytest
    from ssc_files.files import DuplicateCheckoutError

    playground = pathlib.Path(playground_dir)

    alice_root = setup_files(playground, "alice", ALICE)
    create_niche(str(alice_root), ALICE, _team(ALICE), "notes", signer=local_files_signer(_team(ALICE)))

    checkout_a = playground / "checkout-a"
    checkout_b = playground / "checkout-b"

    add_checkout(str(alice_root), ALICE, _team(ALICE), "notes", str(checkout_a))
    assert get_checkout(str(alice_root), ALICE, _team(ALICE), "notes") == str(checkout_a)

    write(checkout_a, "ideas.txt", "Build something useful.\n")
    publish(str(alice_root), ALICE, _team(ALICE), "notes", str(checkout_a), message="add ideas", signer=local_files_signer(_team(ALICE)))

    # Second attach is refused
    with pytest.raises(DuplicateCheckoutError):
        add_checkout(str(alice_root), ALICE, _team(ALICE), "notes", str(checkout_b))

    # Remove and re-attach at a new location
    remove_checkout(str(alice_root), ALICE, _team(ALICE), "notes", str(checkout_a))
    assert get_checkout(str(alice_root), ALICE, _team(ALICE), "notes") is None

    add_checkout(str(alice_root), ALICE, _team(ALICE), "notes", str(checkout_b))
    assert get_checkout(str(alice_root), ALICE, _team(ALICE), "notes") == str(checkout_b)
    assert exists(checkout_b, "ideas.txt"), "new checkout should reflect committed content"


def test_full_join_flow(playground_dir):
    """Bob starts with an empty files and joins an existing team niche.

    The join flow is:
      1. Pull registry  → discover what niches exist
      2. Pull niche     → get the content
      3. Add checkout   → link to a local directory
      4. Read files     → see Alice's work

    No out-of-band niche name is needed; the registry carries it.
    Bob then adds his own file, and Alice pulls it back.
    """
    playground = pathlib.Path(playground_dir)
    alice_reg_cloud = playground / "cloud-alice-registry"
    alice_niche_cloud = playground / "cloud-alice-docs"
    bob_niche_cloud = playground / "cloud-bob-docs"
    alice_reg_cloud.mkdir()
    alice_niche_cloud.mkdir()
    bob_niche_cloud.mkdir()

    # Alice sets up the team
    alice_root = setup_files(playground, "alice", ALICE)
    docs_id = create_niche(str(alice_root), ALICE, _team(ALICE), "docs", signer=local_files_signer(_team(ALICE)))

    alice_co = playground / "checkout-alice"
    add_checkout(str(alice_root), ALICE, _team(ALICE), docs_id, str(alice_co))

    write(alice_co, "guide.txt", "Getting started.\n")
    publish(str(alice_root), ALICE, _team(ALICE), docs_id, str(alice_co), message="add guide", signer=local_files_signer(_team(ALICE)))

    anyio.run(functools.partial(push_registry, str(alice_root), ALICE, _team(ALICE), LocalFolderStore(str(alice_reg_cloud)), signer=local_files_signer(_team(ALICE))))
    anyio.run(functools.partial(push_niche, str(alice_root), ALICE, _team(ALICE), docs_id, LocalFolderStore(str(alice_niche_cloud)), signer=local_files_signer(_team(ALICE))))

    # Bob joins from scratch — empty files, no prior knowledge of niche names
    bob_root = setup_files(playground, "bob", BOB)

    anyio.run(functools.partial(pull_registry, str(bob_root), BOB, _team(BOB), LocalFolderStore(str(alice_reg_cloud)), signer=local_files_signer(_team(BOB))))
    discovered = [n["name"] for n in list_niches(str(bob_root), BOB, _team(BOB))]
    assert "docs" in discovered

    # 3-step join flow: fetch → attach checkout → merge
    anyio.run(functools.partial(fetch_niche, str(bob_root), BOB, _team(BOB), docs_id, ALICE, LocalFolderStore(str(alice_niche_cloud)), signer=local_files_signer(_team(BOB))))

    bob_co = playground / "checkout-bob"
    add_checkout(str(bob_root), BOB, _team(BOB), docs_id, str(bob_co))
    anyio.run(functools.partial(merge_niche, str(bob_root), BOB, _team(BOB), docs_id, ALICE, signer=local_files_signer(_team(BOB))))

    assert exists(bob_co, "guide.txt")
    assert read(bob_co, "guide.txt") == "Getting started.\n"

    # Bob contributes back
    write(bob_co, "bob_notes.txt", "My contribution.\n")
    publish(str(bob_root), BOB, _team(BOB), docs_id, str(bob_co), message="add bob_notes", signer=local_files_signer(_team(BOB)))
    anyio.run(functools.partial(push_niche, str(bob_root), BOB, _team(BOB), docs_id, LocalFolderStore(str(bob_niche_cloud)), signer=local_files_signer(_team(BOB))))

    anyio.run(functools.partial(pull_niche, str(alice_root), ALICE, _team(ALICE), docs_id, LocalFolderStore(str(bob_niche_cloud)), signer=local_files_signer(_team(ALICE))))
    assert exists(alice_co, "bob_notes.txt"), "Alice should see Bob's contribution after pull"
    assert read(alice_co, "bob_notes.txt") == "My contribution.\n"
