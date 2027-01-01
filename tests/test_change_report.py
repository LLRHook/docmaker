"""Offline checks of the CLI report against actual vault contents."""

import json
import os
from inspect import signature
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from click.testing import CliRunner

from docmaker.cli import main
from docmaker.crawler import FileCrawler
from docmaker.parser.registry import get_parser_registry


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    repo = tmp_path / "fiction"
    repo.mkdir()
    return repo, tmp_path / "vault"


def put(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    # Exercise the trusted-stat path without relying on sleeps.
    os.utime(path, (1600000000, 1600000000))
    return path


def generate(repo, vault, *options):
    # Click 8.1 defaults to mixing progress into captured stdout.
    runner = (
        CliRunner(mix_stderr=False)
        if "mix_stderr" in signature(CliRunner).parameters
        else CliRunner()
    )
    args = ["generate", str(repo), "-o", str(vault), "--no-llm", *options]
    return runner.invoke(main, args)


def report(repo, vault, *options):
    result = generate(repo, vault, "--incremental", "--changes", *options)
    assert result.exit_code == 0, (result.output, result.exception)
    data = json.loads(result.stdout)
    assert all(
        not Path(name).anchor and ".." not in Path(name).parts and "\\" not in name
        for group in data.values()
        for names in group.values()
        for name in names
    )
    assert "Markdown pages:" in result.stderr
    docs = data["docs"]
    assert not set(docs["written"]).intersection(docs["reused"])
    assert not set(docs["removed"]).intersection(docs["reused"] + docs["written"])
    for path in docs["written"] + docs["reused"]:
        assert (vault / path).is_file()
    for path in docs["removed"]:
        assert not (vault / path).exists()
    return data


def test_changes_is_opt_in_and_requires_incremental(project):
    repo, vault = project
    put(repo / "app.py", "class Note: pass\n")
    invalid = generate(repo, vault, "--full", "--changes")
    assert invalid.exit_code == 2
    assert "--changes requires --incremental" in invalid.output
    assert not vault.exists()
    full = generate(repo, vault)
    assert full.exit_code == 0 and "Generated" in full.stdout
    noop = generate(repo, vault, "--incremental")
    assert noop.exit_code == 0 and "All files are up to date." in noop.stdout
    assert '"sources"' not in noop.stdout
    assert report(repo, vault)["docs"]["reused"] == ["MOC - app.md", "app.md", "index.md"]


def test_nested_ignored_and_literal_paths_one_walk_per_run(project):
    repo, vault = project
    put(repo / ".gitignore", "omitted/\n")
    put(repo / "src/omitted/deep/ignored.py", "pass\n")
    put(repo / "src/node_modules/noise.js", "let skip = true;\n")
    put(repo / "tests/specimen.py", "pass\n")
    name = "src/space [red]/[draft] café #1 (a+b)"
    source = put(repo / (name + ".py"), "def card(): return 1\n")
    with patch("os.walk", wraps=os.walk) as walk:
        first = report(repo, vault)
        assert walk.call_count == 1
    assert first["sources"] == {
        "added": [name + ".py", "tests/specimen.py"],
        "modified": [],
        "removed": [],
        "unchanged": [],
    }
    assert first["docs"]["reused"] == []
    assert len(first["docs"]["written"]) == 3
    page = vault / (name + ".md")
    text = page.read_text(encoding="utf-8")
    metadata = yaml.safe_load(text.split("---\n")[1])
    assert metadata["title"] == source.stem
    assert metadata["path"] == name + ".py"
    moc = page.with_name(f"MOC - {source.stem}.md").read_text(encoding="utf-8")
    assert "%5Bdraft%5D%20caf%C3%A9%20%231%20%28a%2Bb%29.md" in moc
    assert yaml.safe_load(moc.split("---\n")[1])["package"] == source.stem

    cache = repo / ".docmaker_cache.json"
    before = cache.read_bytes()
    with (
        patch("os.walk", wraps=os.walk) as walk,
        patch.object(FileCrawler, "_compute_hash", side_effect=AssertionError),
        patch.object(get_parser_registry(), "parse", side_effect=AssertionError),
    ):
        second = report(repo, vault)
        assert walk.call_count == 1
    assert second["sources"]["unchanged"] == first["sources"]["added"]
    assert second["docs"] == {"written": [], "removed": [], "reused": first["docs"]["written"]}
    assert cache.read_bytes() == before


def test_edit_reuses_overviews_and_refreshes_links(project):
    repo, vault = project
    put(repo / "pkg/Card.java", "package atlas; public class Card {}\n")
    source = put(repo / "pkg/Desk.java", "package atlas; import atlas.Card; public class Desk {}\n")
    initial = report(repo, vault)
    index = vault / "index.md"
    original = index.read_bytes()
    put(source, "package atlas; import atlas.Card; public class Desk { int count; }\n")
    registry = get_parser_registry()
    with patch.object(registry, "parse", wraps=registry.parse) as parse:
        edited = report(repo, vault)
        assert parse.call_count == 1
    assert edited["sources"]["modified"] == ["pkg/Desk.java"]
    assert edited["docs"]["written"] == ["pkg/Desk.md"]
    assert edited["docs"]["reused"] == ["index.md", "pkg/Card.md", "pkg/MOC - atlas.md"]
    assert index.read_bytes() == original

    put(source, "package atlas; public class Desk {}\n")
    updated = report(repo, vault)
    assert updated["sources"]["unchanged"] == ["pkg/Card.java"]
    assert updated["docs"]["written"] == ["pkg/Card.md", "pkg/Desk.md"]
    assert "[[Desk]]" not in (vault / "pkg/Card.md").read_text(encoding="utf-8")
    assert report(repo, vault)["docs"]["reused"] == initial["docs"]["written"]


def test_rename_ignore_and_remove_final_source(project):
    repo, vault = project
    old = put(repo / "old/Card.py", "class Card: pass\n")
    put(repo / "temp/Drop.py", "class Drop: pass\n")
    first = report(repo, vault)
    keep = put(vault / "notes.md", "unmanaged\n")
    new = repo / "next/level/Card (v2).py"
    new.parent.mkdir(parents=True)
    old.rename(new)
    put(repo / ".gitignore", "temp/\n")
    moved = report(repo, vault)
    assert moved["sources"]["added"] == ["next/level/Card (v2).py"]
    assert moved["sources"]["removed"] == ["old/Card.py", "temp/Drop.py"]
    assert moved["docs"]["removed"] == sorted(set(first["docs"]["written"]) - {"index.md"})
    assert moved["docs"]["written"] == [
        "index.md",
        "next/level/Card (v2).md",
        "next/level/MOC - Card (v2).md",
    ]
    new.unlink()
    empty = report(repo, vault)
    assert empty["docs"] == {"written": [], "reused": [], "removed": moved["docs"]["written"]}
    assert report(repo, vault)["docs"]["removed"] == []
    assert keep.read_text(encoding="utf-8") == "unmanaged\n"


def test_missing_pages_repaired_from_cached_symbols_and_legacy_metadata(project):
    repo, vault = project
    put(repo / "lib/item.py", "class Item: pass\n")
    first = report(repo, vault)
    cache = repo / ".docmaker_cache.json"
    data = json.loads(cache.read_bytes())
    del data["overview_hashes"]
    cache.write_text(json.dumps(data), encoding="utf-8")
    assert report(repo, vault)["docs"]["reused"] == first["docs"]["written"]
    (vault / "lib/item.md").unlink()
    with patch.object(get_parser_registry(), "parse", side_effect=AssertionError):
        rebuilt = report(repo, vault)
        assert rebuilt["docs"]["written"] == first["docs"]["written"]
        (vault / "index.md").unlink()
        assert report(repo, vault)["docs"]["written"] == ["index.md"]
        (vault / "lib/item.md").unlink()
        assert report(repo, vault)["docs"]["written"] == ["lib/item.md"]


def test_output_switch_and_flat_layout_keep_cache_ownership(project):
    repo, vault = project
    source = put(repo / "pkg/Tile.py", "class Tile: pass\n")
    put(repo / "other.py", "class Other: pass\n")
    report(repo, vault)
    config = put(
        repo / "flat.yaml", "output:\n  mirror_source_structure: false\n  generate_moc: false\n"
    )
    with patch.object(get_parser_registry(), "parse", side_effect=AssertionError):
        flat = report(repo, vault, "-c", str(config))
    assert flat["docs"]["written"] == ["Tile.md", "index.md", "other.md"]
    assert "pkg/Tile.md" in flat["docs"]["removed"]
    other = vault.parent / "different"
    keep = put(other / "Tile.md", "independent\n")
    source.unlink()
    switched = report(repo, other)
    assert switched["docs"]["removed"] == []
    assert switched["docs"]["reused"] == []
    assert keep.read_text(encoding="utf-8") == "independent\n"
    assert (vault / "Tile.md").is_file()


def test_endpoint_reuse_then_cleanup_without_deleting_unmanaged_pages(project):
    repo, vault = project
    source = put(
        repo / "api/Read.java",
        "package atlas; @RestController public class Read {"
        ' @GetMapping("/cards") public int cards() { return 1; } }',
    )
    other = put(repo / "lib/box.py", "class Box: pass\n")
    first = report(repo, vault)
    assert "endpoints.md" in first["docs"]["written"]
    put(other, "class Box:\n    count = 3\n")
    assert "endpoints.md" in report(repo, vault)["docs"]["reused"]
    source.unlink()
    assert "endpoints.md" in report(repo, vault)["docs"]["removed"]
    notes = put(vault / "endpoints.md", "unmanaged\n")
    other.unlink()
    assert "endpoints.md" not in report(repo, vault)["docs"]["removed"]
    assert notes.read_text(encoding="utf-8") == "unmanaged\n"


def test_failed_parse_does_not_publish_changes_or_discard_previous_build(project):
    repo, vault = project
    source = put(repo / "note.py", "class Note: pass\n")
    report(repo, vault)
    before = (repo / ".docmaker_cache.json").read_bytes()
    put(source, "class ChangedNote: pass\n")
    with patch.object(get_parser_registry(), "parse", return_value=None):
        result = generate(repo, vault, "--incremental", "--changes")
    assert result.exit_code == 1
    assert not result.stdout
    assert "Could not parse note.py" in result.stderr
    assert (repo / ".docmaker_cache.json").read_bytes() == before
    assert (vault / "note.md").is_file()
    assert report(repo, vault)["sources"]["modified"] == ["note.py"]
