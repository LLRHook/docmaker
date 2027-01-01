"""Data models for docmaker."""

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class FileCategory(str, Enum):
    """Category of a source file."""

    BACKEND = "backend"
    FRONTEND = "frontend"
    CONFIG = "config"
    TEST = "test"
    IGNORE = "ignore"
    UNKNOWN = "unknown"


class Language(str, Enum):
    """Supported programming languages."""

    JAVA = "java"
    PYTHON = "python"
    GO = "go"
    TYPESCRIPT = "typescript"
    JAVASCRIPT = "javascript"
    KOTLIN = "kotlin"
    UNKNOWN = "unknown"

    @classmethod
    def from_extension(cls, ext: str) -> "Language":
        """Determine language from file extension."""
        mapping = {
            ".java": cls.JAVA,
            ".py": cls.PYTHON,
            ".go": cls.GO,
            ".ts": cls.TYPESCRIPT,
            ".tsx": cls.TYPESCRIPT,
            ".js": cls.JAVASCRIPT,
            ".jsx": cls.JAVASCRIPT,
            ".kt": cls.KOTLIN,
            ".kts": cls.KOTLIN,
        }
        return mapping.get(ext.lower(), cls.UNKNOWN)


@dataclass
class SourceFile:
    """Represents a source file in the repository."""

    path: Path
    relative_path: Path
    language: Language
    category: FileCategory = FileCategory.UNKNOWN
    size_bytes: int = 0
    hash: str = ""
    header_content: str = ""
    mtime_ns: int = 0


@dataclass
class Parameter:
    """Represents a function/method parameter."""

    name: str
    type: str | None = None
    default: str | None = None
    description: str | None = None


@dataclass
class Annotation:
    """Represents a Java/Kotlin annotation."""

    name: str
    arguments: dict[str, str] = field(default_factory=dict)


@dataclass
class FunctionDef:
    """Represents a function or method definition."""

    name: str
    file_path: Path
    line_number: int
    end_line: int
    parameters: list[Parameter] = field(default_factory=list)
    return_type: str | None = None
    docstring: str | None = None
    annotations: list[Annotation] = field(default_factory=list)
    modifiers: list[str] = field(default_factory=list)
    source_code: str = ""
    calls: list[str] = field(default_factory=list)
    summary: str | None = None


@dataclass
class ClassDef:
    """Represents a class definition."""

    name: str
    file_path: Path
    line_number: int
    end_line: int
    package: str | None = None
    superclass: str | None = None
    interfaces: list[str] = field(default_factory=list)
    annotations: list[Annotation] = field(default_factory=list)
    modifiers: list[str] = field(default_factory=list)
    docstring: str | None = None
    methods: list[FunctionDef] = field(default_factory=list)
    fields: list["FieldDef"] = field(default_factory=list)
    source_code: str = ""
    summary: str | None = None


@dataclass
class FieldDef:
    """Represents a field/property definition."""

    name: str
    type: str | None = None
    annotations: list[Annotation] = field(default_factory=list)
    modifiers: list[str] = field(default_factory=list)
    line_number: int = 0


@dataclass
class EndpointDef:
    """Represents a REST API endpoint."""

    http_method: str
    path: str
    handler_method: str
    handler_class: str
    file_path: Path
    line_number: int
    parameters: list[Parameter] = field(default_factory=list)
    request_body: str | None = None
    response_type: str | None = None
    description: str | None = None
    authentication: str | None = None
    annotations: list[Annotation] = field(default_factory=list)
    source_code: str = ""


@dataclass
class ImportDef:
    """Represents an import statement."""

    module: str
    alias: str | None = None
    is_wildcard: bool = False
    line_number: int = 0


@dataclass
class FileSymbols:
    """All symbols extracted from a single file."""

    file: SourceFile
    package: str | None = None
    imports: list[ImportDef] = field(default_factory=list)
    classes: list[ClassDef] = field(default_factory=list)
    functions: list[FunctionDef] = field(default_factory=list)
    endpoints: list[EndpointDef] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serialize extracted symbols to a JSON-compatible dictionary."""
        return {
            "package": self.package,
            "imports": [
                {
                    "module": imp.module,
                    "alias": imp.alias,
                    "is_wildcard": imp.is_wildcard,
                    "line_number": imp.line_number,
                }
                for imp in self.imports
            ],
            "classes": [self._class_to_dict(cls) for cls in self.classes],
            "functions": [self._func_to_dict(func) for func in self.functions],
            "endpoints": [self._endpoint_to_dict(ep) for ep in self.endpoints],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], source_file: SourceFile) -> "FileSymbols":
        """Reconstruct FileSymbols from a serialized dictionary and live SourceFile."""
        if not isinstance(data, dict):
            raise TypeError("Serialized FileSymbols must be a dict")

        file_path = source_file.path
        raw_imports = data.get("imports", [])
        raw_classes = data.get("classes", [])
        raw_functions = data.get("functions", [])
        raw_endpoints = data.get("endpoints", [])
        if not (
            isinstance(raw_imports, list)
            and isinstance(raw_classes, list)
            and isinstance(raw_functions, list)
            and isinstance(raw_endpoints, list)
        ):
            raise TypeError("Serialized FileSymbols collections must be lists")

        imports = []
        for imp in raw_imports:
            if not isinstance(imp, dict) or not isinstance(imp.get("module"), str):
                raise TypeError("Serialized ImportDef must be a dict with string module")
            imports.append(
                ImportDef(
                    module=imp["module"],
                    alias=imp.get("alias"),
                    is_wildcard=bool(imp.get("is_wildcard", False)),
                    line_number=int(imp.get("line_number", 0)),
                )
            )
        classes = [cls._class_from_dict(c, file_path) for c in raw_classes]
        functions = [cls._func_from_dict(f, file_path) for f in raw_functions]
        endpoints = [cls._endpoint_from_dict(ep, file_path) for ep in raw_endpoints]
        package = data.get("package")
        if package is not None and not isinstance(package, str):
            raise TypeError("Serialized package must be a string or None")
        return cls(
            file=source_file,
            package=package,
            imports=imports,
            classes=classes,
            functions=functions,
            endpoints=endpoints,
        )

    @staticmethod
    def _ann_to_dict(ann: Annotation) -> dict[str, Any]:
        return {"name": ann.name, "arguments": dict(ann.arguments)}

    @staticmethod
    def _ann_from_dict(data: dict[str, Any]) -> Annotation:
        if not isinstance(data, dict) or not isinstance(data.get("name"), str):
            raise TypeError("Serialized Annotation must be a dict with string name")
        raw_args = data.get("arguments", {})
        if not isinstance(raw_args, dict):
            raise TypeError("Serialized Annotation arguments must be a dict")
        return Annotation(name=data["name"], arguments=dict(raw_args))

    @staticmethod
    def _param_to_dict(param: Parameter) -> dict[str, Any]:
        return {
            "name": param.name,
            "type": param.type,
            "default": param.default,
            "description": param.description,
        }

    @staticmethod
    def _param_from_dict(data: dict[str, Any]) -> Parameter:
        if not isinstance(data, dict) or not isinstance(data.get("name"), str):
            raise TypeError("Serialized Parameter must be a dict with string name")
        return Parameter(
            name=data["name"],
            type=data.get("type"),
            default=data.get("default"),
            description=data.get("description"),
        )

    @classmethod
    def _func_to_dict(cls, func: FunctionDef) -> dict[str, Any]:
        return {
            "name": func.name,
            "line_number": func.line_number,
            "end_line": func.end_line,
            "parameters": [cls._param_to_dict(p) for p in func.parameters],
            "return_type": func.return_type,
            "docstring": func.docstring,
            "annotations": [cls._ann_to_dict(a) for a in func.annotations],
            "modifiers": list(func.modifiers),
            "source_code": func.source_code,
            "calls": list(func.calls),
            "summary": func.summary,
        }

    @classmethod
    def _func_from_dict(cls, data: dict[str, Any], file_path: Path) -> FunctionDef:
        if not isinstance(data, dict) or not isinstance(data.get("name"), str):
            raise TypeError("Serialized FunctionDef must be a dict with string name")
        return FunctionDef(
            name=data["name"],
            file_path=file_path,
            line_number=int(data["line_number"]),
            end_line=int(data["end_line"]),
            parameters=[cls._param_from_dict(p) for p in data.get("parameters", [])],
            return_type=data.get("return_type"),
            docstring=data.get("docstring"),
            annotations=[cls._ann_from_dict(a) for a in data.get("annotations", [])],
            modifiers=list(data.get("modifiers", [])),
            source_code=data.get("source_code", ""),
            calls=list(data.get("calls", [])),
            summary=data.get("summary"),
        )

    @classmethod
    def _class_to_dict(cls, class_def: ClassDef) -> dict[str, Any]:
        return {
            "name": class_def.name,
            "line_number": class_def.line_number,
            "end_line": class_def.end_line,
            "package": class_def.package,
            "superclass": class_def.superclass,
            "interfaces": list(class_def.interfaces),
            "annotations": [cls._ann_to_dict(a) for a in class_def.annotations],
            "modifiers": list(class_def.modifiers),
            "docstring": class_def.docstring,
            "methods": [cls._func_to_dict(m) for m in class_def.methods],
            "fields": [
                {
                    "name": f.name,
                    "type": f.type,
                    "annotations": [cls._ann_to_dict(a) for a in f.annotations],
                    "modifiers": list(f.modifiers),
                    "line_number": f.line_number,
                }
                for f in class_def.fields
            ],
            "source_code": class_def.source_code,
            "summary": class_def.summary,
        }

    @classmethod
    def _class_from_dict(cls, data: dict[str, Any], file_path: Path) -> ClassDef:
        if not isinstance(data, dict) or not isinstance(data.get("name"), str):
            raise TypeError("Serialized ClassDef must be a dict with string name")
        fields = []
        for f in data.get("fields", []):
            if not isinstance(f, dict) or not isinstance(f.get("name"), str):
                raise TypeError("Serialized FieldDef must be a dict with string name")
            fields.append(
                FieldDef(
                    name=f["name"],
                    type=f.get("type"),
                    annotations=[cls._ann_from_dict(a) for a in f.get("annotations", [])],
                    modifiers=list(f.get("modifiers", [])),
                    line_number=int(f.get("line_number", 0)),
                )
            )
        return ClassDef(
            name=data["name"],
            file_path=file_path,
            line_number=int(data["line_number"]),
            end_line=int(data["end_line"]),
            package=data.get("package"),
            superclass=data.get("superclass"),
            interfaces=list(data.get("interfaces", [])),
            annotations=[cls._ann_from_dict(a) for a in data.get("annotations", [])],
            modifiers=list(data.get("modifiers", [])),
            docstring=data.get("docstring"),
            methods=[cls._func_from_dict(m, file_path) for m in data.get("methods", [])],
            fields=fields,
            source_code=data.get("source_code", ""),
            summary=data.get("summary"),
        )

    @classmethod
    def _endpoint_to_dict(cls, ep: EndpointDef) -> dict[str, Any]:
        return {
            "http_method": ep.http_method,
            "path": ep.path,
            "handler_method": ep.handler_method,
            "handler_class": ep.handler_class,
            "line_number": ep.line_number,
            "parameters": [cls._param_to_dict(p) for p in ep.parameters],
            "request_body": ep.request_body,
            "response_type": ep.response_type,
            "description": ep.description,
            "authentication": ep.authentication,
            "annotations": [cls._ann_to_dict(a) for a in ep.annotations],
            "source_code": ep.source_code,
        }

    @classmethod
    def _endpoint_from_dict(cls, data: dict[str, Any], file_path: Path) -> EndpointDef:
        if not isinstance(data, dict):
            raise TypeError("Serialized EndpointDef must be a dict")
        return EndpointDef(
            http_method=data["http_method"],
            path=data["path"],
            handler_method=data["handler_method"],
            handler_class=data["handler_class"],
            file_path=file_path,
            line_number=int(data["line_number"]),
            parameters=[cls._param_from_dict(p) for p in data.get("parameters", [])],
            request_body=data.get("request_body"),
            response_type=data.get("response_type"),
            description=data.get("description"),
            authentication=data.get("authentication"),
            annotations=[cls._ann_from_dict(a) for a in data.get("annotations", [])],
            source_code=data.get("source_code", ""),
        )


@dataclass
class SymbolTable:
    """Global symbol table containing all extracted symbols."""

    files: dict[Path, FileSymbols] = field(default_factory=dict)
    class_index: dict[str, ClassDef] = field(default_factory=dict)
    endpoint_index: dict[str, EndpointDef] = field(default_factory=dict)
    function_index: dict[str, FunctionDef] = field(default_factory=dict)
    _revision: int = field(default=0, init=False, repr=False, compare=False)

    def add_file_symbols(self, symbols: FileSymbols) -> None:
        """Add symbols from a file to the table."""
        self.files[symbols.file.path] = symbols

        for cls in symbols.classes:
            fqn = f"{symbols.package}.{cls.name}" if symbols.package else cls.name
            self.class_index[fqn] = cls

            for method in cls.methods:
                method_fqn = f"{fqn}.{method.name}"
                self.function_index[method_fqn] = method

        for func in symbols.functions:
            fqn = f"{symbols.package}.{func.name}" if symbols.package else func.name
            self.function_index[fqn] = func

        for endpoint in symbols.endpoints:
            key = f"{endpoint.http_method}:{endpoint.path}"
            self.endpoint_index[key] = endpoint

        self._revision += 1

    def resolve_import(self, import_path: str) -> ClassDef | None:
        """Resolve an import to a class definition."""
        return self.class_index.get(import_path)

    def get_endpoints_by_class(self, class_name: str) -> list[EndpointDef]:
        """Get all endpoints handled by a specific class."""
        return [ep for ep in self.endpoint_index.values() if ep.handler_class == class_name]
