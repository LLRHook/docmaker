"""Import matches, portability and the installed CLI contract."""

import json
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from docmaker.cache import CacheData, CacheEntry
from docmaker.cli import main
from docmaker.impact import import_index, render_impact


def add(cache, path, package, name, imports=(), language="java"):
    symbols = {
        "package": package,
        "classes": [{"name": name, "source_code": "private body", "summary": "private summary"}],
        "functions": [],
        "imports": [
            {"module": item, "line_number": i + 1, "is_wildcard": item.endswith("*")}
            for i, item in enumerate(imports)
        ],
    }
    cache.entries[path] = CacheEntry(
        path, "private hash", language, "backend", 12, "", symbols=symbols
    )
    return symbols


def test_unique_imports_deduplicate_and_explain_the_first_line():
    cache = CacheData()
    add(cache, "z.java", "app", "Z", ["external.X", "base.A", "base.A", "app.Z", "base.*"])
    add(cache, "a.java", "base", "A", ["app.Z"])
    data = import_index(cache)
    assert [item["path"] for item in data["files"]] == ["a.java", "z.java"]
    assert data["links"] == [
        {"from": 0, "to": 1, "name": "Z", "line": 1, "count": 1},
        {"from": 1, "to": 0, "name": "A", "line": 2, "count": 2},
    ]
    assert data["files"][1]["unmatched"] == 2
    # The export does not depend on cache insertion order.
    before = render_impact(cache)
    cache.entries = dict(reversed(cache.entries.items()))
    assert render_impact(cache) == before


def test_no_edge_for_ambiguous_short_or_cross_language_names():
    cache = CacheData()
    add(cache, "a.java", "core", "Note")
    add(cache, "b.java", "core", "Note")
    add(cache, "main.java", "app", "App", ["Note", "core.Note", "views.View"])
    add(cache, "views.py", "views", "View", language="python")
    data = import_index(cache)
    assert not data["links"]
    assert data["files"][2]["ambiguous"] == 1
    assert data["files"][2]["unmatched"] == 2


def test_python_function_names_and_unparsed_files():
    cache = CacheData()
    symbols = add(cache, "maths.py", "maths", "Table", language="python")
    symbols["functions"].append({"name": "ratio"})
    add(cache, "plot.py", "plot", "Plot", ["maths.ratio"], language="python")
    cache.entries["extra.py"] = CacheEntry("extra.py", "h", "python", "test", 0, "")
    data = import_index(cache)
    assert data["omitted"] == 1
    assert len(data["links"]) == 1
    assert data["links"][0]["name"] == "ratio"


def test_embedded_names_stay_data_and_do_not_include_source_text():
    cache = CacheData()
    name = "Notes</script><p>3 & 4</p>"
    add(cache, "src/étude #1.java", "not included", name, ["external.NotCopied"])
    page = render_impact(cache)
    assert name not in page and page.count("</script>") == 2
    assert not any(
        word in page for word in ("private body", "private summary", "private hash", "NotCopied")
    )
    data = json.loads(page.split('id="data">', 1)[1].split("</script>", 1)[0])
    assert data["files"][0]["names"] == [name]
    assert data["files"][0]["path"] == "src/étude #1.java"


@pytest.mark.parametrize("path", ["", "C:/Project/name.py", "/home/name.py", "../name.py"])
def test_requires_relative_paths(path):
    cache = CacheData()
    add(cache, path, "base", "Item")
    with pytest.raises(ValueError, match="relative"):
        import_index(cache)


def test_command_reads_only_the_last_cache(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "demo"
    source.mkdir()
    runner = CliRunner()
    args = ["impact", "demo", "-o", "view.html"]
    no_data = runner.invoke(main, args)
    assert no_data.exit_code == 1 and "generate first" in no_data.output
    assert not (tmp_path / "view.html").exists()
    assert runner.invoke(main, args[:-1] + ["oops.py"]).exit_code == 2
    (source / "Thing.java").write_text("package core; class Thing {}", encoding="utf-8")
    other = source / "Use.java"
    other.write_text("package app;\nimport core.Thing;\nclass Use {}", encoding="utf-8")
    build = runner.invoke(main, ["generate", "demo", "-o", "vault", "--no-llm"])
    assert build.exit_code == 0, build.output
    cache = source / ".docmaker_cache.json"
    state = cache.read_bytes()
    other.write_text("package app; class Later {}", encoding="utf-8")
    with patch("docmaker.crawler.FileCrawler.crawl", side_effect=AssertionError):
        run = runner.invoke(main, args)
    assert run.exit_code == 0, run.output
    page = tmp_path / "view.html"
    text = page.read_text(encoding="utf-8")
    snapshot = json.loads(text.split('id="data">', 1)[1].split("</script>", 1)[0])
    assert [source["names"] for source in snapshot["files"]] == [["Thing"], ["Use"]]
    assert [link["name"] for link in snapshot["links"]] == ["Thing"]
    assert str(tmp_path) not in text and "/* SCRIPT */" not in text
    assert cache.read_bytes() == state
    assert runner.invoke(main, args).exit_code == 1
    assert page.read_text(encoding="utf-8") == text
