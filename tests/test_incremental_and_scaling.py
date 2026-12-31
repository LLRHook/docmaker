"""Regression tests for incremental repeat use, large-input scaling, and output fidelity."""

from __future__ import annotations

import json
import os
import time
from io import StringIO
from pathlib import Path
from unittest import mock

import pytest
from rich.console import Console

from docmaker.app.graph_builder import GraphBuilder
from docmaker.config import DocmakerConfig, OutputConfig
from docmaker.crawler import FileCrawler
from docmaker.generator.linker import ImportLinker
from docmaker.generator.markdown import MarkdownGenerator
from docmaker.models import (
    Annotation,
    ClassDef,
    FieldDef,
    FileCategory,
    FileSymbols,
    FunctionDef,
    ImportDef,
    Language,
    Parameter,
    SourceFile,
    SymbolTable,
)
from docmaker.parser.registry import get_parser_registry
from docmaker.pipeline import Pipeline


def _silent_console() -> Console:
    return Console(file=StringIO(), force_terminal=False)


def _age_tree(root: Path, seconds: float = 10.0) -> None:
    target = time.time() - seconds
    for dirpath, _, filenames in os.walk(root):
        for fn in filenames:
            p = Path(dirpath) / fn
            os.utime(p, (target, target))


def _build_multi_file_java_repo(root: Path) -> None:
    """Create a synthetic multi-package Java repo with cross-file imports and endpoints."""
    base = root / "src" / "main" / "java" / "com" / "demo"
    (base / "api").mkdir(parents=True)
    (base / "service").mkdir(parents=True)
    (base / "model").mkdir(parents=True)

    (base / "model" / "Order.java").write_text(
        "package com.demo.model;\n\n"
        "import jakarta.persistence.Entity;\n\n"
        "@Entity\n"
        "public class Order {\n"
        "    private Long id;\n"
        "}\n",
        encoding="utf-8",
    )

    (base / "service" / "OrderService.java").write_text(
        "package com.demo.service;\n\n"
        "import com.demo.model.Order;\n"
        "import org.springframework.stereotype.Service;\n\n"
        "@Service\n"
        "public class OrderService {\n"
        "    public Order findOrder(Long id) {\n"
        "        return new Order();\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )

    (base / "api" / "OrderController.java").write_text(
        "package com.demo.api;\n\n"
        "import com.demo.model.Order;\n"
        "import com.demo.service.OrderService;\n"
        "import org.springframework.web.bind.annotation.GetMapping;\n"
        "import org.springframework.web.bind.annotation.PathVariable;\n"
        "import org.springframework.web.bind.annotation.RequestMapping;\n"
        "import org.springframework.web.bind.annotation.RestController;\n\n"
        "@RestController\n"
        '@RequestMapping("/api/orders")\n'
        "public class OrderController {\n"
        "    private OrderService orderService;\n\n"
        '    @GetMapping("/{id}")\n'
        "    public Order getOrder(@PathVariable Long id) {\n"
        "        return orderService.findOrder(id);\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )


def _make_config(root: Path) -> DocmakerConfig:
    cfg = DocmakerConfig()
    cfg.source_dir = root
    cfg.output.output_dir = root / "docs"
    cfg.llm.enabled = False
    cfg.cache_file = Path(".docmaker_cache.json")
    return cfg


class TestTrueIncrementalPipeline:
    """Verify incremental runs preserve complete vault state while bounding repeat work."""

    def test_incremental_single_body_edit_preserves_index_endpoints_and_links(self, tmp_path: Path):
        _build_multi_file_java_repo(tmp_path)
        _age_tree(tmp_path, seconds=10.0)
        cfg = _make_config(tmp_path)

        # Cold full run
        first = Pipeline(cfg, _silent_console()).run(incremental=False)
        assert len(first) >= 5

        order_md = cfg.output.output_dir / "src/main/java/com/demo/model/Order.md"
        service_md = cfg.output.output_dir / "src/main/java/com/demo/service/OrderService.md"
        controller_md = cfg.output.output_dir / "src/main/java/com/demo/api/OrderController.md"
        assert order_md.exists() and service_md.exists() and controller_md.exists()

        # No-op repeat run: zero hashes, zero parses, zero docs rewritten
        hash_calls = 0
        parse_calls = 0
        orig_hash = FileCrawler._compute_hash
        registry = get_parser_registry()
        orig_parse = registry.parse

        def count_hash(self, path):
            nonlocal hash_calls
            hash_calls += 1
            return orig_hash(self, path)

        def count_parse(file):
            nonlocal parse_calls
            parse_calls += 1
            return orig_parse(file)

        with (
            mock.patch.object(FileCrawler, "_compute_hash", count_hash),
            mock.patch.object(registry, "parse", side_effect=count_parse),
        ):
            noop = Pipeline(cfg, _silent_console()).run(incremental=True)

        assert noop == []
        assert hash_calls == 0
        assert parse_calls == 0

        # Edit ONLY OrderService method body (no class rename, no import changes)
        service_src = tmp_path / "src/main/java/com/demo/service/OrderService.java"
        service_src.write_text(
            service_src.read_text(encoding="utf-8") + "\n// body-only edit\n",
            encoding="utf-8",
        )

        hash_calls = 0
        parse_calls = 0
        with (
            mock.patch.object(FileCrawler, "_compute_hash", count_hash),
            mock.patch.object(registry, "parse", side_effect=count_parse),
        ):
            regen = Pipeline(cfg, _silent_console()).run(incremental=True)

        # Bounded work: only the 1 edited file hashed and parsed; untouched file docs skipped
        assert hash_calls == 1
        assert parse_calls == 1
        regen_names = {p.name for p in regen}
        assert "OrderService.md" in regen_names
        assert "Order.md" not in regen_names
        assert "OrderController.md" not in regen_names

        # Complete vault integrity preserved
        index_text = (cfg.output.output_dir / "index.md").read_text(encoding="utf-8")
        assert "**Total Files:** 3" in index_text
        assert "**Total Classes:** 3" in index_text
        assert "**Total Endpoints:** 1" in index_text
        assert "[[OrderController]]" in index_text
        assert "[[OrderService]]" in index_text
        assert "[[Order]]" in index_text

        endpoints_text = (cfg.output.output_dir / "endpoints.md").read_text(encoding="utf-8")
        assert "*Total Endpoints: 1*" in endpoints_text
        assert "/api/orders/{id}" in endpoints_text

        service_doc = service_md.read_text(encoding="utf-8")
        assert "[[Order]]" in service_doc
        assert "### Used By" in service_doc
        assert "[[OrderController]]" in service_doc

    def test_incremental_import_change_refreshes_used_by_in_target_doc(self, tmp_path: Path):
        _build_multi_file_java_repo(tmp_path)
        _age_tree(tmp_path, seconds=10.0)
        cfg = _make_config(tmp_path)
        Pipeline(cfg, _silent_console()).run(incremental=False)

        # Remove OrderService import from OrderController -> OrderService.md Used By must update
        controller_src = tmp_path / "src/main/java/com/demo/api/OrderController.java"
        updated = controller_src.read_text(encoding="utf-8").replace(
            "import com.demo.service.OrderService;\n", ""
        )
        controller_src.write_text(updated, encoding="utf-8")

        regen = Pipeline(cfg, _silent_console()).run(incremental=True)
        regen_names = {p.name for p in regen}
        assert "OrderController.md" in regen_names
        assert "OrderService.md" in regen_names

        service_md = cfg.output.output_dir / "src/main/java/com/demo/service/OrderService.md"
        assert "[[OrderController]]" not in service_md.read_text(encoding="utf-8")

    def test_incremental_delete_cleans_stale_docs_endpoints_and_mocs(self, tmp_path: Path):
        _build_multi_file_java_repo(tmp_path)
        _age_tree(tmp_path, seconds=10.0)
        cfg = _make_config(tmp_path)
        Pipeline(cfg, _silent_console()).run(incremental=False)

        controller_src = tmp_path / "src/main/java/com/demo/api/OrderController.java"
        controller_md = cfg.output.output_dir / "src/main/java/com/demo/api/OrderController.md"
        api_moc = cfg.output.output_dir / "src/main/java/com/demo/api/MOC - api.md"
        endpoints_md = cfg.output.output_dir / "endpoints.md"
        assert controller_md.exists()
        assert api_moc.exists()
        assert endpoints_md.exists()

        # Delete the controller file (sole file in com.demo.api and sole endpoint provider)
        controller_src.unlink()
        Pipeline(cfg, _silent_console()).run(incremental=True)

        assert not controller_md.exists()
        assert not api_moc.exists()
        assert not endpoints_md.exists()

        index_text = (cfg.output.output_dir / "index.md").read_text(encoding="utf-8")
        assert "**Total Files:** 2" in index_text
        assert "**Total Classes:** 2" in index_text
        assert "**Total Endpoints:** 0" in index_text

        # Cache persisted on disk without the deleted entry
        cache_json = json.loads((tmp_path / cfg.cache_file).read_text(encoding="utf-8"))
        assert len(cache_json["entries"]) == 2

        # Used By on OrderService no longer references deleted OrderController
        service_md = cfg.output.output_dir / "src/main/java/com/demo/service/OrderService.md"
        assert "[[OrderController]]" not in service_md.read_text(encoding="utf-8")

    def test_incremental_v1_cache_upgrade_backfills_symbols(self, tmp_path: Path):
        _build_multi_file_java_repo(tmp_path)
        cfg = _make_config(tmp_path)

        # Write a legacy v1.0 cache with hashes only (no symbols, no mtime_ns)
        crawler = FileCrawler(cfg)
        files = crawler.crawl()
        v1_data = {
            "version": "1.0",
            "last_run": "2026-01-01T00:00:00",
            "entries": {
                str(f.relative_path): {
                    "relative_path": str(f.relative_path),
                    "hash": f.hash,
                    "language": f.language.value,
                    "category": f.category.value,
                    "size_bytes": f.size_bytes,
                    "last_processed": "2026-01-01T00:00:00",
                }
                for f in files
            },
        }
        (tmp_path / cfg.cache_file).write_text(json.dumps(v1_data), encoding="utf-8")

        # Edit one file and run incremental: unchanged v1 entries fall back to parse once
        order_src = tmp_path / "src/main/java/com/demo/model/Order.java"
        order_src.write_text(
            order_src.read_text(encoding="utf-8") + "\n// v1 upgrade\n", encoding="utf-8"
        )
        Pipeline(cfg, _silent_console()).run(incremental=True)

        index_text = (cfg.output.output_dir / "index.md").read_text(encoding="utf-8")
        assert "**Total Files:** 3" in index_text
        assert "**Total Classes:** 3" in index_text

        upgraded = json.loads((tmp_path / cfg.cache_file).read_text(encoding="utf-8"))
        assert upgraded["version"] == "2.0"
        assert all(entry.get("symbols") is not None for entry in upgraded["entries"].values())

    def test_racy_mtime_same_size_edit_still_detected(self, tmp_path: Path):
        src = tmp_path / "src"
        src.mkdir()
        py_file = src / "alpha.py"
        py_file.write_text("class Alpha:\n    val = 1\n", encoding="utf-8")

        cfg = _make_config(tmp_path)
        Pipeline(cfg, _silent_console()).run(incremental=False)

        # Immediately overwrite with identical byte size within the 50ms racy-mtime window
        py_file.write_text("class Alpha:\n    val = 2\n", encoding="utf-8")
        regen = Pipeline(cfg, _silent_console()).run(incremental=True)
        assert any(p.name == "alpha.md" for p in regen)

    def test_output_config_change_regenerates_without_reparsing(self, tmp_path: Path):
        _build_multi_file_java_repo(tmp_path)
        _age_tree(tmp_path, seconds=10.0)
        cfg = _make_config(tmp_path)
        cfg.output.include_source_snippets = True
        Pipeline(cfg, _silent_console()).run(incremental=False)

        service_md = cfg.output.output_dir / "src/main/java/com/demo/service/OrderService.md"
        assert "<details>" in service_md.read_text(encoding="utf-8")

        # Flip include_source_snippets -> incremental should regenerate docs with 0 parses
        cfg.output.include_source_snippets = False
        registry = get_parser_registry()
        with mock.patch.object(registry, "parse", wraps=registry.parse) as mock_parse:
            Pipeline(cfg, _silent_console()).run(incremental=True)
            assert mock_parse.call_count == 0

        assert "<details>" not in service_md.read_text(encoding="utf-8")

    def test_incremental_reuses_cached_llm_summaries_for_unchanged_files(self, tmp_path: Path):
        _build_multi_file_java_repo(tmp_path)
        _age_tree(tmp_path, seconds=10.0)
        cfg = _make_config(tmp_path)
        cfg.llm.enabled = True

        # Cold run with mocked LLM provider (offline)
        pipe1 = Pipeline(cfg, _silent_console())
        pipe1.classifier._llm_available = False  # skip classification calls
        pipe1.summarizer.provider = mock.MagicMock()
        pipe1.summarizer.provider.is_available.return_value = True
        pipe1.summarizer.provider.generate.return_value = "Initial LLM summary."
        pipe1.run(incremental=False)

        initial_calls = pipe1.summarizer.provider.generate.call_count
        assert initial_calls >= 3  # 3 classes + methods

        # Edit only Order.java -> incremental run should summarize ONLY Order.java
        order_src = tmp_path / "src/main/java/com/demo/model/Order.java"
        order_src.write_text(
            order_src.read_text(encoding="utf-8") + "\n// touched\n", encoding="utf-8"
        )

        pipe2 = Pipeline(cfg, _silent_console())
        pipe2.classifier._llm_available = False
        pipe2.summarizer.provider = mock.MagicMock()
        pipe2.summarizer.provider.is_available.return_value = True
        pipe2.summarizer.provider.generate.return_value = "Updated Order summary."
        pipe2.run(incremental=True)

        # Only Order (1 class, 0 methods) should have triggered LLM generation
        assert pipe2.summarizer.provider.generate.call_count == 1
        # Unchanged OrderService retained its cached summary in symbol_table
        svc_cls = pipe2.symbol_table.class_index["com.demo.service.OrderService"]
        assert svc_cls.summary == "Initial LLM summary."


class TestBoundedWorkAndIndexing:
    """Verify O(1) indexed linker lookups, directory pruning, and edge deduplication."""

    def test_import_linker_indexes_once_and_invalidates_on_symbol_table_update(self):
        st = SymbolTable()
        for idx in range(60):
            sf = SourceFile(
                path=Path(f"/src/Cls{idx}.java"),
                relative_path=Path(f"src/Cls{idx}.java"),
                language=Language.JAVA,
                category=FileCategory.BACKEND,
            )
            next_idx = (idx + 1) % 60
            cls = ClassDef(
                name=f"Cls{idx}",
                file_path=sf.path,
                line_number=1,
                end_line=10,
                package="com.scale",
            )
            st.add_file_symbols(
                FileSymbols(
                    file=sf,
                    package="com.scale",
                    imports=[ImportDef(module=f"com.scale.Cls{next_idx}")],
                    classes=[cls],
                )
            )

        linker = ImportLinker(st)
        # First query builds indexes at current revision
        assert linker.find_usages("Cls1") == [("Cls0", "imports")]
        rev_after_first = linker._indexed_revision
        assert rev_after_first == st._revision

        # Repeated queries across all classes reuse the same index without rebuild
        for idx in range(60):
            expected_user = f"Cls{(idx - 1) % 60}"
            assert linker.find_usages(f"Cls{idx}") == [(expected_user, "imports")]
            assert linker.get_class_link(f"Cls{idx}") == f"[[Cls{idx}]]"
            assert linker.has_dotted_class_name(f"Cls{idx}") is True
        assert linker._indexed_revision == rev_after_first

        # Adding a new file increments revision and refreshes indexes cleanly
        extra_sf = SourceFile(
            path=Path("/src/Extra.java"),
            relative_path=Path("src/Extra.java"),
            language=Language.JAVA,
        )
        st.add_file_symbols(
            FileSymbols(
                file=extra_sf,
                package="com.scale",
                imports=[ImportDef(module="com.scale.Cls0")],
                classes=[
                    ClassDef(name="Extra", file_path=extra_sf.path, line_number=1, end_line=5)
                ],
            )
        )
        assert ("Extra", "imports") in linker.find_usages("Cls0")
        assert linker.get_class_link("Extra") == "[[Extra]]"
        assert linker._indexed_revision == st._revision

    def test_crawler_prunes_trailing_slash_gitignore_directories(self, tmp_path: Path):
        (tmp_path / ".gitignore").write_text("generated_out/\n", encoding="utf-8")
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "Keep.java").write_text("class Keep {}\n", encoding="utf-8")

        ignored_dir = tmp_path / "generated_out" / "nested"
        ignored_dir.mkdir(parents=True)
        for i in range(25):
            (ignored_dir / f"Skip{i}.java").write_text(f"class Skip{i} {{}}\n", encoding="utf-8")

        cfg = _make_config(tmp_path)
        crawler = FileCrawler(cfg)

        visited_roots: list[Path] = []
        orig_walk = os.walk

        def tracking_walk(top, *args, **kwargs):
            for root, dirs, files in orig_walk(top, *args, **kwargs):
                visited_roots.append(Path(root))
                yield root, dirs, files

        with mock.patch("docmaker.crawler.os.walk", side_effect=tracking_walk):
            found = crawler.crawl()

        assert [f.relative_path.as_posix() for f in found] == ["src/Keep.java"]
        assert not any("generated_out" in p.as_posix() for p in visited_roots)

    def test_crawler_categorizes_by_relative_path_not_ancestor_dir(self, tmp_path: Path):
        # Parent directory outside source_dir contains "test_" which must NOT mark repo files TEST
        repo_root = tmp_path / "test_workspace_parent" / "my_service"
        src = repo_root / "src" / "main" / "java" / "com" / "demo"
        src.mkdir(parents=True)
        (src / "OrderService.java").write_text(
            "package com.demo;\npublic class OrderService {}\n", encoding="utf-8"
        )

        cfg = _make_config(repo_root)
        files = FileCrawler(cfg).crawl()
        assert len(files) == 1
        assert files[0].category == FileCategory.BACKEND

    def test_graph_builder_deduplicates_repeated_call_edges(self):
        st = SymbolTable()
        sf_a = SourceFile(Path("/src/A.java"), Path("src/A.java"), Language.JAVA)
        sf_b = SourceFile(Path("/src/B.java"), Path("src/B.java"), Language.JAVA)

        cls_a = ClassDef(
            name="A",
            file_path=sf_a.path,
            line_number=1,
            end_line=30,
            methods=[
                FunctionDef("m1", sf_a.path, 5, 10, calls=["B"]),
                FunctionDef("m2", sf_a.path, 12, 18, calls=["B"]),
            ],
        )
        cls_b = ClassDef(name="B", file_path=sf_b.path, line_number=1, end_line=10)
        st.add_file_symbols(FileSymbols(file=sf_a, package="com.x", classes=[cls_a]))
        st.add_file_symbols(FileSymbols(file=sf_b, package="com.x", classes=[cls_b]))

        graph = GraphBuilder(st).build()
        call_edges = [e for e in graph.edges if e.type == "calls"]
        assert len(call_edges) == 1


class TestOutputQualityAndUtf8Fidelity:
    """Verify multi-byte UTF-8 parsing across all 6 languages and clean Obsidian markdown."""

    @pytest.mark.parametrize(
        ("filename", "language", "code", "expected_class"),
        [
            (
                "Sample.java",
                Language.JAVA,
                "// Copyright © 2026 — Café 🚀\n"
                "package com.demo;\n"
                "public class AlphaService {\n"
                '    public String greet() { return "hi"; }\n'
                "}\n",
                "AlphaService",
            ),
            (
                "sample.py",
                Language.PYTHON,
                "# Copyright © 2026 — Café 🚀\n"
                "class BetaHandler:\n"
                "    def run(self, value: str | None) -> int | None:\n"
                "        return None\n",
                "BetaHandler",
            ),
            (
                "sample.ts",
                Language.TYPESCRIPT,
                "// Copyright © 2026 — Café 🚀\n"
                "export class GammaClient {\n"
                "    fetch(id: string | number): string | null { return null; }\n"
                "}\n",
                "GammaClient",
            ),
            (
                "sample.js",
                Language.JAVASCRIPT,
                "// Copyright © 2026 — Café 🚀\nclass DeltaWorker {\n    work() { return 1; }\n}\n",
                "DeltaWorker",
            ),
            (
                "sample.go",
                Language.GO,
                "// Copyright © 2026 — Café 🚀\n"
                "package sample\n"
                "type EpsilonStore struct {\n"
                "    Name string\n"
                "}\n",
                "EpsilonStore",
            ),
            (
                "Sample.kt",
                Language.KOTLIN,
                "// Copyright © 2026 — Café 🚀\n"
                "package com.demo\n"
                "class ZetaManager {\n"
                "    fun run(): Unit {}\n"
                "}\n",
                "ZetaManager",
            ),
        ],
    )
    def test_parsers_handle_multibyte_utf8_byte_offsets(
        self, tmp_path: Path, filename: str, language: Language, code: str, expected_class: str
    ):
        file_path = tmp_path / filename
        file_path.write_text(code, encoding="utf-8")
        sf = SourceFile(path=file_path, relative_path=Path(filename), language=language)

        symbols = get_parser_registry().parse(sf)
        assert symbols is not None
        assert [cls.name for cls in symbols.classes] == [expected_class]

    def test_markdown_escapes_union_pipes_and_deduplicates_frontmatter_tags(self, tmp_path: Path):
        sf = SourceFile(
            path=tmp_path / "src" / "types.py",
            relative_path=Path("src/types.py"),
            language=Language.PYTHON,
            category=FileCategory.BACKEND,
        )
        cls1 = ClassDef(
            name="First",
            file_path=sf.path,
            line_number=1,
            end_line=20,
            annotations=[Annotation(name="dataclass")],
            fields=[FieldDef(name="token", type="str | None")],
            methods=[
                FunctionDef(
                    name="parse",
                    file_path=sf.path,
                    line_number=5,
                    end_line=15,
                    parameters=[Parameter(name="raw", type="str | bytes", description="a | b")],
                    return_type="int | None",
                )
            ],
        )
        cls2 = ClassDef(
            name="Second",
            file_path=sf.path,
            line_number=22,
            end_line=30,
            annotations=[Annotation(name="dataclass")],
        )
        fs = FileSymbols(file=sf, package="types", classes=[cls1, cls2])
        st = SymbolTable()
        st.add_file_symbols(fs)

        gen = MarkdownGenerator(OutputConfig(output_dir=tmp_path / "docs"), st)
        doc = gen._generate_file_doc(fs)

        # Frontmatter uses POSIX path and deduplicates repeated dataclass tag
        assert "path: src/types.py" in doc
        assert doc.count("  - dataclass") == 1

        # Markdown table rows escape union pipes so column count remains intact
        assert r"| `token` | `str \| None` | `-` | - |" in doc
        assert r"| `raw` | `str \| bytes` | a \| b |" in doc

    def test_config_yaml_roundtrips_utf8_characters(self, tmp_path: Path):
        cfg = _make_config(tmp_path)
        cfg.crawler.custom_ignore_patterns = ["café/**"]
        yaml_path = tmp_path / "docmaker.yaml"
        cfg.save(yaml_path)

        loaded = DocmakerConfig.from_yaml(yaml_path)
        assert loaded.crawler.custom_ignore_patterns == ["café/**"]


class TestCacheResilienceAndOptionalAppExtra:
    """Verify graceful recovery from malformed/invalid-UTF-8 caches and missing [app] extra."""

    @pytest.mark.parametrize(
        "raw_bytes",
        [
            b"\xff\xfe\x8d\x80invalid-utf8",
            b"[]",
            b'"not-an-object"',
            b"null",
            b'{"version": "2.0", "entries": []}',
            b'{"version": "2.0", "entries": {"a.py": "not-a-dict"}}',
            (
                b'{"version": "2.0", "entries": {"a.py": {"hash": 123,'
                b' "language": "python", "category": "backend",'
                b' "size_bytes": 10, "last_processed": "x"}}}'
            ),
            (
                b'{"version": "2.0", "entries": {"a.py": {"hash": "abc",'
                b' "language": "python", "category": "backend",'
                b' "size_bytes": true, "last_processed": "x"}}}'
            ),
        ],
    )
    def test_malformed_or_invalid_utf8_cache_recovers_gracefully(
        self, tmp_path: Path, raw_bytes: bytes
    ):
        _build_multi_file_java_repo(tmp_path)
        cfg = _make_config(tmp_path)
        cache_path = tmp_path / cfg.cache_file
        cache_path.write_bytes(raw_bytes)

        # Incremental run should reset corrupt cache, parse all files, and write a clean v2 cache
        generated = Pipeline(cfg, _silent_console()).run(incremental=True)
        assert len(generated) >= 5
        index_text = (cfg.output.output_dir / "index.md").read_text(encoding="utf-8")
        assert "**Total Files:** 3" in index_text

        repaired = json.loads(cache_path.read_text(encoding="utf-8"))
        assert repaired["version"] == "2.0"
        assert len(repaired["entries"]) == 3

    def test_malformed_cached_symbols_payload_falls_back_to_reparse(self, tmp_path: Path):
        _build_multi_file_java_repo(tmp_path)
        _age_tree(tmp_path, seconds=10.0)
        cfg = _make_config(tmp_path)
        Pipeline(cfg, _silent_console()).run(incremental=False)

        # Corrupt nested symbols in cache for unchanged OrderService while editing Order
        cache_path = tmp_path / cfg.cache_file
        cache_data = json.loads(cache_path.read_text(encoding="utf-8"))
        svc_key = "src/main/java/com/demo/service/OrderService.java"
        cache_data["entries"][svc_key]["symbols"] = {
            "classes": ["not-a-dict"],
            "imports": "also-bad",
        }
        cache_path.write_text(json.dumps(cache_data), encoding="utf-8")

        order_src = tmp_path / "src/main/java/com/demo/model/Order.java"
        order_src.write_text(
            order_src.read_text(encoding="utf-8") + "\n// trigger incremental\n",
            encoding="utf-8",
        )

        # Should gracefully fall back to re-parsing OrderService instead of crashing
        Pipeline(cfg, _silent_console()).run(incremental=True)
        index_text = (cfg.output.output_dir / "index.md").read_text(encoding="utf-8")
        assert "**Total Files:** 3" in index_text
        assert "**Total Classes:** 3" in index_text

    def test_cli_app_command_reports_helpful_hint_without_pyloid(self):
        import builtins
        import sys

        from click.testing import CliRunner

        from docmaker.cli import main

        real_import = builtins.__import__

        def block_pyloid(name, globals=None, locals=None, fromlist=(), level=0):
            if name == "pyloid" or name.startswith("pyloid."):
                raise ModuleNotFoundError("No module named 'pyloid'", name="pyloid")
            return real_import(name, globals, locals, fromlist, level)

        saved_main = sys.modules.pop("docmaker.app.main", None)
        try:
            with mock.patch("builtins.__import__", side_effect=block_pyloid):
                result = CliRunner().invoke(main, ["app"])
        finally:
            if saved_main is not None:
                sys.modules["docmaker.app.main"] = saved_main

        assert result.exit_code == 1
        assert "docmaker[app]" in result.output
