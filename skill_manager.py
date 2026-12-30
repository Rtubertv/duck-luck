import ast
import importlib.util
import inspect
import sys
from pathlib import Path


class SkillManager:
    """Descobre e registra skills que declaram ferramentas explicitamente."""

    def __init__(self, directories):
        self.directories = [Path(p).resolve() for p in directories]
        self.tools = []
        self.handlers = {}
        self.modules = {}
        self._discover()

    @staticmethod
    def _declares_tools(path):
        """Evita importar scripts comuns que podem executar coisas ao iniciar."""
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except Exception as error:
            print(f"[NEXUS] Não consegui analisar {path.name}: {error}",
                  file=sys.stderr)
            return False

        declared = set()
        for node in tree.body:
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name):
                        declared.add(target.id)

        return bool({"TOOL_DEFINITION", "TOOL_DEFINITIONS"} & declared)

    def _discover(self):
        seen_files = set()
        used_names = set()

        for directory in self.directories:
            if not directory.is_dir():
                continue

            for path in sorted(directory.glob("*.py")):
                resolved = path.resolve()

                if resolved in seen_files or path.name.startswith("_"):
                    continue
                seen_files.add(resolved)

                if not self._declares_tools(path):
                    continue

                module_name = f"nexus_skill_{path.stem}"
                try:
                    spec = importlib.util.spec_from_file_location(
                        module_name, path
                    )
                    if spec is None or spec.loader is None:
                        raise ImportError("não foi possível criar o carregador")

                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)

                    definitions = []
                    one = getattr(module, "TOOL_DEFINITION", None)
                    many = getattr(module, "TOOL_DEFINITIONS", None)

                    if isinstance(one, dict):
                        definitions.append(one)
                    if isinstance(many, list):
                        definitions.extend(many)

                    execute = getattr(module, "executar", None)
                    if not callable(execute):
                        raise ValueError("falta uma função executar(...)")

                    added = 0
                    for definition in definitions:
                        function = definition.get("function", {})
                        name = function.get("name")

                        if not isinstance(name, str) or not name:
                            print(f"[NEXUS] Ferramenta inválida em {path.name}.",
                                  file=sys.stderr)
                            continue

                        if name in used_names:
                            print(f"[NEXUS] Ferramenta duplicada ignorada: {name}",
                                  file=sys.stderr)
                            continue

                        used_names.add(name)
                        self.tools.append(definition)
                        self.handlers[name] = (module, execute)
                        added += 1

                    if added:
                        self.modules[path.stem] = module
                        print(f"[NEXUS] Skill carregada: {path.name} ({added} ferramenta(s))")
                    else:
                        print(f"[NEXUS] Nenhuma ferramenta válida em {path.name}.",
                              file=sys.stderr)

                except Exception as error:
                    print(f"[NEXUS] Skill {path.name} desativada: {error}",
                          file=sys.stderr)

    def execute(self, tool_name, arguments, **context):
        item = self.handlers.get(tool_name)
        if item is None:
            return f"Skill não encontrada para a ferramenta: {tool_name}"

        module, function = item
        signature = inspect.signature(function)
        parameters = signature.parameters

        extra = {
            key: value for key, value in context.items()
            if key in parameters
        }

        positional = [
            p for p in parameters.values()
            if p.kind in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            )
        ]

        if len(positional) >= 2:
            return function(tool_name, arguments or {}, **extra)

        return function(arguments or {}, **extra)
