import ast
from pathlib import Path


def test_financial_code_does_not_import_transport_or_database_implementations():
    for package, forbidden in (
        (
            "domain",
            (
                "app.database",
                "app.bot",
                "app.ai",
                "app.scheduler",
                "sqlalchemy",
                "aiogram",
                "mistralai",
                "httpx",
            ),
        ),
        (
            "services",
            (
                "app.database",
                "app.bot",
                "app.ai",
                "app.scheduler",
                "sqlalchemy",
                "aiogram",
                "mistralai",
                "httpx",
            ),
        ),
    ):
        for path in (Path("app") / package).glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                imports = []
                if isinstance(node, ast.ImportFrom) and node.module:
                    imports.append(node.module)
                elif isinstance(node, ast.Import):
                    imports.extend(alias.name for alias in node.names)
                for module in imports:
                    assert not any(
                        module == prefix or module.startswith(prefix + ".") for prefix in forbidden
                    ), (path, module)
