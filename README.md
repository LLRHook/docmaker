# Docmaker

Generate Obsidian-compatible documentation from your codebase.

## Features

- **Desktop Application**: Interactive knowledge graph visualization of your codebase
- **Graph Exploration**: Zoom, pan, filter, and click-to-navigate to source files
- **Intelligent Crawling**: Traverses your repository while respecting `.gitignore` and custom ignore patterns
- **LLM Classification**: Optionally uses local LLMs (Ollama, LM Studio) or cloud APIs (OpenAI, Anthropic) to classify files
- **Java/Spring Boot Support**: Parses Java files using Tree-sitter, extracts classes, methods, and REST endpoints
- **Obsidian Integration**: Generates interlinked markdown files with WikiLinks
- **Incremental Updates**: Only process changed files for faster regeneration

## Installation

```bash
# CLI and core documentation pipeline
pip install docmaker

# Include the optional desktop knowledge graph application
pip install "docmaker[app]"
```

Or for development:

```bash
git clone <repo>
cd docmaker
pip install -e ".[dev]"

# For desktop app development, include the [app] extra and build the frontend:
pip install -e ".[app,dev]"
cd frontend
npm install
npm run build
```

## Quick Start

1. Initialize a configuration file (optional):
   ```bash
   docmaker init
   ```

2. Generate documentation:
   ```bash
   docmaker generate /path/to/your/codebase
   ```

3. Open the `docs/` folder in Obsidian

## Desktop Application

Install the optional desktop dependencies (`pip install "docmaker[app]"`), then launch the interactive knowledge graph viewer:

```bash
docmaker app
```

The desktop app provides a visual representation of your codebase as an interactive graph. You can explore relationships between classes, interfaces, packages, and REST endpoints.

### Frontend development

The Vite builds use Preact compatibility mode for the React components. The
welcome screen loads first. Graph layout, settings and syntax highlighting
load when you use them. Keep the generated assets together so the graph and
its worker can load the same modules.

From `frontend/`, run `npm ci` and `npm run qa` after installing Playwright's
Chromium browser. Vitest exercises the React API and Playwright runs the actual
Vite application. With the Python development dependencies installed, run
`npm run test:e2e:fullstack` to parse a generated Java project and exercise
the real graph builder through a temporary local bridge. Set
`DOCMAKER_E2E_PYTHON` to select a Python interpreter or `DOCMAKER_E2E_PROJECT`
to use your own large Java project with over 100 classes and a REST endpoint.

### Key Features

- **Interactive Graph**: Zoom, pan, and drag nodes to explore your codebase structure
- **Multiple Layouts**: Force-directed (default), circular, and grid layouts
- **Filtering**: Filter by node type (class, interface, endpoint, package, file)
- **Node Details**: Click any node to view detailed information
- **Source Navigation**: Jump directly to source files from the graph

### Node Types

- **Class**: Java classes with their methods and fields
- **Interface**: Java interfaces
- **Endpoint**: REST API endpoints (Spring Boot)
- **Package**: Java packages
- **File**: Source files

### Edge Types

- **extends**: Class inheritance
- **implements**: Interface implementation
- **imports**: Import dependencies
- **contains**: Package/file containment

## Usage

### Generate Documentation

```bash
# Full generation
docmaker generate /path/to/source

# Incremental (only changed files)
docmaker generate /path/to/source --incremental

# Custom output directory
docmaker generate /path/to/source -o /path/to/output

# Without LLM classification
docmaker generate /path/to/source --no-llm
```

### Review an incremental build

Run this command before and after an edit, using the same repository and output directory.

```bash
docmaker generate ./my-repo -o ./vault --no-llm --incremental --changes > changes.json
```

Progress and page counts go to stderr. The JSON on stdout lists sorted, relative paths.

- `sources` groups repository files by `added`, `modified`, `removed` and `unchanged`.
  A rename appears as a removal and an addition. Newly ignored sources count as removed.
- `docs` groups Markdown pages by `written`, `reused` and `removed`. A changed import
  can rewrite an unchanged source's **Used By** section. Index and package pages
  keep their timestamps when only the generation date would change.

The report uses the existing crawl and checks cached output paths directly, so it
can restore missing pages without walking the vault. It reports writes, not a text
diff. Use `--full` without `--changes` to replace manually edited pages.

### Keep separate pages for separate sources

A mirrored vault keeps the original folders. Flat output puts source pages together. If two paths would produce the same Markdown file, Docmaker gives each a name like `Source - Tile.py - 12ab34cd56ef.md` using the start of the original filename and a short, stable suffix derived from its relative path. The source path stays in the page metadata. The same rule protects the index, endpoint list and package maps from being overwritten. Package links point to the actual page when a short name would be ambiguous.

Run an incremental build after adding or removing a file. If pages need new names, Docmaker updates the affected pages and their links even when their source text did not change. The first run after a layout upgrade refreshes generated pages from cached symbols. Keep manual notes outside generated pages.

The scanner visits directories in sorted order. It skips directory links, nonregular files and file links whose targets are outside the selection or ignored. An unavailable previously indexed source stops the build before the old cache or pages are replaced. Restore access and rerun. A newly encountered unreadable file is skipped with a warning.

### Find files to review after a change

After generating documentation, use the same source folder and configuration to export an offline import map.

```bash
docmaker generate ./my-repo -o ./vault --no-llm
docmaker impact ./my-repo -o imports.html
```

Open `imports.html` in a browser. Find a file or symbol, choose **Used by** to see its importers, then open a path for the statements and line numbers. **Imports** follows the chain in the other direction. Each file appears once, with one shortest path through the graph. **Save review** downloads a Markdown list for the selected direction and depth, including matches outside the current results filter and page.

The map reads the last cache and does no fresh scan or model call. Refresh the documentation after edits. Choose a new report name on each export. Keep it private because it includes relative source paths, languages, symbol names and import relationships. It omits source bodies and generated summaries.

Only explicit imports with one matching qualified class or top-level function in the same language create a connection. For instance, `import northline.pricing.FareTable` can match a Java class named `FareTable` in `northline.pricing`. Wildcards, ambiguous names, relative paths, implicit dependencies and dynamic calls can be missing. Treat the list as a starting point for review.

### Scan Repository

```bash
docmaker scan /path/to/source
```

### Clear Cache

```bash
docmaker clear-cache /path/to/source
```

### Desktop App

```bash
# Launch desktop app
docmaker app

# Launch with project pre-loaded
docmaker app --project /path/to/source

# Development mode (connects to Vite dev server)
docmaker app --dev
```

## Configuration

Create a `docmaker.yaml` file in your project:

```yaml
source_dir: "."

llm:
  provider: "ollama"  # ollama, lmstudio, openai, anthropic
  model: "llama3.2"
  base_url: "http://localhost:11434"
  enabled: true

crawler:
  respect_gitignore: true
  custom_ignore_patterns:
    - "*.test.java"
    - "**/test/**"
  include_extensions:
    - ".java"
    - ".py"

output:
  output_dir: "./docs"
  mirror_source_structure: true
  include_source_snippets: true
```

## Supported Languages

- Java (with Spring Boot endpoint extraction)
- More coming soon...

## License

MIT
