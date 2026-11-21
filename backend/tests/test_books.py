import pytest

from note_taker.books import BookCatalog, BookNotFound
from note_taker.models import Kind


@pytest.fixture
def repo(tmp_path):
    return tmp_path / "clone"


@pytest.fixture
def catalog(data_paths, repo):
    return BookCatalog(data_paths, lambda: repo, lambda: "books")


def write_book(repo, slug, text):
    (repo / "books").mkdir(parents=True, exist_ok=True)
    (repo / "books" / f"{slug}.md").write_text(text, encoding="utf-8")


def test_lists_repo_and_pending_books(catalog, repo):
    write_book(repo, "zen", "---\ntitle: Zen\nauthor: A\nkind: fiction\n---\n\nbody\n")
    catalog.create("Atlas Notes", "River Moss", Kind.non_fiction)
    books = catalog.list()
    assert [(b.slug, b.title, b.pending) for b in books] == [
        ("atlas-notes", "Atlas Notes", True),
        ("zen", "Zen", False),
    ]
    assert books[1].author == "A" and books[1].kind == Kind.fiction


def test_missing_books_dir_and_pending_file_means_no_books(catalog):
    assert catalog.list() == []


def test_create_existing_slug_returns_repo_book(catalog, repo, data_paths):
    write_book(repo, "dawn", "---\ntitle: Dawn\nauthor: Kit\nkind: fiction\n---\n")
    book = catalog.create("Dawn", "Someone Else", Kind.non_fiction)
    assert (book.slug, book.author, book.kind, book.pending) == ("dawn", "Kit", Kind.fiction, False)
    assert not data_paths.pending_books_file.exists()


def test_create_existing_pending_returns_pending_book(catalog):
    first = catalog.create("Dawn", "Kit", Kind.fiction)
    again = catalog.create("Dawn", "Other", Kind.non_fiction)
    assert again == first and first.pending
    assert len(catalog.list()) == 1


def test_pending_visible_across_catalog_instances(catalog, data_paths, repo):
    catalog.create("Dawn", "Kit", Kind.fiction)
    other = BookCatalog(data_paths, lambda: repo, lambda: "books")
    assert [b.slug for b in other.list()] == ["dawn"]
    assert other.get("dawn").pending is True


def test_repo_wins_over_pending_in_list(catalog, repo):
    catalog.create("Dawn", "Kit", Kind.fiction)
    write_book(repo, "dawn", "---\ntitle: Dawn\nkind: fiction\n---\n")
    books = catalog.list()
    assert len(books) == 1 and books[0].pending is False


def test_prune_pending_after_file_exists(catalog, repo, data_paths):
    catalog.create("Dawn", "Kit", Kind.fiction)
    catalog.create("Emma", "Jane", Kind.fiction)
    write_book(repo, "dawn", "---\ntitle: Dawn\nkind: fiction\n---\n")
    catalog.prune_pending()
    assert [b.slug for b in BookCatalog(data_paths, lambda: repo, lambda: "books").list() if b.pending] == ["emma"]


def test_prune_pending_without_pending_file_is_noop(catalog, data_paths):
    catalog.prune_pending()
    assert not data_paths.pending_books_file.exists()


@pytest.mark.parametrize(
    "text",
    [
        "no frontmatter here\n",
        "---\n: : [bad yaml\n---\n",
        "---\ntitle: X\nkind: poetry\n---\n",
        "---\nauthor: nobody\n---\n",
    ],
)
def test_bad_frontmatter_falls_back_to_stem(catalog, repo, text):
    write_book(repo, "my-book", text)
    (book,) = catalog.list()
    assert book.slug == "my-book"
    assert book.kind == Kind.non_fiction
    assert book.title in ("my-book", "X")


def test_bad_frontmatter_title_is_stem_when_unusable(catalog, repo):
    write_book(repo, "my-book", "garbage")
    assert catalog.list()[0].title == "my-book"


def test_non_utf8_book_file_does_not_crash(catalog, repo):
    (repo / "books").mkdir(parents=True)
    (repo / "books" / "bin.md").write_bytes(b"\xff\xfe\x00bad")
    assert catalog.list()[0].title == "bin"


def test_settings_callables_reevaluated(data_paths, tmp_path):
    state = {"repo": tmp_path / "a", "dir": "books"}
    cat = BookCatalog(data_paths, lambda: state["repo"], lambda: state["dir"])
    write_book(tmp_path / "a", "one", "---\ntitle: One\nkind: fiction\n---\n")
    assert [b.slug for b in cat.list()] == ["one"]
    state["repo"] = tmp_path / "b"
    assert cat.list() == []
    (tmp_path / "b" / "notes").mkdir(parents=True)
    (tmp_path / "b" / "notes" / "two.md").write_text("---\ntitle: Two\nkind: fiction\n---\n")
    state["dir"] = "notes"
    assert [b.slug for b in cat.list()] == ["two"]


def test_get_unknown_raises(catalog):
    with pytest.raises(BookNotFound):
        catalog.get("nope")


def test_book_path(catalog, repo):
    assert catalog.book_path("dawn") == repo / "books" / "dawn.md"


BAD_SLUGS = ["..", "../x", "a/b", "", "Dawn", "/etc/passwd", "a--b", "-a", "a-"]


@pytest.mark.parametrize("slug", BAD_SLUGS)
def test_get_rejects_unsafe_slug(catalog, slug):
    with pytest.raises(BookNotFound):
        catalog.get(slug)


@pytest.mark.parametrize("slug", BAD_SLUGS)
def test_book_path_rejects_unsafe_slug(catalog, slug):
    with pytest.raises(ValueError):
        catalog.book_path(slug)


@pytest.mark.parametrize("content", ["{not json", '{"books": [', "[1, 2]", '"str"', '{"books": 5}'])
def test_corrupt_pending_file_is_moved_aside(catalog, data_paths, content):
    data_paths.pending_books_file.write_text(content, encoding="utf-8")
    assert catalog.list() == []
    catalog.prune_pending()
    book = catalog.create("Dawn", "Kit", Kind.fiction)
    assert book.pending
    backup = data_paths.pending_books_file.with_name("pending_books.json.corrupt")
    assert backup.read_text(encoding="utf-8") == content
    assert [b.slug for b in catalog.list()] == ["dawn"]


def test_bad_pending_item_does_not_drop_good_ones(catalog, data_paths):
    data_paths.pending_books_file.write_text(
        '{"books": [{"slug": "emma", "title": "Emma", "kind": "fiction"},'
        ' {"slug": "bad", "title": "Bad", "kind": "poetry"}, 7]}',
        encoding="utf-8",
    )
    catalog.create("Dawn", "Kit", Kind.fiction)
    assert sorted(b.slug for b in catalog.list()) == ["dawn", "emma"]
    catalog.prune_pending()
    assert sorted(b.slug for b in catalog.list()) == ["dawn", "emma"]


def test_list_skips_non_slug_and_non_file_entries(catalog, repo):
    fm = "---\ntitle: T\nkind: fiction\n---\n"
    write_book(repo, "My Book", fm)
    write_book(repo, "Dawn", fm)
    write_book(repo, "", fm)  # a file named ".md"
    (repo / "books" / "x.md").mkdir()
    write_book(repo, "good-one", fm)
    assert [b.slug for b in catalog.list()] == ["good-one"]
